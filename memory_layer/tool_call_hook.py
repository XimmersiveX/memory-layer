"""Claude Code PreToolUse hook: tell the memory server which session is calling it.

Registered by the plugin (hooks/hooks.json) for PreToolUse, matched to memory-layer's `wrap_up`, `remember`,
`recall` and `moments` only (recall too, so it can mark memories just pushed into the same session; recall and
moments so their search log names the session a wrap-up's `used` is checked against).
Claude Code runs it and waits for it before the call reaches the server, so the note is on disk when
the server looks: no race.

On the machine with the data root the hook writes the note itself (keep(), below). A machine with only the
plugin sends it to the service's /note, which keeps it the same way on the server (docs/plugin.md).

Claude Code passes JSON on stdin with `session_id`, `transcript_path`, `cwd`, `tool_name`,
`tool_input` and `tool_use_id`. The hook writes one note per call:
  <data>/system/handoff/<tool>-<tool_use_id>.json
  {"at", "tool", "key" (the title, text or query, whitespace-normalized), "session_id", "project"
   (the transcript's folder, as ingest stores it), "cwd", "model", "tool_use_id", "agent_id" (set when
   a subagent made the call), "compacted" (the session's last compaction, local time, or null)}
The server finds the note by tool and key, uses it, and deletes it. The model isn't in the hook's
input, so it comes from the newest assistant line already in the transcript, which only the client can read.
Every call is also logged to <data>/system/hook_calls.jsonl (which fields Claude Code sent), as evidence.

Rules (as archive_transcript.py): standard library only, no model calls, never break a session.
Errors go to <data>/system/handoff/_errors.log and the script exits 0 with nothing on stdout.
"""

import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run with python -I

from memory_layer.data_root import missing, off, system  # noqa: E402  (standard library only)

SYSTEM = system()
HANDOFF = SYSTEM / "handoff"
KEY_FIELD = {"wrap_up": "title", "remember": "text", "recall": "query", "moments": "query"}
TAIL_BYTES = 2_000_000  # kept here, not in config.py: this hook is standard library only
NOTE_TIMEOUT = 3  # seconds for /note; Claude Code holds the tool call until the hook is done


def tool_of(name: str) -> str | None:
    """'wrap_up', 'remember', 'recall' or 'moments' for memory-layer's tools, else None."""
    if "memory-layer" not in name:
        return None
    return next((t for t in KEY_FIELD if name.endswith("__" + t)), None)


def note_name(tool: str, tool_use_id: str) -> str | None:
    """The note's file name for this call, which the server looks up by the tool-use id Claude Code sends
    it (transcript.take_hook_note); None if the id is missing or isn't a plain name."""
    name = f"{tool}-{tool_use_id}.json"
    return name if tool_use_id and Path(name).name == name and not tool_use_id.startswith(".") else None


def tail_lines(transcript: str) -> list[str]:
    """The transcript's last TAIL_BYTES, as lines ([] if it can't be read)."""
    try:
        with open(transcript, "rb") as f:
            size = f.seek(0, 2)
            f.seek(max(0, size - TAIL_BYTES))
            return f.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return []


def last_compaction(lines: list[str]) -> str | None:
    """Local time of the newest compaction marker in these lines (what was pushed before it is gone from
    context), or None."""
    for line in reversed(lines):
        if '"compact_boundary"' not in line:
            continue
        try:
            ts = json.loads(line).get("timestamp", "")
            return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%dT%H:%M:%S")
        except (json.JSONDecodeError, AttributeError, ValueError):
            continue
    return None


def last_model(lines: list[str]) -> str | None:
    """The model of the newest assistant line in the transcript ('<synthetic>' notices skipped)."""
    for line in reversed(lines):
        if '"model"' not in line:
            continue
        try:
            m = (json.loads(line).get("message") or {}).get("model")
        except (json.JSONDecodeError, AttributeError):
            continue
        if m and not m.startswith("<"):
            return m
    return None


def entry_for(payload: dict) -> dict:
    """The note and log line for this hook call: tool and fields always, the rest for memory-layer's tools."""
    tool = tool_of(payload.get("tool_name", ""))
    tp = payload.get("transcript_path") or ""
    entry = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "tool": tool, "tool_name": payload.get("tool_name"),
             "fields": sorted(payload)}
    if tool:
        key = " ".join(str((payload.get("tool_input") or {}).get(KEY_FIELD[tool], "")).split())
        lines = tail_lines(tp)
        entry.update(key=key, session_id=payload.get("session_id", ""),
                     project=Path(tp).parent.name if tp else "", cwd=payload.get("cwd", ""),
                     model=last_model(lines), tool_use_id=payload.get("tool_use_id", ""),
                     agent_id=payload.get("agent_id"), compacted=last_compaction(lines))
    return entry


def keep(entry: dict, system_dir: Path) -> None:
    """Write the note (for a memory-layer tool with a key) and the log line under system_dir: by the service's
    /note on the server, or here when the service didn't take it."""
    tool, handoff = entry.get("tool"), system_dir / "handoff"
    if tool in KEY_FIELD and entry.get("key"):
        handoff.mkdir(parents=True, exist_ok=True)
        name = note_name(tool, str(entry.get("tool_use_id") or "")) or f"{tool}-{time.time_ns()}.json"
        tmp = handoff / (name + ".tmp")
        tmp.write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, handoff / name)
    system_dir.mkdir(parents=True, exist_ok=True)
    with open(system_dir / "hook_calls.jsonl", "a", encoding="utf-8") as log:
        log.write(json.dumps(entry, ensure_ascii=False) + "\n")


def note(payload: dict) -> None:
    entry = entry_for(payload)
    if not missing():
        keep(entry, SYSTEM)
        return
    from memory_layer.push_client import ask_service  # only the plugin here: the HTTP stack, off the local path
    try:
        ask_service(json.dumps(entry, ensure_ascii=False), "/note", NOTE_TIMEOUT)
    except Exception:  # not running or unreachable: no note, and wrap_up falls back to its own lookup
        pass


def main() -> None:
    if off():  # switched off for a test run
        return
    try:
        raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")  # not the locale's (cp1252 on Windows)
        note(json.loads(raw) if raw.strip() else {})
    except Exception as e:  # never fail the Claude session
        if missing():  # no data root: never create one here (data_root.py)
            return
        try:
            HANDOFF.mkdir(parents=True, exist_ok=True)
            with open(HANDOFF / "_errors.log", "a", encoding="utf-8") as log:
                log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {type(e).__name__}: {e}\n")
        except Exception:
            pass


if __name__ == "__main__":
    main()
    sys.exit(0)
