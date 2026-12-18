"""Repeated lessons test: both layers.

  1. Saving a lesson (server._store, the path remember and wrap_up share): a lesson from another session
     at REPEAT_LESSON_SCORE or above shows as "learned before" with the escalation, and is linked as a
     repeat; one from the same session, or a fact that isn't a lesson, is not.
  2. The night's repeat step (memory_layer/repeats.py) with a stand-in for Claude: only groups with a new
     lesson, from two sessions, not yet linked, become `repeat` proposals; no call when nothing is new;
     approving links them; a rejected one isn't proposed again.
  3. The night run passes the last check's time and records the new one; a failed step keeps the old.
Uses a throwaway data folder (data/repeats-test), so real memory is untouched. Needs Ollama (embeddings).
Run: ~/.local/share/memory-layer/venv/bin/python scripts/repeats_test.py
"""

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "repeats-test"
shutil.rmtree(TEST_DATA, ignore_errors=True)
TEST_DATA.mkdir(parents=True)
os.environ["MEMORY_LAYER_DATA"] = str(TEST_DATA)  # before importing memory_layer
sys.path.insert(0, str(ROOT))

from memory_layer import memory, night, repeats, server  # noqa: E402

results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))
    results.append(ok)


def save(con, text, session, status="lesson"):
    return server._store(con, text, who="claude", status=status, tier="", replaces="", origin="remember",
                         session_id=session)[:2]


def links(con, kind="repeats"):
    return {(r["a"], r["b"]) for r in con.execute("SELECT a, b FROM links WHERE kind=?", (kind,))}


con = memory.connect()

# 1. At save. Two line-ending lessons from real memory (0.85 there).
a, line_a = save(con, "In C:\\dev\\memory-layer some files use CRLF and some mixed endings; never use sed -i on "
                      "them, and check git diff --stat for whole-file churn before committing.", "s-one")
check("first lesson: nothing learned before", "learned before" not in line_a, line_a)
b, line_b = save(con, "On Windows git repos, sed -i converts CRLF files to LF; use the Edit tool or perl for "
                      "in-place edits there.", "s-two")
check("same lesson, other session: learned before", "learned before:" in line_b and a[:memory.SHORT_ID] in line_b,
      line_b)
check("the escalation is added once to the whole reply",
      server._with_escalation(line_b + line_b).count("isn't sticking") == 1
      and "isn't sticking" not in server._with_escalation(line_a))
_, line_same = save(con, "On Windows git repos, sed -i converts CRLF files to LF; use the Edit tool or perl for "
                         "in-place edits there.", "s-later")
check("the same lesson word for word, later: strengthened and marked learned before",
      line_same.startswith("Already known") and "learned before" in line_same, line_same)
_, line_mine = save(con, "On Windows git repos, sed -i converts CRLF files to LF; use the Edit tool or perl for "
                         "in-place edits there.", "s-two")
check("...but not when it's the same conversation", "learned before" not in line_mine, line_mine)
check("linked as a repeat, new to old", (b, a) in links(con))
check("the earlier lesson isn't also a 'close to' line", line_b.count(a[:memory.SHORT_ID]) == 1, line_b)
# The two heredoc-backslash lessons (0.81 in real memory), here written in one session: a duplicate, not a repeat.
c1, _ = save(con, "Writing Windows paths inside Python strings in a heredoc turned \\b into a control character "
                  "in Jack's notes; build such paths with chr(92) or raw strings and check the result.", "s-heredoc")
c2, line_c = save(con, "In Jack's server repo, Python heredocs that write Windows paths turn \\t into a tab; use "
                       "the Edit tool or raw strings for such text, and grep for tabs afterwards.", "s-heredoc")
check("same session: not learned before", "learned before" not in line_c and (c2, c1) not in links(con), line_c)
d, line_d = save(con, "On Windows git repos, sed -i converts CRLF files to LF, so the Edit tool is used for "
                      "in-place edits there.", "s-three", status="stated")
check("not a lesson: no learned-before line", "learned before" not in line_d, line_d)

# 2. The night step, with a stand-in for Claude.
e, _ = save(con, "Before telling Jack memory lacks something, recall first; I answered from the docs.", "s-four")
f, _ = save(con, "I gave opinions on AI news without checking memory, which already had it.", "s-five")
asked = []


def ask_with(groups):
    def ask(system, user, schema, purpose=""):
        asked.append(user)
        return {"groups": groups}
    return ask


time.sleep(1.1)
since = memory.now()
time.sleep(1.1)
check("nothing new since: no call", repeats.find(con, since, ask=ask_with([])) == [] and asked == [])
g, _ = save(con, "I asked Jack about his backups instead of recalling first; memory had the answer.", "s-six")
short = lambda i: i[:memory.SHORT_ID]  # noqa: E731
# A wrap-up moment of the Code session that saved g with remember: a lesson its wrap-up kept is the same conversation.
wm = memory.upsert_moment(con, "wrap-test-six", title="Backups", summary="s", source="code", started=memory.now(),
                          ended=memory.now(), origin="wrap_up", code_session="s-six")
g2, _ = memory.add_or_reinforce(con, "When Jack asks about the server's restore steps, I read the runbook first.",
                                who="claude", status="lesson", session_id="wrap-test-six", source_id=wm)[:2]
check("a wrap-up's lesson belongs to its Code session", memory.conversation(con, memory.get(con, g2)) == "s-six")
groups = [
    {"lessons": [short(g), short(e), short(f)], "mistake": "answered without checking memory first"},
    {"lessons": [short(g), short(g2)], "mistake": "one conversation, remember and its wrap-up"},
    {"lessons": [short(g), 123, None], "mistake": "ids that aren't strings"},
    {"lessons": [short(e), short(f)], "mistake": "no new lesson in it"},
    {"lessons": [short(g), "deadbeef"], "mistake": "only one real lesson"},
    {"lessons": [short(b), short(a)], "mistake": "already linked as a repeat"},
]
out = repeats.run(con, since, ask=ask_with(groups))
check("one call, and the new lessons are marked new", len(asked) == 1 and "NEW LESSONS\n" + short(g) in asked[0])
check("only the real group is linked", out == "1 linked (1 found)" or out == "1 linked", out)
check("linked at once: every two of the three", memory.linked_repeats(con, [e, f, g]))
change = con.execute("SELECT c.* FROM changes c JOIN review r ON r.id = c.review_id WHERE r.kind='repeat'").fetchone()
check("the link is logged with its undo", change is not None and change["action"] == "approved"
      and any("unlink" in step for step in json.loads(change["undo"])))
fix = [t for t in memory.list_threads(con) if t["text"].startswith("Put a stronger fix in place")]
check("a thread asks a live session for the stronger fix", len(fix) == 1 and "checking memory first" in fix[0]["text"],
      str([t["text"] for t in fix]))
check("nothing waits in a queue", memory.count_open_reviews(con) == 0)
again = repeats.run(con, since, ask=ask_with(groups[:1]))
check("a linked group isn't linked again", again.startswith("0 linked"), again)

h, _ = save(con, "I restated a project's status in my own short words; the start-here note's words were right.", "s-7")
i, _ = save(con, "I called a feature unbuilt from a shortened reading of the start-here note.", "s-8")
grp = [{"lessons": [short(h), short(i)], "mistake": "restating status in my own words"}]
repeats.run(con, since, ask=ask_with(grp))
cid = con.execute("SELECT c.id FROM changes c JOIN review r ON r.id = c.review_id WHERE r.kind='repeat' "
                  "ORDER BY c.at DESC, c.rowid DESC LIMIT 1").fetchone()[0]
memory.undo_change(con, cid, note="different mistakes")
check("undo takes the link back", not memory.linked_repeats(con, [h, i]))
check("an undone group isn't linked again", repeats.run(con, since, ask=ask_with(grp)).startswith("0 linked"))

# One mistake, one thread: a repeat sharing a lesson with an open fix thread joins it, whatever its wording.
def fix_threads():
    return con.execute("SELECT * FROM threads WHERE status='open' AND text LIKE 'Put a stronger fix%'").fetchall()


def last_repeat_change():
    return con.execute("SELECT c.* FROM changes c JOIN review r ON r.id = c.review_id WHERE r.kind='repeat' "
                       "ORDER BY c.at DESC, c.rowid DESC LIMIT 1").fetchone()


def uses(tid):
    return con.execute("SELECT count(*) FROM uses WHERE memory_id=?", (tid,)).fetchone()[0]


j, _ = save(con, "I said the night run was broken from the wake note's line; its log showed it ran.", "s-9")
uses_before = uses(fix[0]["id"])
repeats.run(con, since, ask=ask_with([{"lessons": [short(j), short(g)],
                                        "mistake": "trusted a snapshot line over the real log"}]))
joined = last_repeat_change()
check("a repeat sharing a lesson with an open fix thread joins it",
      [t["id"] for t in fix_threads()] == [fix[0]["id"]] and {"fix_thread": fix[0]["id"]} in json.loads(joined["undo"])
      and uses(fix[0]["id"]) == uses_before + 1, str([t["text"] for t in fix_threads()]))
memory.undo_change(con, joined["id"], note="test")
check("undoing a join leaves the thread open", [t["id"] for t in fix_threads()] == [fix[0]["id"]])
# A repeat whose lessons meet the open thread only through a group whose own thread was dropped as a
# duplicate still joins it (one hop through earlier repeats).
m1, _ = save(con, "I passed on a subagent's diagnosis as fact and proposed a build before checking it.", "s-11")
m2, _ = save(con, "I repeated a hand-over's cause for a failure without reading the log myself.", "s-12")
m3, _ = save(con, "I recommended a fix from a model's finding I hadn't checked against the code.", "s-13")
repeats.run(con, since, ask=ask_with([{"lessons": [short(m1), short(m2)], "mistake": "passed on a finding unchecked"}]))
side = [t for t in fix_threads() if t["id"] != fix[0]["id"]]
check("a group sharing no lesson opens its own thread", len(side) == 1, str([t["text"] for t in fix_threads()]))
memory.close_thread(con, side[0]["id"], "dropped", note="duplicate")
repeats.run(con, since, ask=ask_with([{"lessons": [short(m2), short(g)], "mistake": "trusted a hand-over's cause"}]))
repeats.run(con, since, ask=ask_with([{"lessons": [short(m1), short(m3)], "mistake": "recommended from a finding"}]))
check("a repeat meeting the open thread only through a dropped duplicate joins it",
      [t["id"] for t in fix_threads()] == [fix[0]["id"]]
      and {"fix_thread": fix[0]["id"]} in json.loads(last_repeat_change()["undo"]),
      str([t["text"] for t in fix_threads()]))
memory.close_thread(con, fix[0]["id"], "done", note="a check-memory line in the rules note")
k, _ = save(con, "I told Jack his tool had no export from training knowledge; memory had the export notes.", "s-10")
repeats.run(con, since, ask=ask_with([{"lessons": [short(k), short(e)], "mistake": "answered without recall"}]))
again_open = fix_threads()
check("after a fix was closed, the new thread says it didn't hold, and what it was",
      len(again_open) == 1 and "didn't hold" in again_open[0]["text"]
      and "a check-memory line in the rules note" in again_open[0]["text"], str([t["text"] for t in again_open]))
check("...and undo would drop that new thread",
      {"drop_thread": again_open[0]["id"]} in json.loads(last_repeat_change()["undo"]))
memory.close_thread(con, again_open[0]["id"], "dropped", note="test")

many = [{"lessons": [short(x), short(y)], "mistake": f"mistake {n}"}
        for n, (x, y) in enumerate([(g, a), (g, b), (g, c1), (g, d), (h, a), (h, b), (h, c1)])]  # new + earlier; d isn't a lesson
capped = repeats.run(con, since, ask=ask_with(many), limit=5)
first = repeats.run(con, "", ask=ask_with(many), limit=5)
check("a later night links at most the cap; the first night, all", capped.startswith("5 linked")
      and first.startswith("1 linked"), f"{capped} / {first}")
con.close()

# 3. The night run hands the step the last check's time and records the new one.
seen = []


def repeats_ok(con, since):
    seen.append(since)
    return "0 linked"


def repeats_broken(con, since):
    seen.append(since)
    raise RuntimeError("not signed in (test)")


quiet = dict(ollama=lambda: "", ingest=lambda: (True, "", []), finder=lambda con, n: [])
first = night.run(force=True, repeats=repeats_ok, **quiet)
check("first night: every lesson is new", seen == [""] and first["steps"]["repeats"] == "0 linked", str(seen))
second = night.run(force=True, repeats=repeats_ok, **quiet)
check("next night starts from the last check", seen[-1] == first["repeats_checked"], str(seen))
broken = night.run(force=True, repeats=repeats_broken, **quiet)
check("a failed step keeps the last check", broken["repeats_checked"] == second["repeats_checked"]
      and broken["steps"]["repeats"].startswith("failed"), str(broken))

ok = all(results)
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if ok else 1)
