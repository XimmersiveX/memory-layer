"""Dashboard test: the data layer (read-only) and its writes and its HTTP door (memory_layer/dashboard.py, dashboard_http.py).

Part A, the data layer on a throwaway store with made-up rows (no Ollama, no Claude calls):
  - overview counts, live/cold/superseded states, filters, search, sorts, paging, bad parameters refused
  - a memory's detail: links, the replaced-by chain, its use log, the strength curve falling
  - threads, the review queue with its "would" line and the judge's view, the changes log, notes and a revision
  - reading never counts as use: every view called, no strength, last_used or use row changed; the store is read-only
Part B, the service over HTTP (a spare port):
  - the two writes (decide a proposal, undo a change): refused without a sign-in, the CSRF value or with a foreign Origin;
    a reject and an approve apply and match the tool's messages; a second decision or undo is a 409 with the reason
  - /ui sends a person to /ui/login; the API refuses without a cookie or token (401); a wrong token is refused
  - the right token gives a cookie (HttpOnly, SameSite=Strict, /ui only) that is a hash, not the token, and the cookie works
  - five bad tries and the door waits; a foreign Host header is refused (421); headers carry the strict CSP
  - static files: only whitelisted names, no path tricks; the MCP routes still need the bearer token (a /ui cookie is no use there)
Part C, the page's own files (static check): nothing inline, no innerHTML-style sinks, nothing loaded from outside,
  every file the pages name exists.

Throwaway data folder (memory-layer-tests/dashboard-test); real memory is untouched.
Run: ~/.local/share/memory-layer/venv/bin/python scripts/dashboard_test.py
"""

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "dashboard-test"
shutil.rmtree(TEST_DATA, ignore_errors=True)
os.environ["MEMORY_LAYER_DATA"] = str(TEST_DATA)  # before importing memory_layer
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from memory_layer import dashboard, memory  # noqa: E402

results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ""))
    results.append(bool(ok))


def raises(exc, fn, *a, **k) -> bool:
    try:
        fn(*a, **k)
    except exc:
        return True
    except Exception:  # noqa: BLE001
        return False
    return False


NOW = datetime.now().replace(microsecond=0)


def ago(days: float) -> str:
    return (NOW - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")


EMB = np.zeros(1024, dtype=np.float32).tobytes()
EVIL = '<img src=x onerror=alert(1)> & "quotes"'

# ---------- Part A: the data layer ----------

con = memory.connect()


def put(id_, kind, text, *, title=None, details=None, who=None, status=None, strength=1.0, last_used=None, half_life=30.0,
        superseded_by=None, source_id=None, model="claude-opus-5-5", created=None, origin="wrap_up", session_id=None):
    cols = ("id", "kind", "text", "title", "details", "who", "status", "tier", "meaningful", "strength", "last_used", "half_life",
            "superseded_by", "source_id", "session_id", "origin", "embedding", "created", "updated", "model", "model_from")
    vals = (id_, kind, text, title, json.dumps(details) if details else None, who, status, "normal", 0, strength,
            last_used or ago(1), half_life, superseded_by, source_id, session_id or id_, origin, EMB, created or ago(5),
            created or ago(5), model, "transcript")
    con.execute(f"INSERT INTO memories ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", vals)


M1 = "a" * 32
F_LIVE, F_COLD, F_OLD, F_SRC, F_EVIL = "b1" * 16, "b2" * 16, "b3" * 16, "b4" * 16, "b5" * 16
put(M1, "moment", "Tended the garden and fixed the gate.", title="Garden day",
    details={"project": "garden", "cwd": "/home/x/garden", "started": ago(5), "decisions": ["use cedar"], "open_items": ["paint it"],
             "keep": "cedar lasts"})
put(F_LIVE, "fact", "The gate is cedar.", who="user", status="decided", strength=0.9, last_used=ago(2), source_id=M1)
put(F_COLD, "fact", "The shed key is under the pot.", who="claude", status="stated", strength=0.3, last_used=ago(400),
    half_life=30.0, model="claude-sonnet-5-5")
put(F_OLD, "fact", "The gate is pine.", who="user", status="stated", superseded_by=F_LIVE, last_used=ago(30), source_id=M1)
put(F_SRC, "fact", "Paint the gate in spring.", who="both", status="planned", strength=0.5, last_used=ago(10), half_life=60.0,
    source_id=M1, model=None)
put(F_EVIL, "fact", EVIL, who="claude", status="lesson", strength=0.7, last_used=ago(3), source_id=M1)
con.execute("INSERT INTO links (a, b, kind, reason, created) VALUES (?,?,?,?,?)", (F_LIVE, F_OLD, "corrects", "measured", ago(2)))
for i, how in enumerate(("recall", "recall_used", "push_used")):
    con.execute("INSERT INTO uses (memory_id, at, how, score, query) VALUES (?,?,?,?,?)", (F_LIVE, ago(3 - i), how, 0.7, "gate wood"))
con.execute("INSERT INTO uses (memory_id, at, how, score, query) VALUES (?,?,?,?,?)", (M1, ago(1), "open", None, M1[:8]))
con.execute("INSERT INTO threads (id, text, project, status, origin, opened, strength, last_used, half_life, embedding, updated)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)", ("t" * 32, "Paint the gate by 2027-04-01.", "garden", "open", "wrap_up", ago(4), 1.0,
                                               ago(4), 30.0, EMB, ago(4)))
con.execute("INSERT INTO threads (id, text, status, origin, opened, closed, strength, last_used, half_life, embedding, updated)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)", ("u" * 32, "Buy cedar.", "done", "wrap_up", ago(9), ago(8), 1.0, ago(9), 30.0, EMB, ago(8)))
con.execute("INSERT INTO review (id, kind, payload, status, created, reason, source, judged, judge_why, judge_model)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("r" * 32, "merge", json.dumps({"keep": F_LIVE, "drop": F_OLD}), "open", ago(1), "Same gate, said twice.", "finder",
             "approve", "Both name the gate.", "claude-opus-5-5"))
con.execute("INSERT INTO changes (id, at, review_id, action, what, why, model, undo) VALUES (?,?,?,?,?,?,?,?)",
            ("c" * 32, ago(1), "x" * 32, "sorted", f"retire fact (id {F_OLD[:8]})", "newer fact settles it", "claude-opus-5-5", "[]"))
con.execute("INSERT INTO personal.notes (id, path, kind, title, body, rev, project, scope, provenance, trust, strength, last_used,"
            " half_life, created, updated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("n" * 32, "garden/start-here.md", "note", "garden: start here", "# Garden\n\nPaint the gate. " + EVIL, 2, "garden",
             "personal", "claude", "claude", 1.0, ago(1), 90.0, ago(6), ago(1)))
con.execute("INSERT INTO personal.note_revisions (note_id, rev, body, action, who, model, at, reason) VALUES (?,?,?,?,?,?,?,?)",
            ("n" * 32, 1, "# Garden\n\nfirst", "create", "claude", "claude-opus-5-5", ago(6), "start"))
con.execute("INSERT INTO personal.note_revisions (note_id, rev, body, action, who, model, at, reason) VALUES (?,?,?,?,?,?,?,?)",
            ("n" * 32, 2, "# Garden\n\nPaint the gate. " + EVIL, "edit", "claude", "claude-opus-5-5", ago(1), "paint"))
con.commit()
con.close()
(TEST_DATA / "system").mkdir(exist_ok=True)
(TEST_DATA / "system" / "night.json").write_text(json.dumps({"night": "x", "finished": NOW.strftime("%Y-%m-%dT%H:%M:%S"), "proposals": 1,
                                                              "judge": {"applied": 0, "rejected": 0}}))
with open(TEST_DATA / "system" / "pushes.jsonl", "w") as f:
    for i in range(3):
        f.write(json.dumps({"at": ago(0.1 * i), "mode": "on", "would_push": [{"id": F_LIVE}] if i == 0 else []}) + "\n")
    f.write(json.dumps({"at": ago(40), "mode": "on", "would_push": [], "pad": "x" * 2_500_000}) + "\n")  # older than any tail read
    for i in range(3):
        f.write(json.dumps({"at": ago(0.1 * i), "mode": "on", "would_push": []}) + "\n")
    f.write("not json\n")


def snapshot() -> tuple:
    c = sqlite3_read()
    try:
        return (c.execute("SELECT id, strength, last_used, half_life FROM memories ORDER BY id").fetchall(),
                c.execute("SELECT COUNT(*) FROM uses").fetchone()[0],
                c.execute("SELECT id, strength, last_used FROM personal.notes ORDER BY id").fetchall(),
                c.execute("SELECT COUNT(*) FROM personal.note_uses").fetchone()[0])
    finally:
        c.close()


def sqlite3_read():
    return dashboard.view()


before = snapshot()
v = dashboard.view()
ov = dashboard.overview(v)
c = ov["counts"]
check("overview: live facts and moments counted", (c["live_facts"], c["live_moments"]) == (3, 1), str(c))
check("overview: one cold, one superseded", (c["cold"], c["superseded"]) == (1, 1), str(c))
check("overview: threads, reviews, notes, uses", (c["threads_open"], c["reviews_open"], c["notes"]["personal"], c["uses"]) == (1, 1, 1, 4), str(c))
check("overview: strength bins sum to the live memories", sum(ov["strength_bins"]) == 4, str(ov["strength_bins"]))
check("overview: the night's line and the writer mix", ov["night"]["line"] and "claude-opus-5-5" in ov["live_by_model"], str(ov["night"]))
check("overview: going cold is soonest first", [x["days_to_cold"] for x in ov["going_cold"]] ==
      sorted(x["days_to_cold"] for x in ov["going_cold"]))

allm = dashboard.memories(v, state="all")
check("memories: all five facts and the moment", allm["total"] == 6, str(allm["total"]))
check("memories: states", {m["id"]: m["state"] for m in allm["items"]}[F_COLD] == "cold" and
      {m["id"]: m["state"] for m in allm["items"]}[F_OLD] == "superseded")
check("memories: the default shows live only", dashboard.memories(v)["total"] == 4)
check("memories: state=cold finds the cold fact", [m["id"] for m in dashboard.memories(v, state="cold")["items"]] == [F_COLD])
check("memories: filter by who and model", [m["id"] for m in dashboard.memories(v, who="claude", model="claude-sonnet-5-5", state="all")["items"]] == [F_COLD])
check("memories: a fact takes its moment's project", {m["id"] for m in dashboard.memories(v, project="garden", state="all")["items"]} ==
      {M1, F_LIVE, F_OLD, F_SRC, F_EVIL})
check("memories: search finds text, case-insensitive, % is literal",
      [m["id"] for m in dashboard.memories(v, q="CEDAR", state="all")["items"]] == [F_LIVE] and
      dashboard.memories(v, q="100%", state="all")["total"] == 0)
check("memories: search by id prefix", [m["id"] for m in dashboard.memories(v, q=F_COLD[:8], state="all")["items"]] == [F_COLD])
check("memories: sorted by strength", [m["id"] for m in dashboard.memories(v, kind="fact", sort="strength")["items"]][0] == F_LIVE)
check("memories: paging", len(dashboard.memories(v, state="all", limit=2, offset=0)["items"]) == 2 and
      len(dashboard.memories(v, state="all", limit=2, offset=5)["items"]) == 1)
check("memories: bad sort, state or limit text refused", raises(dashboard.BadRequest, dashboard.memories, v, sort="x") and
      raises(dashboard.BadRequest, dashboard.memories, v, state="x") and raises(ValueError, dashboard.memories, v, limit="x"))
check("memories: a moment carries its title", [m for m in allm["items"] if m["id"] == M1][0]["title"] == "Garden day")
check("memories: the evil text comes back as plain data", any(m["text"] == EVIL for m in allm["items"]))

d = dashboard.memory_detail(v, F_LIVE[:10])
check("detail: by id prefix, full text, uses log", d["memory"]["text"] == "The gate is cedar." and len(d["uses"]) == 3 and d["memory"]["uses"] == 3)
check("detail: the corrects link and what it replaces", d["links"][0]["kind"] == "corrects" and [x["id"] for x in d["replaces"]] == [F_OLD])
check("detail: the source moment", d["source"]["id"] == M1)
dm = dashboard.memory_detail(v, M1)
check("detail: a moment's decisions, open items and the facts from it", dm["memory"]["decisions"] == ["use cedar"] and
      dm["memory"]["open_items"] == ["paint it"] and {x["id"] for x in dm["facts_from_here"]} == {F_LIVE, F_SRC, F_EVIL})
do = dashboard.memory_detail(v, F_OLD)
check("detail: a replaced fact points to its replacement and has no curve", do["replaced_by"]["id"] == F_LIVE and do["curve"] == [])
check("detail: the curve falls and starts at the strength now", d["curve"][0]["strength"] == d["memory"]["strength"] and
      d["curve"][-1]["strength"] < d["curve"][0]["strength"])
check("detail: the change log names it", dashboard.memory_detail(v, F_OLD)["changes"][0]["id"] == "c" * 32)
check("detail: unknown and too-short ids are NotFound", raises(dashboard.NotFound, dashboard.memory_detail, v, "zzzzzzzz") and
      raises(dashboard.NotFound, dashboard.memory_detail, v, "b"))

th = dashboard.threads(v)
check("threads: open ones with a due date from the text", len(th["items"]) == 1 and th["items"][0]["due"] == "2027-04-01", str(th))
check("threads: done ones on request", [t["status"] for t in dashboard.threads(v, "done")["items"]] == ["done"] and
      len(dashboard.threads(v, "all")["items"]) == 2 and raises(dashboard.BadRequest, dashboard.threads, v, "x"))
rv = dashboard.review(v)
check("review: the open proposal says what it would do, with labels", len(rv["open"]) == 1 and "keep fact" in rv["open"][0]["would"] and
      "The gate is cedar" in rv["open"][0]["would"], rv["open"][0]["would"] if rv["open"] else "")
check("review: the judge's view", rv["open"][0]["judge"]["view"] == "approve" and rv["open"][0]["expires_in_days"] > 0)
check("review: carries the proposals only (the log has its own view)", "changes" not in rv)
ch = dashboard.changes(v)
check("changes: the log, its total and every kind of change", ch["total"] == 1 and ch["items"][0]["action"] == "sorted" and ch["actions"] == ["sorted"], str(ch))
check("changes: filter by kind, paging past the end, bad numbers refused",
      dashboard.changes(v, "nope")["total"] == 0 and dashboard.changes(v, "sorted")["total"] == 1 and
      dashboard.changes(v, limit=1, offset=5)["items"] == [] and dashboard.changes(v, limit=1, offset=5)["total"] == 1 and
      raises(ValueError, dashboard.changes, v, "", "x"))
rp = dashboard.replaced(v)
check("replaced: the old and the new text whole, the link and why", rp["total"] == 1 and rp["items"][0]["old"]["id"] == F_OLD and
      rp["items"][0]["new"]["id"] == F_LIVE and not rp["items"][0]["new"]["text_cut"] and rp["items"][0]["link"]["kind"] == "corrects" and
      rp["items"][0]["why"] == "newer fact settles it", str(rp))
check("replaced: paging past the end is empty", dashboard.replaced(v, limit=5, offset=9)["items"] == [] and dashboard.replaced(v, limit=5, offset=9)["total"] == 1)
gr = dashboard.graph(v, F_LIVE[:10])
check("graph: the memory, what it links to, and the links between them", gr["center"] == F_LIVE and {n["id"] for n in gr["nodes"]} == {F_LIVE, F_OLD}
      and {n["id"]: n["distance"] for n in gr["nodes"]}[F_OLD] == 1 and {e["kind"] for e in gr["edges"]} == {"corrects", "replaced"}, str(gr["edges"]))
check("graph: a memory with no links is alone; an unknown id is NotFound; depth is clamped",
      [n["id"] for n in dashboard.graph(v, F_COLD)["nodes"]] == [F_COLD] and raises(dashboard.NotFound, dashboard.graph, v, "zzzzzzzz") and
      dashboard.graph(v, F_LIVE, depth=99)["depth"] == 2)
pi = dashboard.project_info
check("project names: a path slug, a drive slug, a worktree, a scratch session, nothing",
      pi("-mnt-games-dev-memory-layer")["name"] == "memory-layer" and pi("D--dev-memory-layer")["name"] == "memory-layer" and
      pi("D--dev-memory-layer")["hint"] == "D:" and pi("-mnt-games-dev-x--claude-worktrees-abc")["hint"] == "worktree" and
      pi("garden")["name"] == "garden" and pi("") is None and
      pi("scratch-2026-12-03-fix-the-gate-1a2b3c4d") == {"slug": "scratch-2026-12-03-fix-the-gate-1a2b3c4d", "name": "scratch",
                                                      "hint": "fix the gate", "scratch": True, "date": "2026-12-03"}, str(pi("scratch-2026-12-03-fix-the-gate-1a2b3c4d")))
check("a card carries its project's clean name", [m for m in allm["items"] if m["id"] == M1][0]["project_info"]["name"] == "garden")
band = lambda lo, hi: {m["id"] for m in dashboard.memories(v, state="all", min_strength=lo, max_strength=hi)["items"]}  # noqa: E731
check("memories: a strength range keeps the memories inside it (the top end counts for 1)",
      F_LIVE in band(0.8, 1) and F_SRC not in band(0.8, 1) and F_LIVE not in band(0, 0.5) and band(1.0, 1.0) <= {F_LIVE, M1} and
      band(0, 1) == {m["id"] for m in allm["items"]} and band("", "") == band(None, None),
      str({m["id"][:4]: m["strength"] for m in allm["items"]}))
check("memories: a strength bound outside 0 to 1, or not a number, is refused",
      raises(dashboard.BadRequest, dashboard.memories, v, min_strength="x") and raises(dashboard.BadRequest, dashboard.memories, v, max_strength=2) and
      raises(dashboard.BadRequest, dashboard.memories, v, min_strength=-0.1))
nl = dashboard.notes(v)
check("notes: listed with project and size", nl["total"] == 1 and nl["projects"] == ["garden"] and nl["items"][0]["size"] > 10)
check("notes: search the body", dashboard.notes(v, q="paint")["total"] == 1 and dashboard.notes(v, q="nothing-here")["total"] == 0)
nt = dashboard.note(v, "garden/start-here.md")
check("note: body, rev, revisions newest first", nt["rev"] == 2 and "Paint the gate" in nt["body"] and [r["rev"] for r in nt["revisions"]] == [2, 1])
check("note: an old revision's body", dashboard.note(v, "garden/start-here.md", 1)["body"].endswith("first") and
      dashboard.note(v, "garden/start-here.md", 1)["shown_rev"] == 1)
check("note: unknown path or revision is NotFound", raises(dashboard.NotFound, dashboard.note, v, "no/such.md") and
      raises(dashboard.NotFound, dashboard.note, v, "garden/start-here.md", 9))
a = dashboard.activity(v, days=7)
check("activity: seven days, the push log's lines counted, a bad line skipped",
      len(a["days"]) == 7 and sum(x["prompts"] for x in a["days"]) == 6 and sum(x["pushed"] for x in a["days"]) == 1, str(a["days"][-1]))
check("activity: a moment opened by its id is counted", sum(x["open"] for x in a["days"]) == 1, str(a["days"]))
check("activity: the push log's old days are counted though the file is large (no tail cut)",
      dashboard.activity(v, days=45)["days"][4]["prompts"] == 1, str(dashboard.activity(v, days=45)["days"][4]))
check("activity: days is clamped", len(dashboard.activity(v, days=10**9)["days"]) == 366 and len(dashboard.activity(v, days=0)["days"]) == 1)
check("search: '%' and '_' match nothing special, a hex word still finds an id",
      dashboard.memories(v, q="%", state="all")["total"] == 0 and dashboard.memories(v, q="_", state="all")["total"] == 0 and
      dashboard.memories(v, q="dead", state="all")["total"] == 0 and dashboard.memories(v, q=F_COLD[:8].upper(), state="all")["total"] == 1)
check("facets and nights answer", "claude" in dashboard.facets(v)["who"] and dashboard.facets(v)["project"][0]["slug"] == "garden" and
      dashboard.nights(v)["runs"] == [])
check("the view is read-only", raises(Exception, v.execute, "UPDATE memories SET strength = 0") and
      raises(Exception, v.execute, "INSERT INTO uses (memory_id, at, how) VALUES ('a','b','c')"))
v.close()
check("reading changed nothing: no strength, last_used, half-life, use or note use", snapshot() == before)

# ---------- Part B: over HTTP ----------

with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    PORT = s.getsockname()[1]
URL = f"http://127.0.0.1:{PORT}"
ENV = {**{k: v for k, v in os.environ.items() if not k.startswith("MEMORY_LAYER_")},
       "MEMORY_LAYER_DATA": str(TEST_DATA), "MEMORY_LAYER_PORT": str(PORT), "PYTHONWARNINGS": "ignore"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def http(path: str, data=None, headers=None, method=None):
    req = urllib.request.Request(URL + path, data=data, headers=headers or {}, method=method or ("POST" if data is not None else "GET"))
    try:
        with OPENER.open(req, timeout=30) as r:
            return r.status, r.read().decode(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), e.headers


service = subprocess.Popen([sys.executable, "-m", "memory_layer.service"], cwd=ROOT, env=ENV, stdout=subprocess.DEVNULL,
                           stderr=subprocess.PIPE)
try:
    for _ in range(100):
        try:
            if http("/health")[:2] == (200, "ok"):
                break
        except OSError:
            time.sleep(0.1)
    else:
        raise SystemExit("the service didn't start: " + service.stderr.read().decode()[-2000:])
    token = (TEST_DATA / "system" / "service.token").read_text().strip()
    JSON = {"Content-Type": "application/json"}

    st, _, h = http("/ui")
    check("/ui without a cookie: sent to /ui/login", st == 302 and h["Location"].endswith("/ui/login"), f"{st} {h.get('Location')}")
    check("the API without a cookie or token: 401", http("/ui/api/overview")[0] == 401)
    check("the API with the bearer token works", http("/ui/api/overview", headers={"Authorization": f"Bearer {token}"})[0] == 200)
    st, _, h = http("/ui/login", json.dumps({"token": "wrong"}).encode(), JSON)
    check("a wrong token is refused", st == 401 and "set-cookie" not in {k.lower() for k in h})
    st, body, h = http("/ui/login", json.dumps({"token": token}).encode(), JSON)
    cookie = h.get("Set-Cookie", "")
    check("the right token: a cookie, HttpOnly, SameSite=Strict, Path=/ui", st == 200 and "HttpOnly" in cookie and
          "SameSite=strict" in cookie.replace("Strict", "strict") and "Path=/ui" in cookie, cookie)
    value = cookie.split(";")[0].split("=", 1)[1]
    check("the cookie is a hash, not the token", token not in cookie and len(value) == 64)
    CK = {"Cookie": f"ml_ui={value}"}
    st, body, h = http("/ui/api/overview", headers=CK)
    check("the cookie opens the API", st == 200 and json.loads(body)["counts"]["live_facts"] == 3)
    check("replies carry the strict CSP and no-store", "default-src 'none'" in h["Content-Security-Policy"] and h["Cache-Control"] == "no-store"
          and h["X-Content-Type-Options"] == "nosniff", str(dict(h)))
    check("a memory by id over HTTP", json.loads(http(f"/ui/api/memory?id={F_LIVE[:8]}", headers=CK)[1])["memory"]["text"] == "The gate is cedar.")
    check("the new views over HTTP: changes, replaced, graph, a strength range",
          json.loads(http("/ui/api/changes?limit=1", headers=CK)[1])["total"] == 1 and json.loads(http("/ui/api/replaced", headers=CK)[1])["total"] == 1 and
          len(json.loads(http(f"/ui/api/graph?id={F_LIVE[:8]}", headers=CK)[1])["nodes"]) == 2 and
          json.loads(http("/ui/api/memories?min_strength=0.8", headers=CK)[1])["total"] >= 1 and http("/ui/api/memories?min_strength=9", headers=CK)[0] == 400)
    check("a bad parameter is a 400, an unknown id a 404, an unknown view a 404",
          http("/ui/api/memories?sort=x", headers=CK)[0] == 400 and http("/ui/api/memory?id=zzzz", headers=CK)[0] == 404 and
          http("/ui/api/nope", headers=CK)[0] == 404)
    check("the cookie is no use on the MCP and hook routes", http("/mcp", b"{}", {**JSON, **CK})[0] == 401 and
          http("/push", b"{}", {**JSON, **CK})[0] == 401 and http("/wake", b"{}", {**JSON, **CK})[0] == 401)
    check("a foreign Host is refused", http("/ui/api/overview", headers={**CK, "Host": "evil.example"})[0] == 421)
    check("a foreign Origin can't log in", http("/ui/login", json.dumps({"token": token}).encode(),
                                                {**JSON, "Origin": "http://evil.example"})[0] == 403)
    check("sign out clears the cookie", "ml_ui=" in http("/ui/logout", b"{}", {**JSON, **CK})[2].get("Set-Cookie", ""))
    check("static: only whitelisted names; no traversal", http("/ui/static/..%2Fservice.py")[0] == 404 and
          http("/ui/static/nope.js")[0] == 404 and http("/ui/static/.hidden")[0] == 404)
    check("the page and the sign-in page are served, with the CSP", http("/ui", headers=CK)[0] == 200 and http("/ui/login")[0] == 200)
    check("reading over HTTP changed nothing either", snapshot() == before)
    # ---- the two writes: decide a proposal, undo a change ----
    wc = memory.connect()
    for rid, kind, payload in (("s" * 32, "merge", {"keep": F_LIVE, "drop": F_SRC}),
                               ("q" * 32, "thread_closure", {"thread": "t" * 32, "status": "done", "note": ""})):
        wc.execute("INSERT INTO review (id, kind, payload, status, created, reason, source) VALUES (?,?,?,?,?,?,?)",
                   (rid, kind, json.dumps(payload), "open", ago(1), "test", "finder"))
    wc.commit()
    wc.close()
    csrf = json.loads(http("/ui/api/session", headers=CK)[1])["csrf"]
    W = {**JSON, **CK}
    body = lambda **k: json.dumps(k).encode()  # noqa: E731
    check("the CSRF value is a hash, not the token, and the session route needs a sign-in", token not in csrf and len(csrf) == 64 and
          http("/ui/api/session")[0] == 401)
    check("a write without the CSRF value, or with a wrong one, is refused (403)",
          http("/ui/api/decide", body(id="s" * 32, approve=False), W)[0] == 403 and
          http("/ui/api/decide", body(id="s" * 32, approve=False), {**W, "X-CSRF": "nope"})[0] == 403)
    check("the bearer token alone is no CSRF value either", http("/ui/api/decide", body(id="s" * 32, approve=False),
                                                                 {**JSON, "Authorization": f"Bearer {token}"})[0] == 403)
    check("a foreign Origin is refused even with the right CSRF value",
          http("/ui/api/decide", body(id="s" * 32, approve=False), {**W, "X-CSRF": csrf, "Origin": "http://evil.example"})[0] == 403)
    check("a write without a sign-in is 401", http("/ui/api/decide", body(id="s" * 32, approve=False), {**JSON, "X-CSRF": csrf})[0] == 401)
    WC = {**W, "X-CSRF": csrf}
    check("a body that is not a JSON object is a 400", http("/ui/api/decide", b"[1]", WC)[0] == 400 and
          http("/ui/api/decide", b"nonsense", WC)[0] == 400)
    check("refused writes changed nothing: both proposals still open",
          len(dashboard.review(dashboard.view())["open"]) == 3)
    check("approve must be true or false, an id is needed (409)", http("/ui/api/decide", body(id="s" * 32, approve="yes"), WC)[0] == 409 and
          http("/ui/api/decide", body(approve=True), WC)[0] == 409)
    st, out, _ = http("/ui/api/decide", body(id="s" * 32, approve=False, note="not now"), WC)
    check("reject over HTTP: 200, the message says what was dropped", st == 200 and json.loads(out)["message"].startswith("Rejected: "), out)
    rv = dashboard.review(dashboard.view())
    rej = [p for p in rv["decided"] if p["id"] == "s" * 32]
    check("the proposal is rejected with the note, and no longer open", rej and rej[0]["status"] == "rejected" and rej[0]["note"] == "not now" and
          "s" * 32 not in {p["id"] for p in rv["open"]})
    st, out, _ = http("/ui/api/decide", body(id="s" * 32, approve=True), WC)
    check("deciding it again is refused with the reason (409)", st == 409 and "already rejected" in json.loads(out)["error"], out)
    st, out, _ = http("/ui/api/decide", body(id="q" * 32, approve=True), WC)
    check("approve over HTTP applies it: 200 and the message from the same code as the tool", st == 200 and json.loads(out)["message"].startswith("Closed (done)"), out)
    check("approved: the thread is done, the proposal approved",
          "t" * 32 in {t["id"] for t in dashboard.threads(dashboard.view(), "done")["items"]} and
          [p["status"] for p in dashboard.review(dashboard.view())["decided"] if p["id"] == "q" * 32] == ["approved"])
    st, out, _ = http("/ui/api/undo", body(id="c" * 32, note="oops"), WC)
    check("undo over HTTP: 200", st == 200, out)
    check("the change is marked undone; undoing it again is refused (409)",
          dashboard.changes(dashboard.view())["items"][0]["undone"] and
          http("/ui/api/undo", body(id="c" * 32), WC)[0] == 409 and http("/ui/api/undo", body(id="zzzzzzzz"), WC)[0] == 409)
    for _ in range(6):  # the door waits after five bad tries
        last = http("/ui/login", json.dumps({"token": "x"}).encode(), JSON)[0]
    check("six bad tries in a row: the door waits (429), even for the right token",
          last == 429 and http("/ui/login", json.dumps({"token": token}).encode(), JSON)[0] == 429)
finally:
    service.terminate()
    try:
        service.wait(10)
    except subprocess.TimeoutExpired:
        service.kill()

# ---------- Part C: the page's own files ----------

UI = ROOT / "memory_layer" / "dashboard_ui"
files = sorted(p for p in UI.iterdir() if p.is_file()) if UI.is_dir() else []
check("the page has its files (index, sign-in)", {"index.html", "login.html"} <= {p.name for p in files}, str([p.name for p in files]))
SINKS = re.compile(r"\.innerHTML|\.outerHTML|insertAdjacentHTML|document\.write|\beval\s*\(|new\s+Function\s*\(|setTimeout\s*\(\s*['\"`]|"
                   r"srcdoc|javascript:", re.I)
bad = []
for p in files:
    text = p.read_text(encoding="utf-8", errors="replace")
    if p.suffix == ".js" and SINKS.search(text):
        bad.append(f"{p.name}: {SINKS.search(text).group(0)}")
    if p.suffix == ".html":
        if re.search(r"<script(?![^>]*\bsrc=)[^>]*>", text, re.I) or re.search(r"<style\b", text, re.I) or \
                re.search(r"\sstyle\s*=", text, re.I) or re.search(r"\son[a-z]+\s*=", text, re.I):
            bad.append(f"{p.name}: inline script, style or event handler")
    if p.suffix in (".html", ".css", ".js") and re.search(r"""(?:src|href|url\(|@import|fetch\()\s*['"]?\s*(?:https?:)?//""", text):
        bad.append(f"{p.name}: loads from outside")
check("no inline code or styles, no HTML-string sinks, nothing loaded from outside", not bad, "; ".join(bad))
named = set()
for p in files:
    if p.suffix == ".html":
        named |= set(re.findall(r"""(?:src|href)=["']/ui/static/([^"'#?]+)""", p.read_text(encoding="utf-8")))
check("every file the pages name exists", all((UI / n).is_file() for n in named), str(sorted(n for n in named if not (UI / n).is_file())))

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
