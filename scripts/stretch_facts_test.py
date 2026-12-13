"""Stretch facts test: the checks on facts the stretch call wrote, saving them at once as one
change, and ingest saving once per stretch. No Claude calls: the facts are given.
Uses a throwaway data folder (data/stretch-facts-test), so real memory is untouched.
Needs Ollama (embedding model only). Run: ~/.local/share/memory-layer/venv/bin/python scripts/stretch_facts_test.py
"""

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "stretch-facts-test"
shutil.rmtree(TEST_DATA, ignore_errors=True)
TEST_DATA.mkdir(parents=True)
os.environ["MEMORY_LAYER_DATA"] = str(TEST_DATA)  # before importing memory_layer
sys.path.insert(0, str(ROOT))

from memory_layer import ingest, stretch_facts, memory  # noqa: E402
from memory_layer.transcript import Session, Turn  # noqa: E402

results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))
    results.append(ok)


sess = Session("s-keep-1", "porch", title="Porch light", started="2026-11-26T20:00:00", ended="2026-11-26T21:00:00",
               turns=[Turn("user", "Let's hold the porch light at 40%   brightness after midnight."),
                      Turn("assistant", "Done. I also learned the dimmer’s API wants percent, not 0-255."),
                      Turn("user", "Yes, 75–80% for the battery.")])
norm = stretch_facts._norm(" ".join(t.text for t in sess.turns))

# 1. Quotes: found despite spacing, case and curly quotes; two words is enough; one isn't; made-up isn't.
check("quote with odd spacing and case", stretch_facts.quote_found("hold the porch light at 40% BRIGHTNESS", norm))
check("curly apostrophe matches straight", stretch_facts.quote_found("the dimmer's API wants percent", norm))
check("short quote (2 words)", stretch_facts.quote_found("Yes, 75–80%", norm))
check("one word is not enough", not stretch_facts.quote_found("Done.", norm))
check("invented quote not found", not stretch_facts.quote_found("hold the porch light at 60%", norm))

# 2. The checks: quote not found, already known, at most REVIEW_MAX_FACTS; known_before ignores later facts.
con = memory.connect()
memory.add_fact(con, "Jack keeps the server laptop's battery between 75% and 80%.", who="user", status="decided",
                created="2026-11-20T10:00:00")
good = {"who": "user", "status": "decided", "quote": "hold the porch light at 40% brightness"}
facts = ([{**good, "text": "Jack decided to dim the porch light to 40% after midnight."},
          {**good, "text": "Jack decided to paint the porch red.", "quote": "paint the porch red"},
          {**good, "text": "Jack keeps the server laptop's battery between 75% and 80%.", "quote": "Yes, 75–80%"}]
         + [{**good, "text": f"Porch fact number {i} about lights and dimmers, entirely its own."} for i in range(6)])
kept, dropped = stretch_facts.check(con, sess, facts)
whys = [w for _, w in dropped]
check("invented quote dropped", any(w == "quote not found in the transcript" for w in whys), str(whys))
check("known fact dropped", any(w.startswith("already in memory") for w in whys), str(whys))
check("at most REVIEW_MAX_FACTS kept", len(kept) == memory.REVIEW_MAX_FACTS
      and any(w.startswith("over") for w in whys), f"{len(kept)} kept")
kept2, dropped2 = stretch_facts.check(con, sess, facts[2:3], known_before="2026-11-01T00:00:00")
check("known_before: a later fact doesn't count as known", len(kept2) == 1 and not dropped2)

# 2b. A fact the session saved itself is dropped even reworded (a real case: two rewordings of
#     facts saved with `remember` were proposed again, one hidden behind a fact the session had since replaced).
own = Session("s-keep-own", "porch", turns=sess.turns)
other = Session("s-keep-other", "porch", turns=sess.turns)
SAVED = "The porch light's schedule dims it to 40% after midnight, and Jack confirmed it looks right."
memory.add_fact(con, SAVED, who="both", status="done", session_id="s-keep-own", created="2026-11-26T20:30:00")
reworded = {**good, "text": "Jack decided to dim the porch light to 40% after midnight."}
sim = memory._rank([con.execute("SELECT * FROM memories WHERE text=?", (SAVED,)).fetchone()],
                   memory.embed(reworded["text"]), 1)[0][0]
check("the reworded fact sits between the two cutoffs",
      stretch_facts.SAME_SESSION_DUPLICATE_SIMILARITY <= sim < stretch_facts.DUPLICATE_SIMILARITY, f"{sim:.2f}")
kept_o, dropped_o = stretch_facts.check(con, own, [reworded])
check("reworded fact the session saved itself is dropped",
      not kept_o and dropped_o[0][1].startswith("already saved in this session"), str(dropped_o))
check("...not for another session", len(stretch_facts.check(con, other, [reworded])[0]) == 1)
cutoff, stretch_facts.SAME_SESSION_DUPLICATE_SIMILARITY = stretch_facts.SAME_SESSION_DUPLICATE_SIMILARITY, 2.0
try:
    check("(control) with the new check off it gets through", len(stretch_facts.check(con, own, [reworded])[0]) == 1)
finally:
    stretch_facts.SAME_SESSION_DUPLICATE_SIMILARITY = cutoff
check("known_before: the session's later saves don't count either",
      len(stretch_facts.check(con, own, [reworded], known_before="2026-11-26T20:00:00")[0]) == 1)
G_OLD = "I paired the garage door remote by pressing the opener's learn button, and the door now opens."
G_NEW = "Jack confirmed on 2026-11-28 that the garage door remote works after pairing."
g_old = memory.add_fact(con, G_OLD, who="claude", status="done", session_id="s-keep-own", created="2026-11-26T20:40:00")
g_new = memory.add_fact(con, G_NEW, who="user", status="done", session_id="s-keep-own", created="2026-11-26T20:40:17")
memory.supersede(con, g_old, g_new)
again = {**good, "text": "The garage door remote was paired by pressing the opener's learn button, and the door opens."}
kept_r, dropped_r = stretch_facts.check(con, own, [again])
check("a fact the session saved and then replaced still counts (the replaced one is what matches)",
      not kept_r and dropped_r[0][1].startswith("already saved in this session") and "learn button" in dropped_r[0][1],
      str(dropped_r))

# 3. Saved at once: one keep_pass change per stretch, tied to the moment, quotes in the reason, logged with its
#    undo; nothing waits in a queue.
mid = memory.upsert_moment(con, sess.session_id, title="Porch light", summary="Jack dimmed the porch light.",
                           source="code", started=sess.started, ended=sess.ended, origin="ingest")
before = con.execute("SELECT count(*) FROM memories WHERE kind='fact'").fetchone()[0]
r = stretch_facts.run_one(con, sess, facts[:1], mid, model="claude-opus-5-5")
after = con.execute("SELECT count(*) FROM memories WHERE kind='fact'").fetchone()[0]
row = con.execute("SELECT * FROM review WHERE kind='keep_pass'").fetchone()
payload = json.loads(row["payload"])
check("saved at once", after == before + 1 and r["saved"] and r["saved"].startswith("Saved: Jack decided to dim"),
      str(r["saved"]))
check("recorded as keep_pass, applied", row["kind"] == "keep_pass" and row["source"] == "keep_pass"
      and row["status"] == "approved" and payload["moment"] == mid, str(dict(row)))
check("reason carries the quote", "hold the porch light at 40% brightness" in row["reason"], row["reason"])
dimmed = con.execute("SELECT * FROM memories WHERE kind='fact' AND text LIKE 'Jack decided to dim%'").fetchone()
check("dated by the stretch, not by when it was read (recall shows the day it was said)",
      dimmed["as_of"] == "2026-11-26" and dimmed["created"][:10] != "2026-11-26"
      and "2026-11-26, id" in memory.format_line(dimmed), memory.format_line(dimmed))
check("a fact with no as_of keeps its written date", "2026-11-20, id" in memory.format_line(
    con.execute("SELECT * FROM memories WHERE text LIKE 'Jack keeps the server%'").fetchone()))
change = con.execute("SELECT * FROM changes WHERE review_id=?", (row["id"],)).fetchone()
check("logged with the writer and its undo", change["action"] == "approved" and change["model"] == "claude-opus-5-5"
      and bool(json.loads(change["undo"])))
check("nothing waits in a queue", memory.count_open_reviews(con) == 0)
saved_id = next(st["fade"] for st in json.loads(change["undo"]) if "fade" in st)
memory.undo_change(con, change["id"])
check("undo fades the saved fact, never deletes it", memory.get(con, saved_id)["strength"] == 0)
check("nothing kept, nothing saved", stretch_facts.run_one(con, sess, [], mid)["saved"] is None)

# 3b. The log: one line per stretch read, with what was kept, what was dropped and why; a dry run leaves none.
lines = [json.loads(x) for x in stretch_facts.LOG.read_text(encoding="utf-8").splitlines()]
check("one line per run", len(lines) == 2 and lines[0]["session"] == sess.session_id and lines[0]["moment"] == mid,
      str(len(lines)))
check("the kept fact with its quote, saved", lines[0]["saved"] and lines[0]["model"] == "claude-opus-5-5"
      and lines[0]["kept"][0]["text"].startswith("Jack decided to dim") and bool(lines[0]["kept"][0]["quote"]), str(lines[0]))
check("a stretch with no facts is a line too", lines[1]["kept"] == [] and lines[1]["dropped"] == [] and not lines[1]["saved"])
r_drop = stretch_facts.run_one(con, sess, [{"text": "Jack painted the porch red.", "who": "user", "status": "stated",
                                             "quote": "I painted the whole porch red"}], mid)
last = json.loads(stretch_facts.LOG.read_text(encoding="utf-8").splitlines()[-1])
check("a dropped fact is logged with why", not r_drop["kept"] and last["dropped"][0]["why"].startswith("quote not found")
      and last["dropped"][0]["quote"] == "I painted the whole porch red" and not last["saved"], str(last))
n_lines = len(stretch_facts.LOG.read_text(encoding="utf-8").splitlines())
stretch_facts.run_one(con, sess, facts[:1], mid, dry_run=True)
check("a dry run logs nothing", len(stretch_facts.LOG.read_text(encoding="utf-8").splitlines()) == n_lines)

# 4. Ingest saves once per stretch: again for the same moment gets none; a later stretch (its own moment)
#    gets its own.
ok, line = ingest.stretch_facts_line(con, sess, facts[:1], mid, "claude-opus-5-5")
check("ingest: once per stretch", ok and line == "facts: already done for this part", line)
newer = [{"text": "The porch dimmer's API takes a percent, not 0-255.", "who": "claude", "status": "lesson",
          "quote": "the dimmer's API wants percent, not 0-255"}]
later = memory.upsert_moment(con, sess.session_id, title="Porch, later", summary="Later.", source="code",
                             started="2999-01-01T00:00:00", origin="ingest", by_stretch=True)
ok, line = ingest.stretch_facts_line(con, sess, newer, later, "claude-opus-5-5")
check("ingest: a later stretch gets its own", later != mid and ok and "saved" in line
      and "already" not in line, line)
sess2 = Session("s-keep-2", "porch", turns=sess.turns)
mid2 = memory.upsert_moment(con, "s-keep-2", title="Porch again", summary="Again.", source="code", origin="ingest")
ok2, line2 = ingest.stretch_facts_line(con, sess2, [facts[3], facts[1]], mid2, "claude-opus-5-5")
check("ingest: line says what was saved and dropped", ok2 and line2.startswith("facts: 1 saved")
      and "1 dropped (quote not found" in line2, line2)
sess3 = Session("s-keep-3", "porch", turns=sess.turns)
mid3 = memory.upsert_moment(con, "s-keep-3", title="Porch thrice", summary="Again.", source="code", origin="ingest")
broken = [{"text": "Jack decided to dim the porch light at midnight, again.", "quote": "after midnight"}]  # no who
ok3, line3 = ingest.stretch_facts_line(con, sess3, broken, mid3, "claude-opus-5-5")
check("ingest: a failed save says so (the session is tried again)", not ok3 and "failed" in line3, line3)

# 5. Ingest's loop, with a stand-in summary call: a failed save leaves the session unmarked (tried again
#    next run), a good one marks it, and a wrapped-up session isn't asked for facts.
asked_facts = []
sess4 = Session("s-keep-4", "porch", title="Porch four", started=sess.started, ended=sess.ended, turns=sess.turns)
fake_facts = {"facts": broken}


def fake_summarize(session, backend=None, *, model=None, style=None, facts=False, earlier="", **_):
    asked_facts.append(facts)
    out = {"title": "Porch four", "summary": "Dimmed.", "decisions": [], "open_items": [], "keep": ""}
    return {**out, **fake_facts} if facts else out


ingest.archived_sessions = lambda: [Path("porch/s-keep-4.jsonl")]
ingest.load = lambda path: sess4
ingest.still_open = lambda path: False
ingest.summarize = fake_summarize
ingest.thinker_answers = lambda backend: True  # the thinker is up: without this, a failure asked the real one
marked = lambda: con.execute("SELECT 1 FROM sessions WHERE session_id='s-keep-4'").fetchone() is not None  # noqa: E731
ingest.main(["--thinker", "claude", "--model", "claude-opus-5-5"])
check("ingest: a failed save leaves the session unmarked", asked_facts == [True] and not marked())
fake_facts = {"facts": facts[:1]}
ingest.main(["--thinker", "claude", "--model", "claude-opus-5-5"])
check("ingest: the worker's next run leaves it waiting a day", asked_facts == [True] and not marked())
con.execute("UPDATE ingest_failures SET at='2000-01-01T00:00:00'")  # a day later
con.commit()
ingest.main(["--thinker", "claude", "--model", "claude-opus-5-5"])
check("ingest: a day later it is tried again and marked", asked_facts == [True, True] and marked())
import dataclasses  # noqa: E402
sess4.turns = [*sess4.turns[:-1], dataclasses.replace(sess4.turns[-1], wrapped_up=True)]  # its wrap-up saved them
ingest.main(["--thinker", "claude", "--model", "claude-opus-5-5", "--force"])
check("ingest: a wrapped-up part isn't read again, even with --force", len(asked_facts) == 2, str(asked_facts))

# 7. One session failing doesn't stop the night. On a failure one small call checks the
#    thinker: if it answers, the failure is the session's own (FAIL, counted, then a day's wait; GAVE UP after
#    INGEST_MAX_TRIES tries, then quiet until the file changes); if it doesn't, ingest stops and counts nothing.
import contextlib, io  # noqa: E401, E402
from memory_layer.config import INGEST_MAX_TRIES  # noqa: E402
from memory_layer.thinker import ThinkerError  # noqa: E402

sessions_now, bad, thinker_up, sizes = [], {"s-poison", "s-poison-2"}, [True], {}
def fake_summarize_poison(session, backend=None, *, model=None, style=None, facts=False, earlier="", **_):
    if session.session_id in bad:
        raise ThinkerError("claude -p failed: model not available")
    return {"title": "Fine", "summary": "Fine.", "decisions": [], "open_items": [], "keep": "", "facts": []}


def fake_load(path):
    if path.stem == "s-unreadable":
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
    return Session(path.stem, "porch", title=path.stem, started=sess.started, ended=sess.ended, turns=sess.turns)


def night(*sids, a_day_later=True):
    if a_day_later:  # each failure is a day old, so this run may try those sessions again
        con.execute("UPDATE ingest_failures SET at='2000-01-01T00:00:00'")
        con.commit()
    sessions_now[:] = [Path(f"porch/{x}.jsonl") for x in sids]
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = ingest.main(["--thinker", "claude", "--model", "claude-opus-5-5"])
    return code, out.getvalue()


ingest.archived_sessions = lambda: list(sessions_now)
ingest.load = fake_load
ingest.summarize = fake_summarize_poison
ingest.thinker_answers = lambda backend: thinker_up[0]
ingest.file_size = lambda path: sizes.get(path.stem, 100)
tries = lambda sid: ingest.tries(con, sid, sizes.get(sid, 100))  # noqa: E731
code, out = night("s-poison", "s-fine-1")
check("a failing session is skipped and counted, the next one still done", code == 0 and "FAIL s-poison" in out
      and "s-fine-1" in out and tries("s-poison") == 1, out)
code, out = night("s-poison", "s-fine-b", a_day_later=False)
check("the worker's next run, minutes later, leaves it waiting: not tried, not counted",
      "s-poison" not in out and "s-fine-b" in out and tries("s-poison") == 1, out)
code, out = night("s-poison", "s-poison-2", "s-fine-2")
check("two failing sessions side by side don't stop the night either", code == 0 and "s-fine-2" in out
      and tries("s-poison") == 2 and tries("s-poison-2") == 1, out)
thinker_up[0] = False
code, out = night("s-poison", "s-fine-3")
check("thinker down: ingest stops and counts nothing", code == 1 and "STOP" in out and tries("s-poison") == 2, out)
thinker_up[0] = True
code, out = night("s-poison", "s-fine-4")
check(f"night {INGEST_MAX_TRIES}: given up", "GAVE UP s-poison" in out and tries("s-poison") == INGEST_MAX_TRIES, out)
code, out = night("s-poison", "s-fine-5")
check("then quiet: not tried, nothing said", "s-poison" not in out and "s-fine-5" in out, out)
sizes["s-poison"] = 200
code, out = night("s-poison", "s-fine-6")
check("a file that changed is tried again from the start", "FAIL s-poison" in out and tries("s-poison") == 1, out)
code, out = night("s-unreadable", "s-fine-7")
check("an unreadable transcript is that session's failure, not the night's",
      code == 0 and "FAIL s-unread" in out and tries("s-unreadable") == 1 and "s-fine-7" in out, out)
line = memory.night_line({"finished": "2026-11-28T03:01", "ingest_failed": 1, "ingest_gave_up": 1})
check("the night note says what ingest skipped and gave up", "1 session(s) failed" in line and "gave up on 1" in line, line)
con.close()

shutil.rmtree(TEST_DATA, ignore_errors=True)
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
