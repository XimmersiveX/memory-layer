"""Invariants the standing decisions promise (AGENTS.md, "Design rules the code depends on"), driven through the real code paths.

  1. Nothing deleted while it's built: remember (a repeat, `replaces`), fading, wrap-ups (again), thread
     closure, approved merges, contradictions and stretch facts, a rewrite, ingest again, changes applied
     at once: no fact, moment, thread, proposal, change or use row ever goes. Undoing those
     changes puts the pointers back exactly (supersedes, links, thread statuses). No DELETE or REPLACE INTO on
     memories or threads anywhere in memory_layer/.
  2. Every memory records its writer: remember and wrap_up (the PreToolUse hook's note from a real hook run:
     model from the transcript; or the model stated), ingest's moment (the session's model, 'thinker'), an
     approved proposal's facts ('stated'), changes applied at once. Model and model_from are both set or both empty.
  3. One converted copy per session id (/turns): the archive hook's client sending the same session twice,
     with a lost cursor, from a second file, and turns.receive given the same body twice, leave one file with
     every line once. Side-chains never reach it, and a subagent's own file is never sent or copied.
  4. Hooks never break a session: each hook script, run as Claude Code runs it (python -I), with empty,
     garbage, non-UTF-8, wrong-shaped and plausible stdin, against no token, a closed port and a stand-in
     service that answers 503: exit 0, quick, stdout empty or one hook JSON object, no traceback. The stand-in
     sees the requests, so the hooks went where MEMORY_LAYER_URL said and nowhere else.
  5. Regressions from fixed bugs (git log): stale hook notes are swept (dcd13ed); the archive hook's cursor
     and the wake note leave no temp files (dcd13ed, d3048bc).

Embeddings are faked in this process and Ollama's URL points at a closed port everywhere, so this needs no
Ollama and no Claude calls. Everything lives in one throwaway folder (memory-layer-tests-*); real memory,
real sessions and the running service are never touched.
Run: ~/.local/share/memory-layer/venv/bin/python scripts/invariants_test.py
"""

import asyncio
import hashlib
import http.server
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="memory-layer-tests-"))
DATA = TMP / "data"
PROJECTS = TMP / "claude-projects"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


CLOSED = free_port()  # bound, then closed: nothing listens there
ENV = {**{k: v for k, v in os.environ.items() if not k.startswith(("MEMORY_LAYER_", "OLLAMA_"))},
       "MEMORY_LAYER_DATA": str(DATA), "MEMORY_LAYER_URL": f"http://127.0.0.1:{CLOSED}",
       "MEMORY_LAYER_PORT": str(CLOSED), "OLLAMA_HOST_URL": f"http://127.0.0.1:{CLOSED}",
       "MEMORY_LAYER_CLAUDE_PROJECTS": str(PROJECTS), "XDG_STATE_HOME": str(TMP / "state"),
       "MEMORY_LAYER_WRAP_UP_RETRY": "0", "MEMORY_LAYER_WRAP_UP_RECHECK": "0", "PYTHONWARNINGS": "ignore"}
for k in [k for k in os.environ if k.startswith(("MEMORY_LAYER_", "OLLAMA_"))]:
    del os.environ[k]
os.environ.update(ENV)  # before importing memory_layer
sys.path.insert(0, str(ROOT))

from memory_layer import archive_transcript, data_root, ingest, memory, server, thinker, turns  # noqa: E402
from memory_layer.config import HANDOFF_DIR, HANDOFF_STALE_HOURS  # noqa: E402
from memory_layer.transcript import Session, Turn, take_hook_note  # noqa: E402

PY = sys.executable
HOOKS = ROOT / "memory_layer"
passed = 0


def ok(cond: bool, what: str) -> None:
    global passed
    if not cond:
        print(f"FAIL: {what}")
        sys.exit(1)
    passed += 1


def vec(text: str) -> np.ndarray:
    v = np.frombuffer(hashlib.sha256(text.encode()).digest(), dtype=np.uint8).astype(np.float32) - 127.5
    return v / np.linalg.norm(v)


def no_ollama():
    raise ConnectionError("this test never calls Ollama")


memory.embed = lambda text, query=False: vec(text)
memory.embed_many = lambda texts: np.stack([vec(t) for t in texts]) if texts else np.zeros((0, 32), np.float32)
memory._ollama = no_ollama
thinker.ask = lambda *a, **k: (_ for _ in ()).throw(thinker.ThinkerError("this test never calls Claude"))

ok(data_root.root() == DATA and memory.DB_PATH.is_relative_to(TMP), "the store is in the throwaway folder")
con = memory.connect()


def run(coro):
    return asyncio.run(coro)


# ---------- helpers: the PreToolUse hook's note, as Claude Code makes it ----------

def transcript_with_model(sid: str, model: str) -> Path:
    tp = PROJECTS / "-tmp-inv-proj" / f"{sid}.jsonl"
    tp.parent.mkdir(parents=True, exist_ok=True)
    tp.write_text(json.dumps({"type": "assistant", "timestamp": "2026-12-07T10:00:00Z",
                              "message": {"model": model, "content": [{"type": "text", "text": "ok"}]}}) + "\n")
    return tp


def hook_note(tool: str, key: str, sid: str, model: str, tuid: str) -> None:
    """Runs the real tool_call_hook.py, which leaves the note remember / wrap_up take."""
    field = {"remember": "text", "wrap_up": "title"}[tool]
    payload = {"session_id": sid, "transcript_path": str(transcript_with_model(sid, model)), "cwd": "/tmp/inv-proj",
               "tool_name": f"mcp__memory-layer__{tool}", "tool_input": {field: key}, "tool_use_id": tuid,
               "hook_event_name": "PreToolUse"}
    r = subprocess.run([PY, "-I", str(HOOKS / "tool_call_hook.py")], env=ENV, input=json.dumps(payload).encode(),
                       capture_output=True, timeout=30)
    ok(r.returncode == 0 and not r.stdout and (HANDOFF_DIR / f"{tool}-{tuid}.json").exists(),
       f"tool_call_hook left a note for {tool} ({r.stderr.decode()[-200:]})")


# ---------- 1. nothing deleted while it's built ----------

def snap() -> dict:
    return {
        "memories": {r["id"]: r["superseded_by"] for r in con.execute("SELECT id, superseded_by FROM memories")},
        "threads": {r["id"]: (r["status"], r["closed"], r["closed_by"], r["note"])
                    for r in con.execute("SELECT * FROM threads")},
        "links": {(r["a"], r["b"], r["kind"]) for r in con.execute("SELECT a, b, kind FROM links")},
        "review": {r["id"] for r in con.execute("SELECT id FROM review")},
        "changes": {r["id"] for r in con.execute("SELECT id FROM changes")},
        "uses": con.execute("SELECT COUNT(*) FROM uses").fetchone()[0],
    }


last = snap()


def kept(step: str) -> dict:
    """No row of memories, threads, review or changes, and no use, is gone since the last step."""
    global last
    now = snap()
    for table in ("memories", "threads", "review", "changes"):
        gone = set(last[table]) - set(now[table])
        ok(not gone, f"{step}: {len(gone)} {table} row(s) deleted")
    ok(now["uses"] >= last["uses"], f"{step}: uses dropped")
    last = now
    return now


def ids_of(kind: str, where: str = "1", args=()) -> list[str]:
    return [r["id"] for r in con.execute(f"SELECT id FROM memories WHERE kind=? AND {where} ORDER BY created, id",
                                          (kind, *args))]


def fact_id(text: str) -> str:
    return con.execute("SELECT id FROM memories WHERE kind='fact' AND text=? ORDER BY created DESC", (text,)).fetchone()["id"]


# Static: no statement in the package can remove a memory or a thread.
src = "\n".join(p.read_text(encoding="utf-8") for p in sorted(HOOKS.glob("*.py")))
ok(not re.search(r"DELETE\s+FROM\s+(\w+\.)?(memories|threads|review|changes|uses)\b", src, re.I),
   "no DELETE on memories, threads, review, changes or uses in memory_layer/")
ok(not re.search(r"(OR\s+REPLACE|REPLACE\s+INTO)\s+(INTO\s+)?(\w+\.)?(memories|threads)\b", src, re.I),
   "no INSERT OR REPLACE (a delete) on memories or threads")
ok(not re.search(r"DROP\s+TABLE", src, re.I), "no DROP TABLE")

# remember: new, again (reinforced, no copy), and a correction with `replaces`.
A, B, C = ("Jack keeps the porch light on a timer.", "Jack prefers cedar for the fence.",
           "The shed roof leaks in the north corner.")
for t in (A, B, C):
    run(server.remember(t, who="user", status="stated", model="claude-inv-stated"))
before = len(ids_of("fact"))
reply = run(server.remember(A, who="user", status="stated"))
ok("Already known" in reply and len(ids_of("fact")) == before, "remember again: strengthened, no copy")
kept("remember again")
fa = fact_id(A)
reply = run(server.remember("Jack keeps the porch light on a sunrise timer.", who="user", status="stated",
                            replaces=fa[:8], model="claude-inv-stated"))
ok(reply.startswith("Replaced") and memory.get(con, fa)["superseded_by"], "replaces: the old fact is superseded")
kept("remember replaces")

# Fading: years later everything is cold, a jog search still finds it, nothing is gone.
far = "2031-01-01T00:00:00"
ok(all(memory.is_cold(r, far) for r in con.execute("SELECT * FROM memories")), "years later every memory is cold")
ok(memory.search(con, B, jog=True, at=far), "a jog search still finds a cold fact")
memory.expire_reviews(con, far)
kept("fading")

# wrap_up twice in one Code session (the hook's note gives its session): the first moment stays, superseded.
WRAP_SID = "wrapinv0-1111-2222-3333-444455556666"
for n, title in enumerate(("Porch lights wired", "Porch lights wired, again")):
    hook_note("wrap_up", title, WRAP_SID, "claude-inv-transcript", f"toolu_wrap{n}")
    out = run(server.wrap_up(title=title, summary=f"We wired the porch lights ({n}).", decisions=["Use a timer."],
                             open_items=[f"Buy a spare bulb {n}."], facts=[server.Fact(text=f"The porch has {n + 2} lights.")],
                             claude_keeps=[server.Fact(text=f"Wiring went smoothly {n}.")]))
    ok(server.WRAP_UP_REPLY in out and "Filed under -tmp-inv-proj" in out, f"wrap_up {n} saved ({out[:160]})")
wraps = ids_of("moment", "session_id=?", (WRAP_SID,))
ok(len(wraps) == 2 and len(ids_of("moment", "session_id=? AND superseded_by IS NULL", (WRAP_SID,))) == 1,
   "wrap_up again: two moments, the first superseded")
WRAP_LIVE = ids_of("moment", "session_id=? AND superseded_by IS NULL", (WRAP_SID,))[0]
# Twice with no stretch (the service had no copy) over an ingest moment: the first wrap-up writes over the
# ingest moment in place and becomes a wrap-up's moment, so the second keeps it (a bug, now fixed).
NS = "s-nostretch"
m0 = memory.upsert_moment(con, NS, title="Ingest look back", summary="ingest text", origin="ingest",
                          started="2026-12-07T09:00:00", model="claude-inv-thinker", model_from="thinker")
wrap_kw = dict(source="code", origin="wrap_up", by_stretch=False, keep_old=None, model_from="transcript")
m1 = memory.upsert_moment(con, NS, title="First wrap-up", summary="first", started=memory.now(), model="m1", **wrap_kw)
ok(m1 == m0 and memory.get(con, m1)["origin"] == "wrap_up", "a wrap-up over an ingest moment takes its origin")
m2 = memory.upsert_moment(con, NS, title="Second wrap-up", summary="second", started=memory.now(), model="m2",
                          **wrap_kw)
ok(m2 != m1 and memory.get(con, m1)["text"] == "first" and memory.get(con, m1)["superseded_by"] == m2,
   "a second wrap-up keeps the first wrap-up's moment, superseded")
# A store from before the fix: such a moment still says 'ingest'. The service's start-up relabel fixes it
# and nothing else (ingest's own moments, written by the thinker, stay 'ingest'); a second run finds none.
con.execute("UPDATE memories SET origin='ingest' WHERE id=?", (m2,))
memory.upsert_moment(con, "s-ingest-only", title="Unwrapped", summary="ingest only", origin="ingest",
                     started="2026-12-07T08:00:00", model="claude-inv-thinker", model_from="thinker")
thinker_ingest = {r[0] for r in con.execute("SELECT id FROM memories WHERE kind='moment' AND origin='ingest' "
                                            "AND model_from='thinker'")}
ok(memory.relabel_wrapped_moments(con) == 1 and memory.get(con, m2)["origin"] == "wrap_up",
   "the start-up relabel gives an old wrap-up's moment its origin")
ok(thinker_ingest and {r[0] for r in con.execute("SELECT id FROM memories WHERE kind='moment' AND origin='ingest' "
                                                 "AND model_from='thinker'")} == thinker_ingest,
   "the relabel leaves ingest's own moments alone")
ok(memory.relabel_wrapped_moments(con) == 0, "the relabel runs again harmlessly")
con.commit()
kept("wrap_up twice")

# Threads: closed done and dropped through the tool and a wrap-up's closes; the rows stay.
tids = [r["id"] for r in con.execute("SELECT id FROM threads WHERE status='open' ORDER BY opened, id")]
out = run(server.threads(done=[tids[0][:8]], dropped=[tids[1][:8]], note="test"))
ok("Closed (done)" in out and "Closed (dropped)" in out, "threads tool closes")
ok({memory.get_thread(con, t)["status"] for t in tids[:2]} == {"done", "dropped"}, "closed threads keep their rows")
kept("thread closure")

# Proposals approved through `review` (the user's yes): merge, contradiction (rewritten fact), contradiction
# (settled by another fact), thread closure, keep_pass, repeat.
D1 = memory.add_fact(con, "Jack likes oak shelves.", who="user", status="stated", model="m", model_from="stated")
D2 = memory.add_fact(con, "Jack likes oak for shelves.", who="user", status="stated", model="m", model_from="stated")
E1 = memory.add_fact(con, "The gate opens inward.", who="both", status="stated", model="m", model_from="stated")
E2 = memory.add_fact(con, "The gate swings outward now.", who="both", status="stated", model="m", model_from="stated")
F1 = memory.add_fact(con, "The shed is painted red.", who="claude", status="stated", model="m", model_from="stated")
L1 = memory.add_fact(con, "Lesson: read the test before editing it.", who="claude", status="lesson",
                     session_id="s-l1", model="m", model_from="stated")
L2 = memory.add_fact(con, "Lesson: read a test's file before changing it.", who="claude", status="lesson",
                     session_id="s-l2", model="m", model_from="stated")
T1, _, _ = memory.open_thread(con, "Order the shed paint.", project="inv")
props = [memory.propose(con, "merge", {"keep": D1, "drop": D2}, source="test")[0],
         memory.propose(con, "contradiction", {"old": F1, "text": "The shed is painted green.", "who": "claude",
                                               "status": "stated", "model": "claude-inv-judge"}, source="test")[0],
         memory.propose(con, "contradiction", {"old": E1, "new": E2}, source="test")[0],
         memory.propose(con, "thread_closure", {"thread": T1, "status": "done"}, source="test")[0],
         memory.propose(con, "keep_pass", {"facts": [{"text": "The fence posts are 2.4 m apart.", "who": "both",
                                                      "status": "stated"}], "moment": WRAP_LIVE,
                                           "model": "claude-inv-keep"}, source="test")[0],
         memory.propose(con, "repeat", {"lessons": [L1, L2], "mistake": "edited without reading"}, source="test")[0]]
kept("proposals")
out = run(server.review(approve=[p[:8] for p in props]))
ok("Not decided" not in out, f"every proposal approved ({out[:300]})")
ok(memory.get(con, D2)["superseded_by"] == D1 and memory.get(con, E1)["superseded_by"] == E2
   and memory.get(con, F1)["superseded_by"] and memory.get_thread(con, T1)["status"] == "done",
   "approvals supersede and close, pointers only")
kept("review approvals")

# A rewrite of a session's moments, and ingest reading a session again: the old rows stay.
m_old = memory.upsert_moment(con, "s-rewrite", title="Old take", summary="Old.", started="2026-12-01T10:00:00",
                             origin="ingest", model="m", model_from="thinker")
m_new = memory.rewrite_moment(con, [m_old], "s-rewrite", title="New take", summary="New.", model="m")
ok(memory.get(con, m_old)["superseded_by"] == m_new, "rewrite: the old moment is superseded")
kept("rewrite")

# Changes applied at once (apply_now): a merge, a settled contradiction, a thread closure and a repeat; one that
# no longer applies is refused before anything is recorded.
G1 = memory.add_fact(con, "Jack drinks tea at nine.", who="claude", status="stated", model="m", model_from="stated")
G2 = memory.add_fact(con, "Jack has tea at nine.", who="claude", status="stated", model="m", model_from="stated")
H1 = memory.add_fact(con, "The bench is pine.", who="claude", status="stated", model="m", model_from="stated")
H2 = memory.add_fact(con, "The bench is cedar now.", who="claude", status="stated", model="m", model_from="stated")
I1 = memory.add_fact(con, "Lesson: check the port first.", who="claude", status="lesson", session_id="s-i1",
                     model="m", model_from="stated")
I2 = memory.add_fact(con, "Lesson: check which port is used first.", who="claude", status="lesson",
                     session_id="s-i2", model="m", model_from="stated")
J1 = memory.add_fact(con, "The barn is blue.", who="claude", status="stated", model="m", model_from="stated")
J2 = memory.add_fact(con, "The barn is navy blue.", who="claude", status="stated", model="m", model_from="stated")
T2, _, _ = memory.open_thread(con, "Sand the bench.", project="inv")
memory.supersede(con, J2, J1, "test: retired before the late change is made")
before_night = kept("before the changes")
night = {"merge": ("merge", {"keep": G1, "drop": G2}),
         "contradiction": ("contradiction", {"old": H1, "new": H2}),
         "thread_closure": ("thread_closure", {"thread": T2, "status": "done"}),
         "repeat": ("repeat", {"lessons": [I1, I2], "mistake": "wrong port"})}
msgs = [memory.apply_now(con, k, a, why="test", source="test", model="claude-inv-night") for k, a in night.values()]
ok(all(m and "no longer applies" not in m for m in msgs), f"four changes applied at once ({msgs})")
try:
    memory.apply_now(con, "merge", {"keep": G1, "drop": J2}, why="test", source="test", model="claude-inv-night")
    refused = False
except ValueError:
    refused = True
ok(refused and not con.execute("SELECT 1 FROM review WHERE payload LIKE ?", (f"%{J2}%",)).fetchone(),
   "a change that no longer applies is refused, nothing recorded")
ok(memory.get(con, G2)["superseded_by"] == G1 and memory.get(con, H1)["superseded_by"] == H2
   and memory.get_thread(con, T2)["status"] == "done" and memory.linked_repeats(con, [I1, I2]),
   "the changes applied")
kept("the changes")
reviewed = {r["id"]: r for r in con.execute("SELECT * FROM review WHERE source='test' AND decided IS NOT NULL "
                                            "AND note LIKE 'applied at once%'")}
changes = [c for c in memory.recent_changes(con) if c["review_id"] in reviewed]
ok(len(changes) == 4 and all(c["model"] == "claude-inv-night" and c["action"] == "approved" for c in changes),
   "every change is logged with the model that wrote it")
ok(memory.apply_now(con, *night["repeat"], why="test", source="test") is None, "the same change isn't made twice")
out = run(server.review(undo=[c["id"][:8] for c in changes]))
ok(out.count("Undone:") == 4 and "Not undone" not in out, f"every change undone ({out[:300]})")
after = kept("undo")
ok(all(after["memories"][i] == s for i, s in before_night["memories"].items()), "undo: every supersede put back")
ok(after["links"] == before_night["links"], "undo: the links are as before the changes")
ok(all(after["threads"][t] == s for t, s in before_night["threads"].items()),
   "undo: every thread as before (status, closed, closed_by, note)")
fix = set(after["threads"]) - set(before_night["threads"])
ok(len(fix) == 1 and after["threads"][fix.pop()][0] == "dropped", "undo: the repeat's fix thread dropped, its row kept")
ok(all(memory.resolve_review(con, c["review_id"])["status"] == "rejected" for c in changes),
   "undo: an applied change's row is left rejected")
ok(memory.apply_now(con, *night["merge"], why="test", source="test") is None, "an undone change isn't made again")
ok("already undone" in run(server.review(undo=[changes[0]["id"][:8]])), "an undo is done once")
kept("undo again")

# ---------- 2. every memory records its writer ----------

REM_SID = "reminv00-1111-2222-3333-444455556666"
R_TEXT = "Jack's workshop faces east."
hook_note("remember", R_TEXT, REM_SID, "claude-inv-transcript", "toolu_rem1")
run(server.remember(R_TEXT, who="user", status="stated", model="claude-something-else"))
r = memory.get(con, fact_id(R_TEXT))
ok((r["model"], r["model_from"], r["session_id"]) == ("claude-inv-transcript", "transcript", REM_SID),
   "remember in Code: the model from the session's transcript, which wins over the stated one")
r = memory.get(con, fact_id(B))
ok((r["model"], r["model_from"]) == ("claude-inv-stated", "stated"), "remember with no transcript: the stated model")
w_new, w_old = (memory.get(con, i) for i in (wraps[-1], wraps[0]))
ok(all((m["model"], m["model_from"]) == ("claude-inv-transcript", "transcript") for m in (w_new, w_old)),
   "wrap_up: each moment carries the session's model")
wrap_facts = [memory.get(con, i) for i in ids_of("fact", "session_id=? AND origin='wrap_up'", (WRAP_SID,))]
ok(len(wrap_facts) == 4 and all((f["model"], f["model_from"]) == ("claude-inv-transcript", "transcript")
                                for f in wrap_facts), "wrap_up: its facts and Claude's keeps carry the model")
kp = memory.get(con, fact_id("The fence posts are 2.4 m apart."))
ok((kp["model"], kp["model_from"]) == ("claude-inv-keep", "stated"), "an approved keep_pass proposal: the model that read it")

# Ingest, with a stand-in summary call: the moment is written by the session's own model; its facts
# saves facts with that model at once.
ING_SID = "ingest00-1111-2222-3333-444455556666"
turns_in = [Turn("user", "Let's plan the garden beds. The beds should be 1.2 m wide.", "2026-12-01T09:00:00"),
            Turn("assistant", "Agreed: 1.2 m wide beds, so you can reach the middle.", "2026-12-01T09:01:00"),
            Turn("user", "And mulch them with straw.", "2026-12-01T09:02:00"),
            Turn("assistant", "Straw mulch it is.", "2026-12-01T09:03:00")]
sess = Session(ING_SID, "-home-x-garden", title="Garden beds", cwd="/home/x/garden", started="2026-12-01T09:00:00",
               ended="2026-12-01T09:03:00", turns=turns_in, models={"claude-inv-session": 2, "claude-other": 1})


def fake_summarize(session, backend=None, *, model=None, style=None, facts=False, earlier="", **_):
    out = {"title": "Garden beds", "summary": f"Planned the beds (written by {model}).", "decisions": [],
           "open_items": [], "keep": ""}
    return {**out, "facts": [{"text": "Jack's garden beds are 1.2 m wide.", "who": "user", "status": "decided",
                              "quote": "The beds should be 1.2 m wide"}]} if facts else out


ingest.archived_sessions = lambda: [PROJECTS / "-home-x-garden" / f"{ING_SID}.jsonl"]
ingest.load = lambda path: sess
ingest.still_open = lambda path: False
ingest.summarize = fake_summarize
import contextlib, io  # noqa: E401, E402
with contextlib.redirect_stdout(io.StringIO()) as printed:
    code = ingest.main(["--thinker", "claude"])
ok(code == 0, f"ingest ran ({printed.getvalue()[-300:]})")
m = memory.get(con, ids_of("moment", "session_id=?", (ING_SID,))[0])
ok((m["model"], m["model_from"]) == ("claude-inv-session", "thinker"), "ingest: the moment is the session's model's")
kp_row = con.execute("SELECT * FROM review WHERE kind='keep_pass' AND json_extract(payload, '$.moment')=?",
                     (m["id"],)).fetchone()
ok(kp_row is not None and json.loads(kp_row["payload"])["model"] == "claude-inv-session"
   and kp_row["status"] == "approved", "ingest's stretch facts: saved at once, naming the model")
g = memory.get(con, fact_id("Jack's garden beds are 1.2 m wide."))
ok((g["model"], g["model_from"], g["session_id"]) == ("claude-inv-session", "stated", ING_SID),
   "...and the saved fact stores it, with the session it was said in")
kept("ingest")
with contextlib.redirect_stdout(io.StringIO()):
    ingest.main(["--thinker", "claude", "--force"])  # read again: the moment is updated in place, not replaced
ok(len(ids_of("moment", "session_id=?", (ING_SID,))) == 1, "ingest again: still one moment for the stretch")
kept("ingest again")

# Over the whole store: a writer is both fields or neither, and model_from is one of the known ways.
bad = con.execute("SELECT id, model, model_from FROM memories WHERE (model IS NULL) != (model_from IS NULL) "
                  "OR (model_from IS NOT NULL AND model_from NOT IN ('transcript','thinker','stated','inferred'))"
                  ).fetchall()
ok(not bad, f"model and model_from together, from a known source ({[tuple(b) for b in bad][:3]})")
# Every memory written above through an entry point that knows its writer has one, the fact an approved
# contradiction writes included (it once passed no model).
unknown = [(r["origin"], r["text"][:40]) for r in con.execute("SELECT * FROM memories WHERE model IS NULL")]
ok(not unknown, f"no memory without a writer ({unknown[:3]})")
green = con.execute("SELECT model, model_from FROM memories WHERE text='The shed is painted green.'").fetchone()
ok(tuple(green) == ("claude-inv-judge", "stated"), f"the approved contradiction's fact has its writer ({tuple(green)})")

# ---------- 3. one converted copy per session id ----------

COPIES = data_root.transcripts()


def asks(text, **extra):
    return {"type": "user", "uuid": f"u{hashlib.md5(text.encode()).hexdigest()}", "timestamp": "2026-12-07T10:00:00Z",
            "cwd": "/home/x/porch", "message": {"content": text}, **extra}


def says(text, **extra):
    return {"type": "assistant", "uuid": f"a{hashlib.md5(text.encode()).hexdigest()}",
            "timestamp": "2026-12-07T10:00:05Z",
            "message": {"model": "claude-opus-5-5", "content": [{"type": "text", "text": text}]}, **extra}


def write_raw(path: Path, lines: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(d) + "\n" for d in lines), encoding="utf-8")


def via_service(route: str, body: dict, timeout: float):
    """The hook's call, answered by the service's own code in this process (turns.receive / turns.status)."""
    body = json.loads(json.dumps(body))
    if route == "/turns/status":
        return 200, turns.status(body)
    code, reply = turns.receive(body)
    if code not in (200, 409):
        raise RuntimeError(f"/turns answered {code}: {reply}")
    return code, reply


archive_transcript.call = via_service


def numbers(sid: str) -> list[int]:
    recs = [json.loads(x) for x in turns.path_for(sid).read_text().splitlines()]
    return [r["n"] for r in recs if r.get("type") in ("user", "assistant")]


TS = "turns000-1111-2222-3333-444455556666"
raw = PROJECTS / "-home-x-porch" / f"{TS}.jsonl"
talk = [asks("plan the porch"), says("Two lights."), says("side work, secret plan", isSidechain=True),
        asks("and a timer?"), says("A sunrise timer.")]
write_raw(raw, talk)
archive_transcript.hook({"hook_event_name": "Stop", "session_id": TS, "transcript_path": str(raw)})
first = turns.path_for(TS).read_bytes()
archive_transcript.hook({"hook_event_name": "Stop", "session_id": TS, "transcript_path": str(raw)})
ok(turns.path_for(TS).read_bytes() == first, "the same session sent twice: the copy is unchanged")
(archive_transcript.state() / f"{TS}.json").unlink()
archive_transcript.hook({"hook_event_name": "Stop", "session_id": TS, "transcript_path": str(raw)})
ok(turns.path_for(TS).read_bytes() == first, "...and again with the cursor lost: unchanged")
talk += [asks("thanks"), says("Welcome.")]
write_raw(raw, talk)
other = PROJECTS / "-home-x-elsewhere" / f"{TS}.jsonl"  # the same session id in a second file
write_raw(other, talk)
archive_transcript.hook({"hook_event_name": "Stop", "session_id": TS, "transcript_path": str(other)})
archive_transcript.hook({"hook_event_name": "SessionEnd", "session_id": TS, "transcript_path": str(raw),
                         "reason": "exit"})
ns = numbers(TS)
ok(ns == sorted(set(ns)) and len(ns) == 6, f"two files, one id: every line once ({ns})")
body = {"session": TS, "client": "claude-code", "project": "p", "from": 7, "prev": "x", "to": 9, "last": "y",
        "records": [{"type": "user", "n": 7, "text": "late"}]}
size = turns.path_for(TS).stat().st_size
turns.receive(body)
turns.receive(body)
ok(turns.path_for(TS).stat().st_size == size, "turns.receive: a body that doesn't line up changes nothing, twice")
flat = turns.path_for(TS).read_text()
ok("secret plan" not in flat, "a side-chain line never reaches the copy")

# A subagent's own transcript: its lines are side-chains, under the parent's id or as agent-<id>.jsonl.
agent_nested = PROJECTS / "-home-x-porch" / TS / "subagents" / "agent-a1b2c3d4.jsonl"
agent_top = PROJECTS / "-home-x-porch" / "agent-e5f6a7b8.jsonl"
side = [says("subagent digging", isSidechain=True, sessionId=TS, agentId="a1b2c3d4"),
        asks("subagent prompt", isSidechain=True, sessionId=TS)]
for p in (agent_nested, agent_top):
    write_raw(p, side)
before = turns.path_for(TS).read_bytes()


def stop_hook(payload: dict) -> None:
    """archive_transcript.main's handling around hook(): a session that can't be lined up is logged, not raised."""
    try:
        archive_transcript.hook(payload)
    except archive_transcript.ServiceDown:
        pass
    except Exception as e:  # noqa: BLE001
        archive_transcript.log_error(e)


for p in (agent_nested, agent_top):  # Claude Code sends the parent's session id with any transcript path
    stop_hook({"hook_event_name": "Stop", "session_id": TS, "transcript_path": str(p)})
res = archive_transcript.catch_up(PROJECTS)
ok(turns.path_for(TS).read_bytes() == before and "subagent" not in turns.path_for(TS).read_text(),
   f"a subagent's file adds nothing to the session's copy ({res})")
copies = sorted(p.name for p in COPIES.glob("*"))
ok(copies == [f"{TS}.jsonl"], f"one copy, no subagent file kept ({copies})")

# ---------- 4. hooks never break a session ----------

SCRIPTS = ["archive_transcript.py", "tool_call_hook.py", "push_client.py", "wake_client.py", "push_hook.py"]
GOOD_SID = "hooks000-1111-2222-3333-444455556666"
STDINS = {
    "empty": b"",
    "garbage": b"not json at all {",
    "binary": b"\xff\xfe\x00\x80garbage\xc3",
    "a list": b"[1, 2, 3]",
    "a string": b'"just a string"',
    "wrong types": b'{"session_id": 5, "transcript_path": 7, "tool_name": null, "tool_input": [], "cwd": [], "prompt": 3}',
}


class Stand(http.server.BaseHTTPRequestHandler):
    seen: list[str] = []

    def do_POST(self):  # noqa: N802
        Stand.seen.append(self.path)
        self.send_response(503)
        self.end_headers()

    do_GET = do_POST  # noqa: N815

    def log_message(self, *a):
        pass


stand = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stand)
threading.Thread(target=stand.serve_forever, daemon=True).start()
MODES = {"no token": None, "closed port": f"http://127.0.0.1:{CLOSED}",
         "503 service": f"http://127.0.0.1:{stand.server_address[1]}"}


def mode_env(mode: str) -> dict:
    root = TMP / "hooks" / mode.replace(" ", "-")
    (root / "data" / "system").mkdir(parents=True, exist_ok=True)
    if MODES[mode]:
        (root / "data" / "system" / "service.token").write_text("test-token")
    raw = root / "projects" / "-home-x-porch" / f"{GOOD_SID}.jsonl"
    if not raw.exists():
        write_raw(raw, [asks("hello"), says("Hi.")])
    return {**ENV, "MEMORY_LAYER_DATA": str(root / "data"), "MEMORY_LAYER_URL": MODES[mode] or ENV["MEMORY_LAYER_URL"],
            "MEMORY_LAYER_CLAUDE_PROJECTS": str(root / "projects"), "XDG_STATE_HOME": str(root / "state")}, raw


def plausible(raw: Path) -> bytes:
    return json.dumps({"hook_event_name": "Stop", "session_id": GOOD_SID, "transcript_path": str(raw),
                       "cwd": "/home/x/porch", "prompt": "what did we decide about the porch?", "source": "startup",
                       "tool_name": "mcp__memory-layer__remember", "tool_input": {"text": "x y"},
                       "tool_use_id": "toolu_h1"}).encode()


def run_hook(args):
    script, mode, name = args
    env, raw = mode_env(mode)
    stdin = plausible(raw) if name == "plausible" else STDINS[name]
    t = time.perf_counter()
    r = subprocess.run([PY, "-I", str(HOOKS / script)], env=env, input=stdin, capture_output=True, timeout=60)
    return script, mode, name, r, time.perf_counter() - t


for mode in MODES:
    mode_env(mode)  # folders made before the hooks run at once
jobs = [(s, m, n) for s in SCRIPTS for m in MODES for n in [*STDINS, "plausible"]]
with ThreadPoolExecutor(8) as pool:
    results = list(pool.map(run_hook, jobs))
slowest = 0.0
for script, mode, name, r, took in results:
    where = f"{script}, {mode}, {name} stdin"
    ok(r.returncode == 0, f"{where}: exit {r.returncode} ({r.stderr.decode()[-300:]})")
    ok(b"Traceback" not in r.stderr, f"{where}: a traceback ({r.stderr.decode()[-300:]})")
    if r.stdout:
        try:
            out = json.loads(r.stdout)
        except ValueError:
            out = None
        ok(isinstance(out, dict) and isinstance(out.get("hookSpecificOutput"), dict),
           f"{where}: stdout isn't one hook JSON object ({r.stdout[:200]!r})")
    ok(took < 15, f"{where}: took {took:.1f} s")
    slowest = max(slowest, took)
ok(Stand.seen and set(Stand.seen) <= {"/push", "/wake", "/turns", "/turns/status", "/note"},
   f"the hooks called the stand-in service at MEMORY_LAYER_URL ({sorted(set(Stand.seen))})")
ok(all((TMP / "hooks" / m.replace(" ", "-") / "data" / "system" / "hook_calls.jsonl").exists() for m in MODES),
   "the hooks wrote only under MEMORY_LAYER_DATA")
stand.shutdown()

# ---------- 5. regressions from fixed bugs ----------

# dcd13ed: hook notes older than HANDOFF_STALE_HOURS (calls that never reached the server) are removed.
HANDOFF_DIR.mkdir(parents=True, exist_ok=True)
old_note = HANDOFF_DIR / "remember-toolu_stale.json"
old_note.write_text(json.dumps({"key": "never taken", "at": "2026-01-01T00:00:00"}))
old = time.time() - (HANDOFF_STALE_HOURS + 1) * 3600
os.utime(old_note, (old, old))
take_hook_note("remember", "something else", HANDOFF_DIR)
ok(not old_note.exists(), "dcd13ed: a stale hook note is swept")
# dcd13ed: the archive hook's cursor file is written through a per-process temp file that never stays behind.
ok(not list(archive_transcript.state().glob("*.tmp")), "dcd13ed: no cursor temp files left")
# d3048bc: the wake note's temp file is per process and never stays behind.
memory.write_wake(con)
ok(memory.WAKE_PATH.exists() and not list(memory.WAKE_PATH.parent.glob("*.tmp")), "d3048bc: no wake temp files left")

con.close()
for _ in range(50):  # wake_client's detached catch-ups: let them finish before the folder goes
    if not list((TMP / "hooks").glob("*/state/memory-layer/turns/catch-up.lock")):
        break
    time.sleep(0.2)
shutil.rmtree(TMP, ignore_errors=True)
print(f"slowest hook run {slowest:.1f} s")
print(f"{passed} passed")
sys.exit(0)
