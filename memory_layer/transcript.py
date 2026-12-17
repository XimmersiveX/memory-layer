"""Turn a session's transcript into a plain dialogue.

Reads both formats: the service's own copy (convert.py's records, written through /turns)
and a raw Claude Code .jsonl (the frozen archive, a live session), converted on the way, so
both give the same dialogue. Keeps: what the user typed and the text Claude wrote back, with a short
"[used tools: ...]" marker so the summary knows work happened. Thinking and tool output stay in the
service's copy but are not part of the dialogue.

Run as a script to export a readable Markdown copy:
  ~/.local/share/memory-layer/venv/bin/python -m memory_layer.transcript <file.jsonl> [out.md]
"""

import json
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from memory_layer.config import HANDOFF_STALE_HOURS
from memory_layer.config import WRAP_UP_TAIL_BYTES
from memory_layer.convert import convert_file, is_wrap_up, model_of as _model
from memory_layer.tool_call_hook import note_name  # standard library only


@dataclass
class Turn:
    role: str  # "user" or "assistant"
    text: str
    timestamp: str = ""
    tools: list[str] = field(default_factory=list)
    wrapped_up: bool = False  # a memory-layer wrap_up call in this turn succeeded (its moment was saved)
    last: str = ""  # the time of its last record, tool calls and results included (stretch gaps)


@dataclass
class Session:
    session_id: str
    project: str
    title: str = ""
    cwd: str = ""
    started: str = ""
    ended: str = ""
    turns: list[Turn] = field(default_factory=list)
    models: dict[str, int] = field(default_factory=dict)  # model id -> assistant records it wrote

    def main_model(self) -> str | None:
        """The model that had this conversation: the one that wrote the most replies (ties: the later
        one). It also writes the session's summary."""
        if not self.models:
            return None
        return max(reversed(list(self.models)), key=self.models.get)


def find_wrap_up_call(title: str, root: str | Path, *, within_minutes: float = 10, at: float | None = None):
    """The Code session that is calling wrap_up with this title right now, or None.

    Claude Code writes a tool call to the session's transcript (<root>/<folder>/<session>.jsonl) before
    the tool runs, so the call is already there when the server sees it. Only transcripts changed in the
    last `within_minutes` are read, and only their tail. A chat-tab wrap-up has no transcript: None.
    Returns {"session_id", "project" (the folder name, as ingest stores it), "cwd", "timestamp", "model"}.
    "model" is the model that made the call, i.e. the one writing the moment (None if not recorded).
    """
    return find_tool_call("__wrap_up", "title", title, root, within_minutes=within_minutes, at=at)


def take_hook_note(tool: str, value: str, folder: str | Path, *, within_minutes: float = 10, tool_use_id: str = ""):
    """The note tool_call_hook.py left for this call (tool 'wrap_up', 'remember', 'recall' or 'moments', value
    its title, text or query), or None. The note is deleted once taken, so a later call with the same title can't reuse it.
    With the call's tool-use id (Claude Code sends it in _meta; the hook names the note after it) the note is
    taken by that name, so two sessions' calls with the same title can't swap notes on the shared service;
    without one, or if no note has that name, the newest note with this title is taken.
    Returns the same shape as find_tool_call, plus "via": "hook" and "matched": "id" or "title"."""
    want = " ".join(str(value).split())
    folder = Path(folder)
    if not want or not folder.is_dir():
        return None
    _sweep(folder, tool)
    name = note_name(tool, tool_use_id)
    if name:
        try:
            n = json.loads((folder / name).read_text(encoding="utf-8"))
            if isinstance(n, dict):
                return _taken(folder / name, n, "id")
        except (OSError, json.JSONDecodeError):
            pass
    cutoff = time.time() - within_minutes * 60
    best = None
    for p in folder.glob(f"{tool}-*.json"):
        try:
            if p.stat().st_mtime < cutoff:
                continue
            n = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if n.get("key") == want and (best is None or n.get("at", "") > best[1].get("at", "")):
            best = (p, n)
    if best is None:
        return None
    return _taken(*best, "title")


def _sweep(folder: Path, tool: str) -> None:
    """Remove this tool's notes older than HANDOFF_STALE_HOURS: calls that never reached the server."""
    stale = time.time() - HANDOFF_STALE_HOURS * 3600
    for q in folder.glob(f"{tool}-*.json"):
        try:
            if q.stat().st_mtime < stale:
                q.unlink()
        except OSError:
            pass


def _taken(p: Path, n: dict, matched: str) -> dict:
    """Delete the note (it is used once) and return what it says."""
    try:
        p.unlink()
    except OSError:
        pass
    return {"session_id": n.get("session_id", ""), "project": n.get("project", ""), "cwd": n.get("cwd", ""),
            "timestamp": n.get("at", ""), "model": n.get("model"), "agent_id": n.get("agent_id"),
            "compacted": n.get("compacted"), "via": "hook", "matched": matched}


def wait_for_wrap_up_call(title: str, root: str | Path, *, seconds: float, interval: float = 0.5,
                          within_minutes: float = 10):
    """find_wrap_up_call, tried again every `interval` for up to `seconds` until it finds the call.
    The server can look before Claude Code has written the call to disk.
    Returns (hit or None, tries)."""
    deadline = time.monotonic() + seconds
    tries = 0
    while True:
        tries += 1
        hit = find_wrap_up_call(title, root, within_minutes=within_minutes)
        if hit or time.monotonic() >= deadline:
            return hit, tries
        time.sleep(min(interval, max(0.0, deadline - time.monotonic())))


def find_tool_call(tool_suffix: str, field_name: str, value: str, root: str | Path, *,
                   within_minutes: float = 10, at: float | None = None):
    """The newest memory-layer tool call (name ending in tool_suffix) whose input field_name equals value
    (whitespace-normalized), in a Code transcript changed in the last within_minutes. See find_wrap_up_call."""
    want = " ".join(str(value).split())
    if not want:
        return None
    root = Path(root)
    cutoff = (at if at is not None else datetime.now().timestamp()) - within_minutes * 60
    best = None
    try:
        files = [p for p in root.glob("*/*.jsonl") if p.stat().st_mtime >= cutoff]
    except OSError:
        return None
    for path in files:
        try:
            with path.open("rb") as f:
                size = f.seek(0, 2)
                f.seek(max(0, size - WRAP_UP_TAIL_BYTES))
                tail = f.read().decode("utf-8", errors="replace")
        except OSError:
            continue
        for line in tail.splitlines():
            if tool_suffix not in line:
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            content = (d.get("message") or {}).get("content")
            for b in content if isinstance(content, list) else []:
                if not isinstance(b, dict):
                    continue
                name = b.get("name", "")
                if (b.get("type") == "tool_use" and "memory-layer" in name and name.endswith(tool_suffix)
                        and " ".join(str((b.get("input") or {}).get(field_name, "")).split()) == want):
                    hit = {"session_id": d.get("sessionId") or path.stem, "project": path.parent.name,
                           "cwd": d.get("cwd", ""), "timestamp": d.get("timestamp", ""), "model": _model(d)}
                    if best is None or hit["timestamp"] > best["timestamp"]:
                        best = hit
    return best


def _local(ts: str) -> str:
    """Transcript timestamps are UTC ('...Z'); show them in local time so dates match the user's day."""
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().isoformat(timespec="seconds")
    except ValueError:
        return ts


def converted(first_line: str) -> dict | None:
    """The header of a session in the service's format (its first line), or None for a raw Claude Code file."""
    try:
        d = json.loads(first_line)
    except ValueError:
        return None
    return d if isinstance(d, dict) and d.get("type") == "session" and "client" in d else None


def records(path: str | Path):
    """(header, records) of a session file in either format. A raw Claude Code file (the frozen archive,
    a live session) is converted on the way, split as the hook splits it (convert.convert_file)."""
    with open(path, encoding="utf-8", errors="replace") as f:  # errors: a copy cut mid-character
        head = converted(f.readline())
        if not head:
            return convert_file(path)[:2]
        out = []
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:  # the service writes whole lines; a reader may meet the last one half-written
                continue
            if isinstance(r, dict):
                out.append(r)
        return head, out


def load(path: str | Path) -> Session:
    path = Path(path)
    head, recs = records(path)
    return from_records(recs, session_id=path.stem, project=(head or {}).get("project") or path.parent.name)


def from_records(recs, *, session_id: str, project: str) -> Session:
    """The dialogue of a session's records (convert.py's format)."""
    s = Session(session_id=session_id, project=project)
    wrap_calls: dict[str, Turn] = {}  # tool_use id of a wrap_up call -> the turn it was made in
    for r in recs:
        kind = r.get("type")
        if kind == "cwd" and not s.cwd:
            s.cwd = r.get("cwd") or ""
        elif kind == "title":
            s.title = r.get("title") or s.title
        if kind not in ("user", "assistant"):
            continue
        ts = _local(r["time"]) if r.get("time") else ""
        if r.get("queued"):  # typed while Claude was mid-task (a queued_command attachment)
            s.turns.append(Turn("user", r.get("text", ""), ts, last=ts))
            s.started = s.started or ts
            s.ended = ts or s.ended
            continue
        if kind == "user":
            # A wrap_up call only counts if its result says the moment was saved (not "Ollama is
            # not running" or an error); ingest skips a session only for a wrap-up that worked.
            for res in r.get("results") or []:
                if res.get("memory") == "wrap_up" and res.get("ok") and res.get("id") in wrap_calls:
                    wrap_calls[res["id"]].wrapped_up = True
            text = r.get("text", "")
            if not text:  # tool results: Claude is still working on its turn, which moves the turn's end
                if ts and s.turns:
                    s.turns[-1].last = ts
                continue
            s.turns.append(Turn("user", text, ts, last=ts))
        else:
            if m := r.get("model"):
                s.models[m] = s.models.get(m, 0) + 1
            texts = [t.strip() for t in r.get("text") or []]
            tools = [c.get("name", "?") for c in r.get("calls") or []]
            wrap_ids = [c["id"] for c in r.get("calls") or [] if is_wrap_up(c.get("name", "")) and c.get("id")]
            # Claude's reply to one prompt is often split over several records: merge them.
            if s.turns and s.turns[-1].role == "assistant":
                last = s.turns[-1]
                if texts:
                    last.text = (last.text + "\n\n" + "\n\n".join(texts)).strip()
                last.tools += tools
                last.last = ts or last.last
            elif texts or tools:
                s.turns.append(Turn("assistant", "\n\n".join(texts), ts, tools, last=ts))
            for i in wrap_ids:
                wrap_calls[i] = s.turns[-1]
        if ts:
            s.started = s.started or ts
            s.ended = ts
    return s


def stretch_starts(s: Session, gap_minutes: float) -> list[int]:
    """The turns that begin a stretch (docs/stretches.md): the first, and each that comes `gap_minutes` or more
    after the previous turn's last record. (Ingest also starts reading after the last wrap-up; a wrap-up again in
    the same stretch replaces the first one's moment.)"""
    starts = [0] if s.turns else []
    for i in range(1, len(s.turns)):
        prev, cur = s.turns[i - 1], s.turns[i]
        end, begin = prev.last or prev.timestamp, cur.timestamp
        gap = bool(end and begin) and (datetime.fromisoformat(begin) - datetime.fromisoformat(end)).total_seconds() \
            >= gap_minutes * 60
        if gap:
            starts.append(i)
    return starts


def to_text(s: Session, include_tools: bool = True) -> str:
    """Plain dialogue for the summarizer."""
    out = []
    for t in s.turns:
        who = "User" if t.role == "user" else "Claude"
        body = t.text
        if include_tools and t.tools:
            body = (body + f"\n[used tools: {', '.join(sorted(set(t.tools)))}]").strip()
        if body:
            out.append(f"{who}: {body}")
    return "\n\n".join(out)


def to_markdown(s: Session) -> str:
    head = [f"# {s.title or s.session_id}", ""]
    head.append(f"- Session: `{s.session_id}`")
    head.append(f"- Project folder: `{s.cwd or s.project}`")
    if s.started:
        head.append(f"- Time: {s.started[:16].replace('T', ' ')} to {s.ended[:16].replace('T', ' ')}")
    head.append("")
    body = []
    for t in s.turns:
        body.append("## You" if t.role == "user" else "## Claude")
        body.append("")
        body.append(t.text or "_(no text)_")
        if t.tools:
            body.append(f"\n_Used tools: {', '.join(sorted(set(t.tools)))}_")
        body.append("")
    return "\n".join(head + body)


if __name__ == "__main__":
    src = Path(sys.argv[1])
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else src.with_suffix(".md")
    sess = load(src)
    out.write_text(to_markdown(sess), encoding="utf-8")
    print(f"{len(sess.turns)} turns -> {out}")
