"""Claude Code UserPromptSubmit hook, thin: hands the message to the memory service's /push (service.py).

The search runs in the service, whose imports and Ollama client are already loaded, so each message
pays only for a small Python start and one local HTTP call. Standard library only on that path.

If the service never took the message (not running, no token yet, the token refused), the push is done
here instead, as push_hook.py did before the service (slower, same result), so a stopped service costs
speed, not memory. Otherwise (slow past PUSH_CLIENT_TIMEOUT, a dropped connection) nothing is pushed for
that message: the service may have done it already, and a push must never hold a message up for long. Never breaks a session: errors exit 0 quietly.
Registered by the plugin (hooks/hooks.json, docs/plugin.md). The service's address and token come from the
plugin's settings (CLAUDE_PLUGIN_OPTION_URL, _TOKEN), else from this machine's settings.toml and token file.
"""

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run with python -I

from memory_layer.data_root import explicit, missing, off  # noqa: E402
from memory_layer.config import PUSH_CLIENT_TIMEOUT, SERVICE_TOKEN_FILE, SERVICE_URL  # noqa: E402


def plugin_setting(key: str) -> str:
    """The plugin's setting (CLAUDE_PLUGIN_OPTION_<KEY>), '' when unset. Ignored when MEMORY_LAYER_DATA names a
    data root (a test or scratch run): its own service, never the one the plugin points at."""
    return "" if explicit() else os.environ.get(f"CLAUDE_PLUGIN_OPTION_{key}", "").strip()


def service_url() -> str:
    """The plugin's `url` setting, else this machine's (MEMORY_LAYER_URL or settings.toml)."""
    return plugin_setting("URL") or SERVICE_URL


def service_token() -> str:
    """The plugin's `token` setting, else the service's token file (FileNotFoundError on a machine with neither)."""
    return plugin_setting("TOKEN") or SERVICE_TOKEN_FILE.read_text().strip()


def ask_service(raw: str, route: str = "/push", timeout: float = PUSH_CLIENT_TIMEOUT) -> str:
    """The service's answer for this hook's input (wake_client.py uses it for /wake, archive_transcript.py
    for /turns, tool_call_hook.py for /note). An HTTP error status raises urllib's HTTPError, whose body is
    still readable."""
    req = urllib.request.Request(service_url().rstrip("/") + route, data=raw.encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + service_token()})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8")


def unanswered(e: BaseException) -> bool:
    """The service never took the message: not running, no token yet, or it refused the token. Anything
    else (slow, a dropped connection) may have come after it did the push, so doing it again here would
    push and log it twice."""
    return (isinstance(e, FileNotFoundError) or isinstance(getattr(e, "reason", None), ConnectionRefusedError)
            or getattr(e, "code", None) == 401)


def main() -> None:
    if off():  # a test run (data_root.off)
        return
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    try:
        out = ask_service(raw)
    except Exception as e:
        if not unanswered(e) or missing():  # no data root here (a plugin-only machine): nothing to push from
            return
        from memory_layer import push_hook  # do the push here (numpy and the store: off the fast path)
        started = time.perf_counter()
        try:
            out = push_hook.respond(json.loads(raw) if raw.strip() else {}, via="fallback")
        except Exception as e2:
            push_hook.log_error(e2, started, via="fallback")
            return
    if out:
        sys.stdout.buffer.write(out.encode("utf-8"))
        sys.stdout.flush()


if __name__ == "__main__":
    try:
        main()
    except Exception:  # never fail the Claude session
        pass
    sys.exit(0)
