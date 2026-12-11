"""Claude Code hook: send the session's new lines to the memory service's /turns (docs/service.md,
"Transcripts"). The file keeps its old name so the hook registrations in ~/.claude/settings.json stay as
they are; the plugin step renames it.

Registered for Stop and SessionEnd, so it runs after every Claude reply in every project; Claude Code passes
JSON on stdin with `session_id`, `transcript_path` and, on SessionEnd, `reason`. Run with `--catch-up`
(wake_client.py starts it in the background at SessionStart) it sends what the service is behind on of
every session this hook has seen on this machine in the last TURNS_CATCHUP_DAYS: a session whose replies
came while the service was down is filled in the next time any session starts here. Only sessions the
hook has seen, so a test run (MEMORY_LAYER_OFF=1: every hook does nothing) is never sent.

What it sends: only complete new lines, converted and redacted here (convert.py), so a secret never leaves
this machine and the service needs no knowledge of Claude Code's format. Lines from..to go with the hash of
line from-1 and of line to-1; the service appends, skips what it has, or answers where its copy is (409),
and the hook resends from there (turns.py). Lines that convert to nothing (bookkeeping, such as the
summary Claude Code writes after this hook has run) aren't sent on their own: the next real send carries
them. A cursor per session (how far the service has acknowledged: lines, byte offset, last hash, the
converter's state) lives in ~/.local/state/memory-layer/turns/ (XDG_STATE_HOME), so a send reads only the
new part of the file; a session's first send starts from line 0, and a 409 reads up to the service's line.

It needs only the service's address and token. Subagent side-chains are never sent. Standard
library only, no model calls. Never breaks a session: if the service is down it gives up quietly (the
cursor stays, the next Stop or the catch-up sends the rest); other errors go to that folder's _errors.log
(a session that can't be lined up with its copy only once) and the script exits 0.
"""

import json
import os
import sys
import time
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run with python -I

from memory_layer import data_root  # noqa: E402  (standard library only)
from memory_layer.config import (CLAUDE_PROJECTS, TURNS_BATCH_BYTES, TURNS_CATCHUP_DAYS,  # noqa: E402
                                 TURNS_END_TIMEOUT, TURNS_STOP_TIMEOUT)
from memory_layer.convert import SESSION_ID, Converter, line_hash, newest  # noqa: E402
from memory_layer.push_client import ask_service  # noqa: E402

CLIENT = "claude-code"
CATCH_UP_STALE = 600  # seconds after which a catch-up's lock is taken as left by one that died
START = {"lines": 0, "offset": 0, "hash": "", "conv": {}}  # a cursor at the start of a file


class ServiceDown(Exception):
    """The service didn't answer (not running, unreachable, slow, no token on this machine): not an error."""


class Stuck(Exception):
    """The service's copy and this file can't be lined up (a restore, two files for one id)."""

    def __init__(self, sid: str, why: str):
        super().__init__(f"{sid[:8]}: {why}")
        self.sid = sid


def state() -> Path:
    """This machine's client state: one cursor per session the hook has seen."""
    base = os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local" / "state")
    return Path(base) / "memory-layer" / "turns"


def load_cursor(sid: str) -> dict:
    try:
        c = json.loads((state() / f"{sid}.json").read_text(encoding="utf-8"))
        return c if isinstance(c, dict) else {}
    except (OSError, ValueError):
        return {}


def save_cursor(sid: str, c: dict) -> None:
    f = state() / f"{sid}.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f"{f.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(c), encoding="utf-8")
        os.replace(tmp, f)
    finally:
        tmp.unlink(missing_ok=True)


def call(route: str, body: dict, timeout: float) -> tuple[int, dict]:
    """(status, reply) from the service. A refusal (409) is a reply; no answer at all is ServiceDown."""
    try:
        return 200, json.loads(ask_service(json.dumps(body), route, timeout) or "{}")
    except urllib.error.HTTPError as e:
        if e.code == 409:
            return 409, json.loads(e.read().decode("utf-8") or "{}")
        raise
    except (FileNotFoundError, urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise ServiceDown(str(e)) from e  # FileNotFoundError: the token file


def advance(path: Path, cur: dict, *, until: int | None = None, budget: int | None = None) -> tuple[dict, list[dict], bool]:
    """Read the complete lines after the cursor: (the cursor after them, their records, budget reached).
    Stops at a line still being written, at `until` lines, or once the records reach `budget` bytes."""
    conv = Converter(cur.get("conv"))
    n, offset, last, recs, nbytes = cur["lines"], cur["offset"], cur["hash"], [], 0
    with open(path, "rb") as f:
        f.seek(offset)
        for line in f:
            if (until is not None and n >= until) or not line.endswith(b"\n"):
                break
            for r in conv.feed(n, line.decode("utf-8", errors="replace")):
                recs.append(r)
                nbytes += len(json.dumps(r))
            n, offset, last = n + 1, offset + len(line), line_hash(line)
            if budget is not None and nbytes >= budget:
                break
    full = budget is not None and nbytes >= budget
    return {"lines": n, "offset": offset, "hash": last, "conv": conv.state}, recs, full


def scan(sid: str, path: Path, at: int) -> dict:
    """A cursor at line `at`, read from the start of the file (where the service's copy is)."""
    cur, _, _ = advance(path, START, until=at)
    if cur["lines"] < at:
        raise Stuck(sid, f"the service holds {at} lines, {path.name} has {cur['lines']}")
    return cur


def send(path: Path, sid: str, *, ended: str | None = None, timeout: float = TURNS_STOP_TIMEOUT) -> None:
    """Send what the service doesn't have of one session."""
    head = {"session": sid, "client": CLIENT, "project": path.parent.name}
    saved = load_cursor(sid)
    if saved.get("path") == str(path) and "lines" in saved and path.stat().st_size >= saved["offset"]:
        cur = saved
    else:
        cur = dict(START)  # first send, another file, or the file shrank: from line 0 (a 409 says where)
        if not saved:
            save_cursor(sid, {"path": str(path)})  # seen, so the catch-up sends it if this send fails
    refused_at = None
    while True:
        new, recs, full = advance(path, cur, budget=TURNS_BATCH_BYTES)
        if not recs and ended is None:
            return  # only bookkeeping since the last send: the next real send carries it
        body = {**head, "from": cur["lines"], "prev": cur["hash"], "to": new["lines"], "last": new["hash"],
                "records": recs}
        if ended is not None and not full:
            body["ended"] = ended
        code, reply = call("/turns", body, timeout)
        if code == 409:
            at = int(reply.get("at", 0))
            if at == refused_at:
                raise Stuck(sid, f"refused twice at line {at}")
            refused_at, cur = at, scan(sid, path, at)
            save_cursor(sid, {"path": str(path), **cur})  # so a send with nothing new doesn't rescan next time
            continue
        cur = new
        save_cursor(sid, {"path": str(path), **cur})
        if not full:
            return


def count_lines(path: Path) -> int:
    n = 0
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            n += chunk.count(b"\n")
    return n


def lines_to_send(path: Path, c: dict) -> int:
    """How many lines of the file the service should have: up to the last one with something to send."""
    if c.get("path") != str(path) or "lines" not in c or path.stat().st_size < c["offset"]:
        return count_lines(path)
    new, recs, _ = advance(path, c)
    return new["lines"] if recs else c["lines"]


def catch_up(root: Path = CLAUDE_PROJECTS, days: float = TURNS_CATCHUP_DAYS, *, dry_run: bool = False) -> dict:
    """Send what the service is behind on of every recent session this hook has seen (one with a cursor).
    One /turns/status call for all of them. dry_run: only say which it would send."""
    lock = state() / "catch-up.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        if time.time() - lock.stat().st_mtime > CATCH_UP_STALE:
            lock.unlink()
    except OSError:
        pass
    try:
        os.close(os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL))
    except FileExistsError:
        return {"skipped": "another catch-up is running"}
    try:
        cutoff = time.time() - days * 86400
        files = newest(p for p in root.glob("*/*.jsonl")
                       if p.stat().st_mtime >= cutoff and (state() / f"{p.stem}.json").exists())
        have = {sid: lines_to_send(p, load_cursor(sid)) for sid, p in files.items()}
        _, reply = call("/turns/status", {"sessions": have}, TURNS_STOP_TIMEOUT)
        behind = {sid: at for sid, at in (reply.get("behind") or {}).items() if sid in files}
        if dry_run:
            return {"checked": len(have),
                    "would_send": {sid: f"{files[sid].parent.name}: lines {at}..{have[sid]}" for sid, at in behind.items()}}
        sent = failed = 0
        for sid in behind:
            try:
                send(files[sid], sid)
                sent += 1
            except ServiceDown:
                break
            except Exception as e:  # noqa: BLE001  one session's trouble doesn't stop the rest
                failed += 1
                log_error(e)
        return {"checked": len(have), "sent": sent, "failed": failed}
    finally:
        lock.unlink(missing_ok=True)


def log_error(e: BaseException) -> None:
    """One line in _errors.log. A Stuck session is logged once per reason (noted in its cursor), not after
    every reply; a later send that works clears the note."""
    try:
        if isinstance(e, Stuck):
            c = load_cursor(e.sid)
            if c.get("stuck") == str(e):
                return
            save_cursor(e.sid, {**c, "stuck": str(e)})
        state().mkdir(parents=True, exist_ok=True)
        with open(state() / "_errors.log", "a", encoding="utf-8") as log:
            log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {type(e).__name__}: {e}\n")
    except Exception:
        pass


def hook(payload: dict) -> None:
    tp = payload.get("transcript_path")
    if not tp or not Path(tp).is_file():
        return
    path = Path(tp)
    sid = str(payload.get("session_id") or path.stem)
    if not SESSION_ID.match(sid):
        return
    end = payload.get("hook_event_name") == "SessionEnd"
    send(path, sid, ended=(str(payload.get("reason") or "end") if end else None),
         timeout=TURNS_END_TIMEOUT if end else TURNS_STOP_TIMEOUT)


def main() -> None:
    if data_root.off():  # a test run: nothing sent, nothing noted, so no catch-up ever sends it
        return
    try:
        if "--catch-up" in sys.argv[1:]:
            print(json.dumps(catch_up(dry_run="--dry-run" in sys.argv[1:])))
        else:
            raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")  # not the locale's (cp1252 on Windows)
            hook(json.loads(raw) if raw.strip() else {})
    except ServiceDown:
        pass
    except Exception as e:  # never fail the Claude session
        log_error(e)


if __name__ == "__main__":
    main()
    sys.exit(0)
