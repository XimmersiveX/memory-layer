"""The memory service: one long-running process for every Claude Code session (docs/service.md).

It serves the same MCP tools as server.py (`server.server`, the very same object), over HTTP at /mcp
instead of one stdio process per session, plus:
  POST /push    the push hook's work (push_hook.respond) for one message; push_client.py is the hook
  POST /wake    the wake note for a starting session (wake_hook.respond); wake_client.py is the hook
  POST /start-here  the folder's start-here note for a starting session (wake_hook.start_here); start_here_client.py
  POST /turns   a session's new lines, converted and redacted by the client, appended to the service's copy
                (turns.receive); /turns/status says which sessions it is behind on (the SessionStart catch-up).
                archive_transcript.py is the hook
  POST /note    the PreToolUse hook's note saying which session makes a memory call (tool_call_hook.keep)
  GET  /health  "ok", for the hook's quick check and for people
  GET  /ui      the dashboard, a read-only look at the memory (dashboard.py, dashboard_http.py; docs/dashboard.md)
Every route but /health needs `Authorization: Bearer <token>`; the token is in SERVICE_TOKEN_FILE, made
on the first start. It listens on SERVICE_HOST (127.0.0.1 for now: this machine only).

Stateless MCP with JSON replies: the tools keep no state per connection, so a session left open for days
can't outlive a server-side session (the library drops idle ones after 30 minutes).

What still works only because the service and the sessions share this disk (the plugin step moves them):
the PreToolUse hook's notes (system/handoff), recall's look at the session's transcript, and the hooks'
token file (system/service.token). Claude Code sends no session id to an HTTP server (checked with a header log: only
`claudecode/toolUseId` in each call's _meta), so the PreToolUse note stays how a call finds its session.

The unit sets MEMORY_LAYER_CLIENT=code (only Claude Code connects), as the stdio entry in ~/.claude.json
does for the per-session server. A code change takes effect on restart: `systemctl --user restart memory-service`.
Run by hand: python -m memory_layer.service
"""

import hmac
import logging
import os
import secrets
import sys
import time

import anyio
import uvicorn
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response

from memory_layer import dashboard_http, push_hook, tool_call_hook, transcript_index, turns, wake_hook
from memory_layer.config import SERVICE_HOST, SERVICE_PORT, SERVICE_STOP_SECONDS, SERVICE_TOKEN_FILE, SYSTEM_DIR
from memory_layer.server import server

log = logging.getLogger("memory-service")


def token() -> str:
    """The service's token, made once, readable by this user only. A new one must also go into each client's
    copy of it, the plugin's `token` setting for Claude Code (docs/plugin.md), or every call is refused."""
    if not SERVICE_TOKEN_FILE.exists():
        fd = os.open(SERVICE_TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(secrets.token_urlsafe(32) + "\n")
        log.warning("made a new token in %s: put it in each client's Authorization header", SERVICE_TOKEN_FILE)
    return SERVICE_TOKEN_FILE.read_text(encoding="utf-8").strip()


@server.custom_route("/health", methods=["GET"])
async def health(request: Request) -> Response:
    return PlainTextResponse("ok")


@server.custom_route("/wake", methods=["POST"])
async def wake(request: Request) -> Response:
    """Body: the SessionStart hook's stdin JSON. Reply: what the hook prints (wake_hook.respond)."""
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    out = await anyio.to_thread.run_sync(wake_hook.respond, payload if isinstance(payload, dict) else {})
    return PlainTextResponse(out)


@server.custom_route("/start-here", methods=["POST"])
async def start_here(request: Request) -> Response:
    """Body: the SessionStart hook's stdin JSON. Reply: what start_here_client.py prints ("" for no note)."""
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    out = await anyio.to_thread.run_sync(wake_hook.start_here, payload if isinstance(payload, dict) else {})
    return PlainTextResponse(out)


@server.custom_route("/push", methods=["POST"])
async def push(request: Request) -> Response:
    """Body: the hook's stdin JSON, as Claude Code sent it. Reply: what the hook prints ("" for nothing)."""
    started = time.perf_counter()
    try:
        payload = await request.json()
        out = await anyio.to_thread.run_sync(push_hook.respond, payload if isinstance(payload, dict) else {}, "service")
    except Exception as e:  # a bad message or a store error: push nothing, as the hook does
        push_hook.log_error(e, started, via="service")
        out = ""
    return PlainTextResponse(out)


@server.custom_route("/note", methods=["POST"])
async def note_in(request: Request) -> Response:
    """Body: the PreToolUse hook's note (tool_call_hook.entry_for), from any machine. Kept under the server's
    system/ (tool_call_hook.keep) for take_hook_note to find when the tool call arrives."""
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "not JSON"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"error": "not an object"}, status_code=400)
    await anyio.to_thread.run_sync(tool_call_hook.keep, body, SYSTEM_DIR)
    return JSONResponse({"ok": True})


@server.custom_route("/turns", methods=["POST"])
async def turns_in(request: Request) -> Response:
    """Body: a session's new lines, converted by the client (archive_transcript.py). Reply: {at} (turns.receive).
    The session's new turns are then indexed on the index's own thread (transcript_index.py)."""
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "not JSON"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"error": "not an object"}, status_code=400)
    code, reply = await anyio.to_thread.run_sync(turns.receive, body)
    if code == 200:
        transcript_index.schedule(str(body["session"]))
    return JSONResponse(reply, status_code=code)


@server.custom_route("/turns/status", methods=["POST"])
async def turns_status(request: Request) -> Response:
    """Body: {sessions: {id: lines}} from a SessionStart catch-up. Reply: {behind: {id: lines the copy has}}."""
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "not JSON"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"error": "not an object"}, status_code=400)
    return JSONResponse(await anyio.to_thread.run_sync(turns.status, body))


def app(secret: str):
    """The HTTP app: the MCP tools and the routes above, behind the token; /ui has its own door
    (dashboard_http.guard: a cookie from /ui/login, or the token)."""
    dashboard_http.register(server, token)
    inner = server.streamable_http_app(stateless_http=True, json_response=True, host=SERVICE_HOST)
    expected = f"Bearer {secret}".encode()

    async def guarded(scope, receive, send):
        if scope["type"] == "http" and scope["path"] != "/health":
            if scope["path"] == "/ui" or scope["path"].startswith("/ui/"):
                refused = dashboard_http.guard(scope, secret)
                if refused:
                    reply = (RedirectResponse(refused[1], status_code=302) if refused[0] == 302
                             else JSONResponse({"error": refused[1]}, status_code=refused[0]))
                    await reply(scope, receive, send)
                    return
            else:
                given = dict(scope["headers"]).get(b"authorization", b"")
                if not hmac.compare_digest(given, expected):
                    await JSONResponse({"error": "unauthorized"}, status_code=401)(scope, receive, send)
                    return
        await inner(scope, receive, send)

    return guarded


def main() -> None:
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    try:  # threads an older process opened without a due date; wrap-ups' moments still labelled ingest
        from memory_layer import memory
        con = memory.connect()
        try:
            memory.fill_thread_dues(con)
            n = memory.relabel_wrapped_moments(con)
            if n:
                logging.getLogger(__name__).warning("relabelled %d wrap-up moment(s) from 'ingest'", n)
        finally:
            con.close()
    except Exception as e:  # noqa: BLE001  never keep the service from starting
        logging.getLogger(__name__).warning("start-up fixes not applied: %s", e)
    transcript_index.schedule_all()  # sessions the index missed (or all of them, the first time), in the background
    # Claude Code keeps its MCP stream open, so a graceful stop would wait for it forever (systemd then
    # killed it after 90 s on every restart); in-flight requests get SERVICE_STOP_SECONDS.
    uvicorn.run(app(token()), host=SERVICE_HOST, port=SERVICE_PORT, log_level="warning",
                timeout_graceful_shutdown=SERVICE_STOP_SECONDS)


if __name__ == "__main__":
    main()
