"""The night judge (docs/judge.md): what it may apply, the change log, undo, and the evidence it reads.

A fake Claude answers, so no call leaves the machine. Uses a throwaway data folder (memory-layer-tests/
judge-test), so real memory is untouched. Needs Ollama (embedding model only).
Run: python scripts/judge_test.py
"""

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "judge-test"
shutil.rmtree(TEST_DATA, ignore_errors=True)
TEST_DATA.mkdir(parents=True)
os.environ["MEMORY_LAYER_DATA"] = str(TEST_DATA)  # before importing memory_layer
sys.path.insert(0, str(ROOT))

from memory_layer import judge, memory, notes, thinker  # noqa: E402

AT = "2026-12-01T09:00:00"
LATER = "2026-12-02T09:00:00"
NIGHT = "2026-12-03T03:00:00"
results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))
    results.append(ok)


def pointers(con) -> tuple:
    """What the judge's changes touch: who replaces whom, the links, the threads' states."""
    return (sorted(map(tuple, con.execute("SELECT id, superseded_by FROM memories"))),
            sorted(map(tuple, con.execute("SELECT a, b, kind FROM links"))),
            sorted(map(tuple, con.execute("SELECT id, status FROM threads"))))


def main() -> int:
    con = memory.connect()
    cols = {r["name"] for r in con.execute("PRAGMA table_info(review)")}
    check("review gains the judge's columns", {"judged", "judge_why", "judge_fix", "judged_at", "judge_model"} <= cols)

    notes.create(con, "how-we-work.md", "# How we work\n\nOld rule.\n", at=AT)
    r = notes.get(con, "how-we-work.md")
    notes.edit(con, "how-we-work.md", "Old rule.", "New rule.", rev=r["rev"], at=NIGHT)

    m1 = memory.upsert_moment(con, "s-a", title="Porch light fixed", summary="Jack fixed the porch light.",
                              source="code", started=AT, cwd="/home/x/Work/house")
    m2 = memory.upsert_moment(con, "s-b", title="Porch light repair", summary="Jack repaired the porch light.",
                              source="code", started=AT, cwd="/home/x/Work/house")
    l1 = memory.add_fact(con, "I stated a count from a note without checking the queue.", who="claude",
                         status="lesson", created=AT, session_id="s-a")
    l2 = memory.add_fact(con, "I repeated a status from a snapshot without looking at the machine.", who="claude",
                         status="lesson", created=LATER, session_id="s-b")
    f_person = memory.add_fact(con, "Jack decided the shed gets a green roof.", who="user", status="decided", created=AT)
    f_new = memory.add_fact(con, "The shed roof is red, Claude read on a receipt.", who="claude", status="stated",
                            created=LATER)
    f_later = memory.add_fact(con, "The porch light runs on a motion sensor.", who="user", status="stated",
                              created=NIGHT)
    t_id = memory.open_thread(con, "Buy porch light bulbs", at=AT)[0]

    p_merge = memory.propose(con, "merge", {"keep": m1, "drop": m2}, cites=[m1, m2], source="test", at=LATER)[0]
    p_repeat = memory.propose(con, "repeat", {"lessons": [l1, l2], "mistake": "stated a status unchecked"},
                              cites=[l1, l2], source="test", at=LATER)[0]
    p_thread = memory.propose(con, "thread_closure", {"thread": t_id, "note": "bought"}, cites=[m1],
                              source="test", at=LATER)[0]
    p_keep = memory.propose(con, "keep_pass", {"facts": [{"text": "Jack likes warm white bulbs.", "who": "user",
                                                          "status": "stated"},
                                                         {"text": "Jack likes warm white bulbs", "who": "user",
                                                          "status": "stated"}], "moment": m1},
                            cites=[m1], source="test", at=LATER)[0]
    p_contra = memory.propose(con, "contradiction", {"old": f_person, "new": f_new}, cites=[f_person, f_new],
                              source="test", at=LATER)[0]
    g1 = memory.add_fact(con, "The compost bin sits by the north fence.", who="claude", status="stated", created=AT)
    g2 = memory.add_fact(con, "The compost bin is by the north fence.", who="claude", status="stated", created=AT)
    p_gone = memory.propose(con, "merge", {"keep": g1, "drop": g2}, cites=[g1, g2], source="test", at=LATER)[0]
    memory.supersede(con, g2, g1, "merged by hand meanwhile")  # so approving it no longer applies
    f_gate = memory.add_fact(con, "The garden gate is painted blue now.", who="claude", status="stated", created=AT)
    p_rewrite = memory.propose(con, "contradiction", {"old": f_gate, "text": "On 12-01 the garden gate was blue.",
                                                      "who": "claude", "status": "stated"},
                               cites=[f_gate], source="test", at=LATER)[0]

    # 1. The judge approves or rejects; nothing else is applied (nothing waits for the user).
    try:
        memory.apply_judged(con, p_merge, "ask", "x")
        not_a_decision = ""
    except ValueError as e:
        not_a_decision = str(e)
    check("only approve or reject applies", "not 'ask'" in not_a_decision
          and memory.resolve_review(con, p_merge)["status"] == "open", not_a_decision)

    # 2. The evidence: everything named in full, memory as it stood at as_of, the rules as they stood.
    row = memory.resolve_review(con, p_keep)
    ev = judge.evidence(con, row, as_of=LATER)
    check("evidence names the moment in full", "Jack fixed the porch light." in ev, ev[:300])
    check("a fact made after as_of is left out", "motion sensor" not in ev)
    check("a fact made after as_of is in today's evidence", "motion sensor" in judge.evidence(con, row))
    check("rules as they stood", "Old rule." in judge._rules_as_of(con, LATER)
          and "New rule." in judge._rules_as_of(con, NIGHT))
    check("the prompt carries the skill's rules", "**merge**" in judge.system_prompt("R")
          and "has no other home" in judge.system_prompt("R"))

    # 3. A night: a fake Claude answers per kind.
    answers = {"merge": "approve", "repeat": "approve", "thread_closure": "reject", "keep_pass": "approve",
               "contradiction": "approve"}
    asked = []

    def fake(system, user, schema, purpose="", model=None):
        kind = purpose.split()[-1]
        asked.append(kind)
        return {"decision": answers[kind], "why": f"test reason for {kind}",
                "fix": "a line in how-we-work" if kind == "repeat" else "", thinker.ANSWERED_BY: "claude-opus-test"}

    before = pointers(con)
    out = judge.run(con, ask=fake, at=NIGHT)
    check("every open proposal judged once",
          sorted(asked) == sorted(list(answers) + ["contradiction", "merge"]) and out["judged"] == 7, str(out))
    check("counts", out == {"judged": 7, "applied": 5, "rejected": 2}, str(out))
    gone = memory.resolve_review(con, p_gone)
    gone_change = next(c for c in memory.recent_changes(con, at=NIGHT) if c["review_id"] == p_gone)
    check("an approval that no longer applies is closed as rejected, with the reason",
          gone["status"] == "rejected" and gone_change["action"] == "rejected"
          and gone_change["why"].startswith("no longer applies"), str(dict(gone_change)))
    status = {p: memory.resolve_review(con, p)["status"] for p in (p_merge, p_repeat, p_thread, p_keep, p_contra,
                                                                    p_rewrite)}
    check("every proposal decided, none left for the user",
          status == {p_merge: "approved", p_repeat: "approved", p_thread: "rejected", p_keep: "approved",
                     p_contra: "approved", p_rewrite: "approved"}, str(status))
    kept = con.execute("SELECT * FROM memories WHERE text = 'Jack likes warm white bulbs.'").fetchone()
    check("the keep pass saved its fact", kept is not None and kept["strength"] > 0)
    keep_undo = json.loads(next(c for c in memory.recent_changes(con, at=NIGHT) if c["review_id"] == p_keep)["undo"])
    check("a near-duplicate in the same pass adds no restore over its fade", keep_undo == [{"fade": kept["id"]}],
          str(keep_undo))
    check("Jack's decision replaced by the newer fact", memory.get(con, f_person)["superseded_by"] == f_new)
    gate_new = memory.get(con, f_gate)["superseded_by"]
    check("the rewritten fact made and the old one replaced",
          gate_new and memory.get(con, gate_new)["text"] == "On 12-01 the garden gate was blue.")
    check("the merge applied", memory.get(con, m2)["superseded_by"] == m1)
    check("the repeat linked", memory.linked_repeats(con, [l1, l2]))
    fix = [t for t in memory.list_threads(con, at=NIGHT) if t["text"].startswith("Put a stronger fix")]
    check("an approved repeat opens a thread for the fix", len(fix) == 1 and "how-we-work" in fix[0]["text"])
    check("the fix thread shows in memory-layer's wake note", fix[0]["project"] == "memory-layer"
          and "Put a stronger fix" in memory.session_wake_text(con, "/home/x/Work/memory-layer", at=NIGHT))
    rep_change = next(c for c in memory.recent_changes(con, at=NIGHT) if c["review_id"] == p_repeat)
    check("the change row carries the thread's undo", any("drop_thread" in st for st in json.loads(rep_change["undo"])))
    check("the rejected closure left the thread open", memory.get_thread(con, t_id)["status"] == "open")
    changes = memory.recent_changes(con, at=NIGHT)
    check("seven changes logged", len(changes) == 7 and {c["action"] for c in changes} == {"approved", "rejected"})
    check("the note says the judge decided", "night judge" in memory.resolve_review(con, p_merge)["note"])
    check("the model that answered is recorded", memory.resolve_review(con, p_keep)["judge_model"] == "claude-opus-test"
          and all(c["model"] == "claude-opus-test" for c in changes))

    asked.clear()
    again = judge.run(con, ask=fake, at=NIGHT)
    check("judged once: nothing read again", asked == [] and again["judged"] == 0, str(again))

    # 4. Undo refuses to revive a memory replaced again since; then it puts every pointer back.
    m3 = memory.upsert_moment(con, "s-c", title="Porch light, all of it", summary="x", source="code", started=NIGHT)
    con.execute("UPDATE memories SET superseded_by=? WHERE id=?", (m3, m2))
    con.commit()
    merge_change = next(c for c in changes if c["review_id"] == p_merge)
    try:
        memory.undo_change(con, merge_change["id"], at=NIGHT)
        refused = ""
    except ValueError as e:
        refused = str(e)
    check("undo refused when replaced again since", "replaced again" in refused
          and memory.get(con, m2)["superseded_by"] == m3 and memory.linked_repeats(con, [l1, l2])
          and not memory.resolve_change(con, merge_change["id"])["undone"], refused)
    con.execute("UPDATE memories SET superseded_by=? WHERE id=?", (m1, m2))
    con.execute("UPDATE memories SET superseded_by=? WHERE id=?", (m1, m3))  # out of the comparison below
    con.commit()
    before = (sorted(before[0] + [(m3, m1)]), before[1], before[2])
    old_ids = {i for i, _ in before[0]}
    for c in changes:
        memory.undo_change(con, c["id"][:8], at=NIGHT)
    after = pointers(con)
    check("undo restores what the changes touched", [x for x in after[0] if x[0] in old_ids] == before[0]
          and after[1] == before[1], str(after[1]))
    check("undo: a fact a keep pass saved goes cold, kept", memory.get(con, kept["id"])["strength"] == 0)
    check("undo: a rewritten fact goes cold behind the old one", memory.get(con, gate_new)["superseded_by"] == f_gate
          and memory.get(con, f_gate)["superseded_by"] is None)
    threads_now = dict(pointers(con)[2])
    check("the fix thread is dropped, the others as before",
          threads_now[fix[0]["id"]] == "dropped" and threads_now[t_id] == "open")
    check("an undone approval is rejected, never proposed again",
          memory.resolve_review(con, p_merge)["status"] == "rejected"
          and memory.proposed_before(con, "merge", {"keep": m1, "drop": m2}) == p_merge)
    r_thread = memory.resolve_review(con, p_thread)
    check("an undone reject is open again, with fresh time", r_thread["status"] == "open" and r_thread["created"] == NIGHT)
    try:
        memory.undo_change(con, changes[0]["id"], at=NIGHT)
        twice = ""
    except ValueError as e:
        twice = str(e)
    check("undo twice refused", "already undone" in twice, twice)

    # 5. Claude offline: the step stops and the rest wait a night.
    def offline(*a, **k):
        raise thinker.ThinkerError("claude -p failed: offline (test)")

    con.execute("UPDATE review SET judged=NULL WHERE id=?", (p_thread,))
    con.commit()
    stopped = judge.run(con, ask=offline, at=NIGHT)
    check("offline stops the step", stopped.get("stopped", "").endswith("offline (test)") and stopped["judged"] == 0)
    check("the morning line says so",
          "the judge stopped" in memory.night_line({"finished": NIGHT, "judge": stopped}))
    check("the morning line counts what it did", "the judge applied 5 and rejected 2 (each undoable"
          in memory.night_line({"finished": NIGHT, "judge": out}))

    # 6. A bad answer is an error, not a decision.
    try:
        judge.judge(con, memory.resolve_review(con, p_thread), ask=lambda *a, **k: {"decision": "maybe", "why": ""})
        bad = ""
    except thinker.ThinkerError as e:
        bad = str(e)
    check("an answer outside approve/reject is refused", "maybe" in bad, bad)
    try:
        judge.judge(con, memory.resolve_review(con, p_thread), ask=lambda *a, **k: {"decision": "ask", "why": ""})
        bad = ""
    except thinker.ThinkerError as e:
        bad = str(e)
    check("'ask' is no longer an answer", "ask" in bad, bad)

    con.close()
    shutil.rmtree(TEST_DATA, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
