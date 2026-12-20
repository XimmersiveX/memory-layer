"""Sessions test (docs/service.md; docs/stretches.md): one id per session, stretches, the end mark.

  1. A moment written again with keep_old (a wrap-up) keeps the earlier one, superseded and linked, with
     its strength; without it (ingest) the moment is updated in place.
  2. Stretches: where they start (after a long gap, measured from a turn's last record; after a wrap-up),
     bookmarks, the parts read.
  3. by_stretch: one moment per stretch; a wrap-up again in the same stretch replaces the first one's; a
     wrap-up covers everything since the last one and takes over those stretches' ingest moments.
  4. Ingest's loop: after a wrap-up, each closed stretch gets its own moment (NEXT) with the one before as
     context, a small tail too (rule 4); a session still going has its closed stretches done, the last later.
  5. The SessionEnd mark ends the wait; a transcript that grew after it is open again.
  6. One ingest at a time: a second one is skipped (the worker) or waits (the night).
Uses a throwaway data folder (data/session-test). Needs Ollama (embeddings); no Claude calls.
Run: ~/.local/share/memory-layer/venv/bin/python scripts/session_test.py
"""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "session-test"
shutil.rmtree(TEST_DATA, ignore_errors=True)
TEST_DATA.mkdir(parents=True)
os.environ["MEMORY_LAYER_DATA"] = str(TEST_DATA)  # before importing memory_layer
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from memory_layer import data_root  # noqa: E402
from memory_layer import ingest, memory, night  # noqa: E402
from memory_layer.transcript import Session, Turn, stretch_starts  # noqa: E402

results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))
    results.append(ok)


con = memory.connect()
NOW = memory.now()

# 1. keep_old.
m1 = memory.upsert_moment(con, "s-a", title="Porch", summary="Jack dimmed the porch light.", origin="wrap_up",
                          started=NOW, ended=NOW)
m2 = memory.upsert_moment(con, "s-a", title="Porch, more", summary="Then the timer.", origin="wrap_up",
                          started=NOW, ended=NOW, keep_old=True, reason="wrapped up again")
old, new = memory.get(con, m1), memory.get(con, m2)
check("keep_old: a new moment, the old one superseded by it", m2 != m1 and old["superseded_by"] == m2
      and memory.get_moment(con, "s-a")["id"] == m2)
check("...linked as a rewrite, strength carried over", con.execute(
    "SELECT 1 FROM links WHERE a=? AND b=? AND kind='rewrites'", (m2, m1)).fetchone() is not None
      and new["strength"] == old["strength"] and new["created"] == old["created"])
m3 = memory.upsert_moment(con, "s-a", title="Porch, again", summary="Updated.", origin="ingest", started=NOW, ended=NOW)
check("a wrap-up's moment is kept by default, whoever writes next", m3 != m2 and memory.get(con, m2)["superseded_by"] == m3)
m4 = memory.upsert_moment(con, "s-a", title="Porch, once more", summary="Again.", origin="ingest", started=NOW, ended=NOW)
check("an ingest moment is updated in place", m4 == m3 and memory.get(con, m3)["title"] == "Porch, once more")

# 2. Stretches (docs/stretches.md): where they start, and bookmarks.
def T(role, text, at, last=None, **kw):
    return Turn(role, text, f"2026-12-01T{at}:00-05:00", last=f"2026-12-01T{last or at}:00-05:00", **kw)


LONG = " The porch needs a full plan: posts, rails, stain, the light, the timer and the steps." * 3
turns = [T("user", "Dim the porch light to 40%." + LONG, "08:00"), T("assistant", "Done, 40%.", "08:01", wrapped_up=True),
         T("user", "Now add a timer for midnight." + LONG, "08:05"),
         T("assistant", "Timer set for 00:00.", "08:06", last="08:20"),  # a 14-minute tool run
         T("user", "And turn it off at sunrise." + LONG, "08:30"), T("assistant", "Off at sunrise.", "08:31"),
         T("user", "Back again: paint the porch blue." + LONG, "10:40"), T("assistant", "Blue it is.", "10:45"),
         T("user", "thanks", "11:50"), T("assistant", "Any time.", "11:50")]
sess = Session("s-b", "porch", title="Porch", started=turns[0].timestamp, ended=turns[-1].timestamp, turns=turns,
               models={"claude-opus-5-5": 5})
check("stretch_starts: the first, after each long gap (a wrap-up is no break)", stretch_starts(sess, 30) == [0, 6, 8],
      str(stretch_starts(sess, 30)))
check("...a gap is measured from the turn's last record (a long tool run is no break)",
      stretch_starts(sess, 20) == [0, 6, 8] and 4 in stretch_starts(sess, 10), str(stretch_starts(sess, 10)))
first_two = len(ingest.to_text(Session("s-b", "porch", turns=turns[:2])))
check("turn_at: after the first two turns' text", ingest.turn_at(sess, first_two) == 2,
      str(ingest.turn_at(sess, first_two)))
check("turn_at: all read", ingest.turn_at(sess, 10**6) == len(turns))
check("read_through and turn_at agree", all(ingest.turn_at(sess, ingest.read_through(sess, k)) == k
                                            for k in range(1, len(turns) + 1)))
check("stretches_from: from where reading starts", ingest.stretches_from(sess, 2) == [(2, 6), (6, 8), (8, 10)]
      and ingest.stretches_from(sess, 3) == [(3, 6), (6, 8), (8, 10)])
part = ingest.stretch_part(sess, 2, 6)
check("stretch_part: dated by its first turn and its last record", part.started == turns[2].timestamp
      and part.ended == turns[5].last and len(part.turns) == 4)

# 3. by_stretch: a moment per stretch; a wrap-up again in the same stretch replaces the first one's.
s1 = memory.upsert_moment(con, "s-st", title="Stretch one", summary="One.", origin="ingest", started="2026-12-01T08:00",
                          by_stretch=True)
s2 = memory.upsert_moment(con, "s-st", title="Stretch two", summary="Two.", origin="wrap_up", started="2026-12-01T10:00",
                          by_stretch=True)
check("by_stretch: a later stretch gets its own moment, the earlier one stays",
      s1 != s2 and not memory.get(con, s1)["superseded_by"] and memory.get_moment(con, "s-st")["id"] == s2)
s3 = memory.upsert_moment(con, "s-st", title="Stretch two, again", summary="Two, again.", origin="wrap_up",
                          started="2026-12-01T10:00", by_stretch=True)
check("...a wrap-up again in that stretch: the first kept, superseded and linked",
      memory.get(con, s2)["superseded_by"] == s3 and not memory.get(con, s1)["superseded_by"])
check("get_moment at / before: that stretch's, the latest earlier one",
      memory.get_moment(con, "s-st", at="2026-12-01T10:00")["id"] == s3
      and memory.get_moment(con, "s-st", at="2026-12-01T09:00") is None
      and memory.get_moment(con, "s-st", before="2026-12-01T10:00")["id"] == s1)

# 4. Ingest's loop, with a stand-in for Claude: after a wrap-up, each closed stretch gets its own moment (NEXT,
#    with the moment before it as context), a small tail too; nothing is read twice.
arch = data_root.transcripts(TEST_DATA)  # the service's copies, one file per session id
arch.mkdir(parents=True)
(arch / "s-b.jsonl").write_text("{}\n", encoding="utf-8")
ingest.load = lambda path: sess
ingest.still_open = lambda path: False
asked = []


def fake_summarize(s, backend=None, *, model=None, style=None, facts=False, earlier="", **_):
    asked.append((s.turns[0].text[:12], earlier, facts))
    return {"title": f"Porch from {s.started[11:16]}", "summary": "A stretch.", "decisions": [], "open_items": [],
            "keep": "", "facts": [{"text": "Jack set the porch light to go off at sunrise.", "who": "user",
                                   "status": "decided", "quote": "turn it off at sunrise"}] if any("sunrise" in t.text for t in s.turns)
            else []}


ingest.summarize = fake_summarize
wrap = memory.upsert_moment(con, "s-b", title="Porch", summary="Jack dimmed the porch light.", origin="wrap_up",
                            started=turns[0].timestamp, ended=turns[1].timestamp, by_stretch=True)
out = io.StringIO()
with contextlib.redirect_stdout(out):
    ingest.main(["--thinker", "claude"])
text = out.getvalue()
live = con.execute("SELECT id, title FROM memories WHERE kind='moment' AND session_id='s-b' AND superseded_by IS NULL "
                   "ORDER BY json_extract(details, '$.started')").fetchall()
check("NEXT: each stretch after the wrap-up read on its own, with the moment before it",
      asked == [("Now add a ti", "Porch", True), ("Back again: ", "Porch from 08:05", True),
                ("thanks", "Porch from 10:40", True)], str(asked))
check("...the wrap-up's moment kept as it was, one moment per stretch",
      [r["title"] for r in live] == ["Porch", "Porch from 08:05", "Porch from 10:40", "Porch from 11:50"]
      and live[0]["id"] == wrap
      and "NEXT s-b" in text, text)
check("...the small tail gets its own moment too (\"push it\" is often where work was finished)",
      "NEXT s-b porch (turns 9-10" in text and len(asked) == 3, text)
check("...starting weakest, as a one- or two-turn stretch does",
      memory.get(con, live[-1]["id"])["tier"] == "detail", memory.get(con, live[-1]["id"])["tier"])
check("...each stretch's facts saved", "facts: 1 saved" in text, text)
from memory_layer import worker  # noqa: E402
kept = "\n".join(worker.shown(text))
check("the day worker keeps NEXT for the journal (dropped until 2026-12-06)",
      "NEXT s-b" in kept and "saved (undoable" in kept, kept)
ingest.main(["--thinker", "claude"])
check("nothing new: not read again", len(asked) == 3)

# A session still going: its closed stretches are done now, the last waits, and is done once it closes (the
# bookmark leaves the file to be read again even if it doesn't change).
going = Session("s-e", "porch", title="Going", started=turns[2].timestamp, ended=turns[7].timestamp,
                turns=turns[2:8], models={"claude-opus-5-5": 3})
(arch / "s-e.jsonl").write_text("{}\n", encoding="utf-8")
ingest.load = lambda path: going if path.stem == "s-e" else sess
ingest.still_open = lambda path: path.stem == "s-e"
asked.clear()
out = io.StringIO()
with contextlib.redirect_stdout(out):
    ingest.main(["--thinker", "claude", "--only", "s-e"])
check("still going: the closed stretch done, the last waits", [a[0] for a in asked] == ["Now add a ti"], out.getvalue())
ingest.still_open = lambda path: False
ingest.main(["--thinker", "claude", "--only", "s-e"])
check("...and is done once it has closed, the file unchanged", [a[0] for a in asked] == ["Now add a ti", "Back again: "],
      str(asked))

# A wrap-up's moment, but the transcript shows no wrap-up and there's no bookmark (a resumed file, an
# unrecognised reply): read from the start, and the wrap-up's moment is kept, not overwritten.
plain = Session("s-d", "porch", title="Porch", started=NOW, ended=NOW, turns=[Turn("user", "Hello there, porch." + LONG),
                                                                            Turn("assistant", "Hello.")])
(arch / "s-d.jsonl").write_text("{}\n", encoding="utf-8")
ingest.load = lambda path: plain if path.stem == "s-d" else sess
ingest.summarize = lambda s, backend=None, *, model=None, style=None, facts=False, earlier="", **_: {
    "title": "Look back", "summary": "A look back.", "decisions": [], "open_items": [], "keep": "", "facts": []}
wd = memory.upsert_moment(con, "s-d", title="Wrapped", summary="The wrap-up's own words.", origin="wrap_up",
                          started=NOW, ended=NOW)
ingest.main(["--thinker", "claude"])
check("a wrap-up's moment is never overwritten in place", memory.get(con, wd)["text"] == "The wrap-up's own words."
      and memory.get(con, wd)["superseded_by"] == memory.get_moment(con, "s-d")["id"])

# What a wrap-up covers (docs/stretches.md, "A wrap-up covers"): from the service's copy, everything since the
# session's last successful wrap-up, gaps or not; it takes over the ingest moments of those stretches.
from memory_layer import server  # noqa: E402
from memory_layer.transcript import _local  # noqa: E402
recs = [{"type": "session", "id": "s-cur", "client": "claude-code", "project": "porch"},
        {"type": "user", "n": 1, "time": "2026-12-01T13:00:00Z", "text": "Plan the porch."},
        {"type": "assistant", "n": 2, "time": "2026-12-01T13:01:00Z", "text": ["A plan."]},
        {"type": "user", "n": 3, "time": "2026-12-01T15:00:00Z", "text": "Back: the steps."},
        {"type": "assistant", "n": 4, "time": "2026-12-01T15:01:00Z", "text": ["Steps."]}]
(arch / "s-cur.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs), encoding="utf-8")
check("wrap_up's span: from the session's first turn, across the two-hour gap",
      server._wrap_span("s-cur") == _local("2026-12-01T13:00:00Z"), str(server._wrap_span("s-cur")))
wrapped = recs[:3] + [
    {"type": "assistant", "n": 3, "time": "2026-12-01T13:02:00Z", "text": ["Saving."],
     "calls": [{"id": "w1", "name": "mcp__memory-layer__wrap_up"}]},
    {"type": "user", "n": 4, "time": "2026-12-01T13:02:30Z", "results": [{"id": "w1", "memory": "wrap_up", "ok": True}]},
    {"type": "user", "n": 5, "time": "2026-12-01T15:00:00Z", "text": "Back: the steps."},
    {"type": "assistant", "n": 6, "time": "2026-12-01T15:01:00Z", "text": ["Steps."]}]
(arch / "s-wr.jsonl").write_text("".join(json.dumps(r) + "\n" for r in wrapped), encoding="utf-8")
check("...after an earlier wrap-up: from the first turn after it",
      server._wrap_span("s-wr") == _local("2026-12-01T15:00:00Z"), str(server._wrap_span("s-wr")))
same_run = wrapped[:5] + [{"type": "user", "n": 5, "time": "2026-12-01T13:05:00Z", "text": "One more: the rail."},
                          {"type": "assistant", "n": 6, "time": "2026-12-01T13:06:00Z", "text": ["Rail added."]}]
(arch / "s-sr.jsonl").write_text("".join(json.dumps(r) + "\n" for r in same_run), encoding="utf-8")
check("...a wrap-up with no break after it starts no span (a wrap-up again replaces it, as before)",
      server._wrap_span("s-sr") == _local("2026-12-01T13:00:00Z")
      and server._wrap_span("s-wr") == _local("2026-12-01T15:00:00Z"), str(server._wrap_span("s-sr")))
(arch / "s-w0.jsonl").write_text("".join(json.dumps(r) + "\n" for r in wrapped[:5]), encoding="utf-8")
check("...nothing after the last wrap-up yet: its span, so the new one replaces it",
      server._wrap_span("s-w0") == _local("2026-12-01T13:00:00Z"), str(server._wrap_span("s-w0")))
check("...None without a copy", server._wrap_span("s-none") is None)

# A real case: ingest wrote the morning's moment and a later stretch's; a wrap-up in the
# evening covers the whole session, so it takes both over (kept, linked) and is dated from the morning.
A, B, C = "2026-12-05T09:44", "2026-12-05T12:30", "2026-12-05T15:58"
i1 = memory.upsert_moment(con, "s-pr", title="Morning", summary="The console.", origin="ingest", started=A, by_stretch=True)
i2 = memory.upsert_moment(con, "s-pr", title="Noon", summary="Drives.", origin="ingest", started=B, by_stretch=True)
i3 = memory.upsert_moment(con, "s-pr", title="Edited", summary="Jack's words.", origin="edited", started=C, by_stretch=True)
w = memory.upsert_moment(con, "s-pr", title="Admin console shipped", summary="The whole day.", origin="wrap_up",
                         started=A, by_stretch=True, keep_old=True)
n = memory.cover_stretches(con, "s-pr", w, A)
live = [r["id"] for r in con.execute("SELECT id FROM memories WHERE kind='moment' AND session_id='s-pr' "
                                     "AND superseded_by IS NULL").fetchall()]
check("a wrap-up takes over its span's ingest moments: the first by upsert, later ones by cover_stretches",
      memory.get(con, i1)["superseded_by"] == w and memory.get(con, i2)["superseded_by"] == w and n == 1, f"n={n}")
check("...each linked as a rewrite, the wrap-up dated from the first", con.execute(
    "SELECT COUNT(*) FROM links WHERE a=? AND kind='rewrites' AND b IN (?,?)", (w, i1, i2)).fetchone()[0] == 2
      and memory.get(con, w)["created"] == memory.get(con, i1)["created"])
check("...an edited moment is never taken over", sorted(live) == sorted([w, i3]), str(live))

# Strength from use (docs/design.md, "What counts as a use"): a wrap-up's `used` counts only what a search or a
# push showed that session, once per session; a push label counts nothing `used` already counted.
f_found = memory.add_fact(con, "Jack's porch steps are cedar.", who="user", status="stated")
f_push = memory.add_fact(con, "Jack wants a handrail on the porch.", who="user", status="planned")
f_other = memory.add_fact(con, "Jack's shed is green.", who="user", status="stated")
memory.SEARCH_LOG.write_text(json.dumps({"query": "porch", "session": "s-u", "shown": [f_found]}) + "\n"
                             + json.dumps({"query": "shed", "session": "s-x", "shown": [f_other]}) + "\n", encoding="utf-8")
server.PUSH_LOG.write_text(json.dumps({"session_id": "s-u", "mode": "on", "would_push": [f_push]}) + "\n", encoding="utf-8")


def uses_of(mid):
    return [r[0] for r in con.execute("SELECT how FROM uses WHERE memory_id=?", (mid,))]


out = server._count_used(con, [f_found[:8], f_push[:8], f_other[:8], "zzzzzzzz", f_found[:8]], {"session_id": "s-u"}, server._session_pushes("s-u"))
check("used: a found memory counts as recall_used, a pushed one as push_used",
      uses_of(f_found) == ["recall_used"] and uses_of(f_push) == ["push_used"], out)
check("...one shown only to another session, or no memory, is named and not counted",
      uses_of(f_other) == [] and f"{f_other[:8]}: not shown in this session" in out and "No memory has id zzzzzzzz" in out, out)
out2 = server._count_used(con, [f_found[:8], f_push[:8]], {"session_id": "s-u"}, server._session_pushes("s-u"))
check("...a second wrap-up of the session counts them no more",
      uses_of(f_found) == ["recall_used"] and uses_of(f_push) == ["push_used"] and "0 found and 0 pushed" in out2, out2)
server._save_push_labels(con, [server.PushLabel(id=f_push[:8], used=True)], {"session_id": "s-u"}, "s-u", "",
                        server._session_pushes("s-u"))
check("...nor does a push label after it", uses_of(f_push) == ["push_used"], str(uses_of(f_push)))
f_jog = memory.add_fact(con, "Jack's porch light is on a timer.", who="user", status="stated")
with memory.SEARCH_LOG.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps({"query": "light", "session": "s-u", "jog": True, "shown": [f_jog]}) + "\n")
out3 = server._count_used(con, [f_jog[:8]], {"session_id": "s-u"}, server._session_pushes("s-u"))
check("...a jog's hits are not counted again (the jog counted them)", uses_of(f_jog) == [] and "not shown" in out3, out3)
out4 = server._count_used(con, [f_found[:8]], {"session_id": "s-none"}, [])
check("...a session with nothing logged says its hook notes may be missing", "hook notes may be missing" in out4, out4)
check("...without the session's id nothing is counted",
      "not counted" in server._count_used(con, [f_found[:8]], None, []) and uses_of(f_found) == ["recall_used"])

# 5. The SessionEnd record (the copy's last record is `ended`).
from memory_layer import ingest as ing  # noqa: E402
import importlib  # noqa: E402
fresh = importlib.reload(ing)  # the real still_open (the loop's stand-in replaced it above)
t = arch / "s-c.jsonl"
t.write_text("{}\n", encoding="utf-8")
check("a transcript just written is open", fresh.still_open(t))
time.sleep(0.05)
with open(t, "a", encoding="utf-8") as f:
    f.write(json.dumps({"type": "ended", "reason": "prompt_input_exit"}) + "\n")
check("the end record ends the wait", not fresh.still_open(t))
with open(t, "a", encoding="utf-8") as f:
    f.write(json.dumps({"type": "user", "n": 1, "text": "back again"}) + "\n")
check("resumed after it: open again", fresh.still_open(t))

# 6. One ingest at a time.
with night.lock(night.INGEST_LOCK) as got:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = fresh.main([], wait_s=0)
    check("a second ingest is skipped while one runs", got and code == fresh.BUSY and "BUSY" in out.getvalue(),
          out.getvalue())
check("the lock is gone after", not night.INGEST_LOCK.exists())

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
