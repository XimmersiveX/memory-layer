"""Claude Code SessionStart hook, thin: asks the memory service's /wake (service.py) for this session's rules and
wake note and prints them for Claude Code (docs/wake-and-rules.md).

If the service doesn't answer, for any reason, the text is built here (wake_hook.respond), claim included:
a session that asks twice gets the same hand-over, so doing it again can't hand it to the wrong one. If that
fails too (the store can't be opened), the session still gets the rules: the last copy wake_hook saved.
A machine with no data root (only the plugin, docs/plugin.md) has neither: there the text of the last wake
that worked is kept in the plugin's data folder (CLAUDE_PLUGIN_DATA) and shown, marked old, when the
service doesn't answer.
It also starts the /turns catch-up in the background (`archive_transcript.py --catch-up`): sessions on this
machine the service is behind on, such as one that ended while it was down. It never delays the note.
Standard library only on the fast path. Never breaks a session: errors exit 0 quietly.
Registered by the plugin (hooks/hooks.json) for SessionStart.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run with python -I

from memory_layer import data_root  # noqa: E402
from memory_layer.push_client import ask_service  # noqa: E402

RULES_COPY = data_root.system() / "rules.md"  # the last rules wake_hook sent
RULES_ONLY = ("From memory-layer: memory couldn't be opened, so there is no wake note this time. The rules, as "
              "they were last sent:")
LAST_WAKE = ("From memory-layer: the memory service couldn't be reached, so this is what the last session here "
             "started with (its wake note may be out of date; memory tools may fail until the service is back):")
REFUSED = ("From memory-layer: the memory service refused this machine's token (the plugin's `token` setting; "
           "/plugin configure memory-layer@memory-layer), so memory tools will fail until it is fixed.")


def hook_json(text: str) -> str:
    return json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}})


def start_catch_up() -> None:
    """archive_transcript.py --catch-up, detached: it outlives this hook and its output goes nowhere."""
    try:
        subprocess.Popen([sys.executable, "-I", str(Path(__file__).resolve().parent / "archive_transcript.py"),
                          "--catch-up"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass


def main() -> None:
    if data_root.off():  # a test run: no wake note, no rules
        return
    start_catch_up()
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    plugin_only = data_root.missing()  # no data root: only the plugin here
    try:
        out = ask_service(raw, "/wake")
        if plugin_only:
            save_last_wake(out)
    except Exception as e:
        out = last_wake(refused=getattr(e, "code", None) == 401) if plugin_only else local(raw)
    if out:
        sys.stdout.buffer.write(out.encode("utf-8"))
        sys.stdout.flush()


def local(raw: str) -> str:
    """The wake built here from the store, else the last rules."""
    try:
        from memory_layer import wake_hook  # the store and its imports: off the fast path
        return wake_hook.respond(json.loads(raw) if raw.strip() else {}, via="local")
    except Exception:
        return rules_only()


def last_wake_file() -> Path | None:
    """Where a plugin-only machine keeps the last wake that worked; None outside the plugin."""
    d = os.environ.get("CLAUDE_PLUGIN_DATA", "").strip()
    return Path(d) / "last-wake.md" if d else None


def save_last_wake(out: str) -> None:
    f = last_wake_file()
    try:
        text = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        if f and text:
            f.parent.mkdir(parents=True, exist_ok=True)
            tmp = f.with_name(f"{f.name}.{os.getpid()}.tmp")
            try:
                tmp.write_text(text, encoding="utf-8")
                os.replace(tmp, f)
            finally:
                tmp.unlink(missing_ok=True)
    except (OSError, ValueError, KeyError, TypeError):
        pass


def last_wake(refused: bool = False) -> str:
    """The last wake that worked on this plugin-only machine, marked old; '' if there is none. When the
    service refused the token, that is said first, kept copy or not."""
    f = last_wake_file()
    try:
        text = f.read_text(encoding="utf-8").strip() if f else ""
    except OSError:
        text = ""
    if refused:
        return hook_json(REFUSED + ("\n\nThe last session here started with:\n\n" + text if text else ""))
    return hook_json(LAST_WAKE + "\n\n" + text) if text else ""


def rules_only() -> str:
    """The last rules wake_hook sent, when nothing else works; '' if there is no copy."""
    try:
        rules = RULES_COPY.read_text(encoding="utf-8").strip()
    except OSError:
        rules = ""
    return hook_json(RULES_ONLY + "\n\n" + rules) if rules else ""


if __name__ == "__main__":
    try:
        main()
    except Exception:  # never fail the Claude session
        pass
    sys.exit(0)
