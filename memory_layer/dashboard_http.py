"""The dashboard over HTTP: the page at /ui and its read-only JSON at /ui/api/<name> (docs/dashboard.md).

A browser can't send the service's bearer token on a page load, so /ui has its own door: /ui/login takes the
token once (pasted, or in the link `python -m memory_layer.dashboard_http` prints, in the URL *fragment*, which
the browser never sends anywhere) and answers with a cookie holding a keyed hash of it, not the token. The
cookie is HttpOnly, SameSite=Strict and good for /ui only; the bearer token is accepted there too. Only GET
reads data. The POSTs: /ui/login and /ui/logout (a cookie), and the two that change memory, /ui/api/decide and
/ui/api/undo (dashboard_write.py): each needs the CSRF value from GET /ui/api/session in an X-CSRF header, a
JSON body, and no foreign Origin.

Also checked on every /ui request: the Host header must name this machine (a web page on another origin can't
reach the service by DNS rebinding), and replies carry a strict Content-Security-Policy (the page's scripts and
styles are its own files, nothing inline, nothing from outside).
"""

import hashlib
import hmac
import json
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlsplit

import anyio
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from memory_layer import dashboard, dashboard_write
from memory_layer.config import SERVICE_HOST, SERVICE_PORT

UI_DIR = Path(__file__).resolve().parent / "dashboard_ui"
COOKIE = "ml_ui"
COOKIE_DAYS = 30
PUBLIC = {"/ui/login"}  # the sign-in page and its form; /ui/static/* is public too (no data in it)
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]", "::1"}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
       "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
HEADERS = {"Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
           "X-Frame-Options": "DENY", "Cross-Origin-Resource-Policy": "same-origin"}
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".svg": "image/svg+xml", ".woff2": "font/woff2", ".png": "image/png", ".ico": "image/x-icon"}
STATIC_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_failures: list[float] = []  # times of recent bad logins: after five a minute, the door waits


def session_value(secret: str) -> str:
    """What the cookie holds: a keyed hash, so a copy of the cookie is not the token."""
    return hmac.new(secret.encode(), b"memory-layer dashboard session v1", hashlib.sha256).hexdigest()


def host_ok(scope) -> bool:
    host = dict(scope["headers"]).get(b"host", b"").decode("latin-1").lower()
    name = host.rsplit(":", 1)[0] if not host.endswith("]") and ":" in host else host
    return name in LOCAL_HOSTS or name == str(SERVICE_HOST).lower()


def _cookie(scope) -> str:
    raw = dict(scope["headers"]).get(b"cookie", b"").decode("latin-1")
    for part in raw.split(";"):
        k, _, v = part.strip().partition("=")
        if k == COOKIE:
            return v
    return ""


def guard(scope, secret: str) -> tuple[int, str] | None:
    """None if the request may go on, else (status, message). Called for every HTTP request but /health."""
    path = scope["path"]
    if not (path == "/ui" or path.startswith("/ui/")):
        return None  # the MCP tools and the hooks' routes: the bearer token, checked by the caller
    if not host_ok(scope):
        return 421, "wrong host"
    if path in PUBLIC or path.startswith("/ui/static/"):
        return None
    headers = dict(scope["headers"])
    bearer = hmac.compare_digest(headers.get(b"authorization", b""), f"Bearer {secret}".encode())
    cookie = hmac.compare_digest(_cookie(scope).encode(), session_value(secret).encode())
    if bearer or cookie:
        return None
    if path == "/ui":
        return 302, "/ui/login"  # a person opening the page, not a script: send them to the door
    return 401, "sign in at /ui/login"


def csrf_value(secret: str) -> str:
    """The value a write must send back in X-CSRF: a keyed hash of the token, readable only by a page that is signed in
    (a page on another origin can't read the reply, nor send the header without a preflight the service never answers)."""
    return hmac.new(secret.encode(), b"memory-layer dashboard csrf v1", hashlib.sha256).hexdigest()


def origin_ok(request) -> bool:
    origin = request.headers.get("origin")
    return not origin or urlsplit(origin).hostname in {h.strip("[]") for h in LOCAL_HOSTS} | {str(SERVICE_HOST)}


def _reply(body: bytes | str, status=200, type_="text/html; charset=utf-8", extra=None) -> Response:
    headers = {**HEADERS, **(extra or {})}
    return Response(body, status_code=status, media_type=None, headers={"Content-Type": type_, **headers})


def _file(name: str) -> Response:
    if not STATIC_NAME.match(name) or Path(name).suffix not in TYPES:
        return _reply("not found", 404, "text/plain; charset=utf-8")
    f = UI_DIR / name
    if not f.is_file():
        return _reply("not found", 404, "text/plain; charset=utf-8")
    return _reply(f.read_bytes(), 200, TYPES[f.suffix], {"Cache-Control": "no-cache"})


# name -> (function, the query parameters it takes). Every one reads; none writes.
API = {
    "overview": (lambda con, q: dashboard.overview(con), ()),
    "activity": (lambda con, q: dashboard.activity(con, int(q.get("days", 45))), ("days",)),
    "nights": (lambda con, q: dashboard.nights(con), ()),
    "facets": (lambda con, q: dashboard.facets(con), ()),
    "memories": (lambda con, q: dashboard.memories(
        con, kind=q.get("kind", ""), status=q.get("status", ""), who=q.get("who", ""), model=q.get("model", ""),
        project=q.get("project", ""), state=q.get("state", "live"), q=q.get("q", ""), sort=q.get("sort", "recent"),
        min_strength=q.get("min_strength"), max_strength=q.get("max_strength"),
        limit=int(q.get("limit", dashboard.PAGE)), offset=int(q.get("offset", 0))),
        ("kind", "status", "who", "model", "project", "state", "q", "sort", "min_strength", "max_strength", "limit", "offset")),
    "replaced": (lambda con, q: dashboard.replaced(con, int(q.get("limit", 10)), int(q.get("offset", 0))), ("limit", "offset")),
    "changes": (lambda con, q: dashboard.changes(con, q.get("action", ""), int(q.get("limit", dashboard.PAGE)),
                                                 int(q.get("offset", 0))), ("action", "limit", "offset")),
    "graph": (lambda con, q: dashboard.graph(con, q.get("id", ""), int(q.get("depth", 2))), ("id", "depth")),
    "memory": (lambda con, q: dashboard.memory_detail(con, q.get("id", "")), ("id",)),
    "threads": (lambda con, q: dashboard.threads(con, q.get("status", "open")), ("status",)),
    "review": (lambda con, q: dashboard.review(con), ()),
    "notes": (lambda con, q: dashboard.notes(con, project=q.get("project", ""), kind=q.get("kind", ""), q=q.get("q", "")),
              ("project", "kind", "q")),
    "note": (lambda con, q: dashboard.note(con, q.get("path", ""), q.get("rev")), ("path", "rev")),
}


def _run(name: str, params: dict) -> tuple[int, dict]:
    fn, allowed = API[name]
    con = dashboard.view()
    try:
        return 200, fn(con, {k: v for k, v in params.items() if k in allowed})
    except dashboard.NotFound as e:
        return 404, {"error": str(e)}
    except (dashboard.BadRequest, ValueError) as e:
        return 400, {"error": str(e)}
    finally:
        con.close()


def register(server, secret_for_login) -> None:
    """Add the /ui routes to the MCP server's app. `secret_for_login()` returns the service token."""
    if getattr(server, "_dashboard_registered", False):
        return
    server._dashboard_registered = True

    @server.custom_route("/ui", methods=["GET"])
    async def page(request: Request) -> Response:
        return _file("index.html")

    @server.custom_route("/ui/login", methods=["GET"])
    async def login_page(request: Request) -> Response:
        return _file("login.html")

    @server.custom_route("/ui/static/{name}", methods=["GET"])
    async def static(request: Request) -> Response:
        return _file(request.path_params["name"])

    @server.custom_route("/ui/login", methods=["POST"])
    async def login(request: Request) -> Response:
        if not origin_ok(request):
            return JSONResponse({"error": "wrong origin"}, status_code=403, headers=HEADERS)
        now = time.monotonic()
        _failures[:] = [t for t in _failures if now - t < 60]
        if len(_failures) >= 5:
            return JSONResponse({"error": "too many tries, wait a minute"}, status_code=429, headers=HEADERS)
        try:
            given = (await request.json()).get("token", "")
        except Exception:
            given = ""
        secret = secret_for_login()
        if not isinstance(given, str) or not hmac.compare_digest(given.strip().encode(), secret.encode()):
            _failures.append(now)
            return JSONResponse({"error": "that is not the token"}, status_code=401, headers=HEADERS)
        resp = JSONResponse({"ok": True}, headers=HEADERS)
        resp.set_cookie(COOKIE, session_value(secret), max_age=COOKIE_DAYS * 86400, path="/ui", httponly=True,
                        samesite="strict")
        return resp

    @server.custom_route("/ui/logout", methods=["POST"])
    async def logout(request: Request) -> Response:
        resp = JSONResponse({"ok": True}, headers=HEADERS)
        resp.delete_cookie(COOKIE, path="/ui")
        return resp

    @server.custom_route("/ui/api/session", methods=["GET"])
    async def session(request: Request) -> Response:
        return JSONResponse({"csrf": csrf_value(secret_for_login())}, headers={**HEADERS, "Cache-Control": "no-store"})

    async def write(request: Request, fn) -> Response:
        """A write: CSRF value, local Origin and a JSON body checked, then `fn(body)`; a refusal by memory is a 409."""
        if not origin_ok(request):
            return JSONResponse({"error": "wrong origin"}, status_code=403, headers=HEADERS)
        if not hmac.compare_digest(request.headers.get("x-csrf", "").encode(), csrf_value(secret_for_login()).encode()):
            return JSONResponse({"error": "missing or wrong CSRF value: reload the page"}, status_code=403, headers=HEADERS)
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = None
        if not isinstance(body, dict):
            return JSONResponse({"error": "the body must be a JSON object"}, status_code=400, headers=HEADERS)
        try:
            msg = await anyio.to_thread.run_sync(fn, body)
        except ValueError as e:  # memory refusing: already decided, no longer applies, not found
            return JSONResponse({"error": str(e)}, status_code=409, headers=HEADERS)
        except Exception as e:  # noqa: BLE001
            from memory_layer import server  # in the service already
            ollama = server._is_ollama_down(e)
            return JSONResponse({"error": "Ollama is not running, so this can't be applied now" if ollama else f"failed ({type(e).__name__}); see the service log"},
                                status_code=503 if ollama else 500, headers=HEADERS)
        return JSONResponse({"ok": True, "message": msg}, headers={**HEADERS, "Cache-Control": "no-store"})

    @server.custom_route("/ui/api/decide", methods=["POST"])
    async def decide(request: Request) -> Response:
        return await write(request, lambda b: dashboard_write.decide(b.get("id"), b.get("approve"), b.get("note", "")))

    @server.custom_route("/ui/api/undo", methods=["POST"])
    async def undo(request: Request) -> Response:
        return await write(request, lambda b: dashboard_write.undo(b.get("id"), b.get("note", "")))

    @server.custom_route("/ui/api/{name}", methods=["GET"])
    async def api(request: Request) -> Response:
        name = request.path_params["name"]
        if name not in API:
            return JSONResponse({"error": "no such view"}, status_code=404, headers=HEADERS)
        code, body = await anyio.to_thread.run_sync(_run, name, dict(request.query_params))
        return JSONResponse(body, status_code=code, headers={**HEADERS, "Cache-Control": "no-store"})


def login_link() -> str:
    """The sign-in link with the token in the fragment (printed for the person at this machine)."""
    from memory_layer.config import SERVICE_TOKEN_FILE
    token = SERVICE_TOKEN_FILE.read_text(encoding="utf-8").strip()
    return f"http://127.0.0.1:{SERVICE_PORT}/ui/login#{token}"


if __name__ == "__main__":
    print(login_link())
