"""Claude Code SessionStart hook, thin: asks the memory service's /start-here for the start-here note of the
project this session opens in, and prints it for Claude Code (docs/wake-and-rules.md, "The start-here note").

A hook of its own because Claude Code cuts each hook's added text at 10,000 characters and the wake note uses
most of its own. If the service doesn't answer, the note is read here from the store (wake_hook.start_here),
counted only if the service never got the request (push_client.unanswered); a machine with only the plugin
(docs/plugin.md) then gets nothing. No note for the folder: nothing.
Standard library only on the fast path. Never breaks a session: errors exit 0 quietly.
Registered by the plugin (hooks/hooks.json) for SessionStart, alongside wake_client.py.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run with python -I

from memory_layer import data_root  # noqa: E402
from memory_layer.push_client import ask_service, unanswered  # noqa: E402


def main() -> None:
    if data_root.off():  # a test run: nothing
        return
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    try:
        out = ask_service(raw, "/start-here")
    except Exception as e:
        # Built here when the service didn't answer. If it may have counted this start already (slow, not
        # refused and not failed: a 5xx comes before its count), send the note uncounted.
        count = unanswered(e) or (getattr(e, "code", None) or 0) >= 500
        out = "" if data_root.missing() else local(raw, count=count)
    if out:
        sys.stdout.buffer.write(out.encode("utf-8"))
        sys.stdout.flush()


def local(raw: str, count: bool = True) -> str:
    try:
        from memory_layer import wake_hook  # the store and its imports: off the fast path
        return wake_hook.start_here(json.loads(raw) if raw.strip() else {}, via="local", count=count)
    except Exception:
        return ""


if __name__ == "__main__":
    try:
        main()
    except Exception:  # never fail the Claude session
        pass
    sys.exit(0)
