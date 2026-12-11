"""The service's copy of each session: what POST /turns appends to (docs/service.md, "Transcripts").

One file per session, `transcripts/<session id>.jsonl` in the data root, in convert.py's format: a
`session` header, then the records the client converted, each send closed by an `at` mark
{lines, hash}: how many raw lines of the client's file the copy holds, and a hash of the last one. The
mark is written in the same append as the records, so the copy and how far it has read can't disagree.
A SessionEnd adds an `ended` record; a session resumed later just goes on after it.

Safe resends: a send carries raw lines from..to, the hash of line from-1 (`prev`)
and of line to-1 (`last`).
- The copy is at `from` and `prev` matches: the records are appended.
- The copy is already past `from` (Stop and SessionEnd at once, a lost reply) and its mark at `from`
  matches `prev`: what it has is skipped, the rest appended.
- Anything else is refused (409) with where the copy is; the client resends from there.
No whole-session replace: transcripts only grow. A send without `from` is a probe: the reply says where
the copy is. Every request is a line in system/turns.jsonl.
"""

import json
import os
import threading
import time
from pathlib import Path

from memory_layer import data_root
from memory_layer.convert import SESSION_ID, at_mark, encode, ended_record, header

TAIL_READS = (4096, 65536)  # the newest marks are the last lines: a small read first, a larger one, then all

_locks: dict[str, threading.Lock] = {}
_locks_lock = threading.Lock()
_marks: dict[str, tuple[int, int, str]] = {}  # session -> (file size, lines, hash), while the file is unchanged


def path_for(sid: str) -> Path:
    return data_root.transcripts() / f"{sid}.jsonl"


def _lock(sid: str) -> threading.Lock:
    with _locks_lock:
        return _locks.setdefault(sid, threading.Lock())


def tail_records(path: Path, nbytes: int) -> list[dict]:
    """The whole records in the last `nbytes` of a copy, oldest first."""
    try:
        with open(path, "rb") as f:
            size = f.seek(0, 2)
            f.seek(max(0, size - nbytes))
            data = f.read()
    except OSError:
        return []
    lines = data.split(b"\n")
    if size > nbytes:
        lines = lines[1:]  # the first piece may be cut
    out = []
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict):
            out.append(r)
    return out


def _find_at(path: Path, want=None) -> dict | None:
    """The newest `at` mark (or the newest with lines == want), reading only as far back as it takes."""
    size = path.stat().st_size
    for nbytes in (*TAIL_READS, size + 1):
        marks = [r for r in tail_records(path, nbytes) if r.get("type") == "at" and (want is None or r.get("lines") == want)]
        if marks or nbytes > size:
            return marks[-1] if marks else None
    return None


def mark(sid: str) -> tuple[int, str]:
    """(lines, hash): how far the copy has read the client's file. (0, '') if there's no copy."""
    p = path_for(sid)
    try:
        size = p.stat().st_size
    except OSError:
        return 0, ""
    if (m := _marks.get(sid)) and m[0] == size:
        return m[1], m[2]
    m = _find_at(p) or {}
    lines, h = m.get("lines", 0), m.get("hash", "")
    _marks[sid] = (size, lines, h)
    return lines, h


def ended(path: Path) -> bool:
    """True if the session's last record is a SessionEnd (it wasn't resumed after)."""
    recs = tail_records(path, 4096)
    return bool(recs) and recs[-1].get("type") == "ended"


def _hash_at(sid: str, lines: int) -> str | None:
    """The hash the copy recorded when it held exactly `lines` lines, or None if it never stopped there."""
    m = _find_at(path_for(sid), lines)
    return m.get("hash", "") if m else None


def _log(entry: dict) -> None:
    try:
        with open(data_root.system() / "turns.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), **entry}) + "\n")
    except OSError:
        pass


def receive(body: dict) -> tuple[int, dict]:
    """One /turns request -> (HTTP status, reply). The reply always says where the copy now is (`at`)."""
    started = time.perf_counter()
    sid = str(body.get("session") or "")
    if not SESSION_ID.match(sid):
        return 400, {"error": "bad session id"}
    with _lock(sid):
        status, reply, entry = _receive(sid, body)
    _log({"session": sid, **entry, "status": status, "ms": round((time.perf_counter() - started) * 1000)})
    return status, reply


def _receive(sid: str, body: dict) -> tuple[int, dict, dict]:
    at, h = mark(sid)
    if body.get("from") is None:
        return 200, {"at": at}, {"result": "probe", "copy": at}
    try:
        start, stop = int(body["from"]), int(body["to"])
        recs = list(body.get("records") or [])
    except (KeyError, TypeError, ValueError):
        return 400, {"error": "from, to and records are needed", "at": at}, {"result": "bad"}
    if stop < start or any(not isinstance(r, dict) or not isinstance(r.get("n"), int) or not start <= r["n"] < stop
                           for r in recs):
        return 400, {"error": "records must be raw lines from..to", "at": at}, {"result": "bad"}
    entry = {"from": start, "to": stop, "copy": at}
    if start == at and (start == 0 or body.get("prev") == h):
        keep = recs
    elif 0 < start < at and _hash_at(sid, start) == body.get("prev"):
        keep = [r for r in recs if r["n"] >= at]  # a resend: skip what the copy has
    # From line 0 into a copy past it, nothing proves it's the same file: refused, so the client resends from
    # `at` with that line's hash.
    else:
        return 409, {"error": "the copy is elsewhere: resend from at", "at": at}, {**entry, "result": "refused"}
    new_end = body.get("ended") is not None and not ended(path_for(sid))
    if stop <= at and not new_end:
        return 200, {"at": at}, {**entry, "result": "have"}
    p = path_for(sid)
    out = [] if p.exists() else [header(sid, str(body.get("client") or ""), str(body.get("project") or ""))]
    now, last = (stop, str(body.get("last") or "")) if stop > at else (at, h)
    out += keep
    if stop > at:
        out.append(at_mark(stop, last))
    if new_end:
        out.append(ended_record(str(body.get("ended") or "")))
    data = encode(out)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, data)  # one append: records and their mark land together
        size = os.fstat(fd).st_size
    finally:
        os.close(fd)
    _marks[sid] = (size, now, last)  # this process is the copy's only writer, under the session's lock
    return 200, {"at": now}, {**entry, "result": "ok", "appended": len(keep), "ended": new_end}


def status(body: dict) -> dict:
    """POST /turns/status: {sessions: {id: lines the client has}} -> {behind: {id: lines the copy has}}."""
    behind = {}
    for sid, lines in (body.get("sessions") or {}).items():
        if SESSION_ID.match(str(sid)) and isinstance(lines, int):
            at, _ = mark(sid)
            if at < lines:
                behind[sid] = at
    _log({"result": "status", "asked": len(body.get("sessions") or {}), "behind": len(behind)})
    return {"behind": behind}
