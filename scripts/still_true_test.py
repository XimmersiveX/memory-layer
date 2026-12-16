"""The still-true pass and its writing side (docs/sorting.md, "Keeping it sorted").

  1. Candidates: an old snapshot-worded fact with a newer fact on the same subject is read; one too young, a
     lesson, and one with nothing newer nearby are not.
  2. A night with a fake Claude: a rewrite of a shared fact is applied (a `sorted` change, undoable); a retire
     of the user's decision is applied the same way, with no proposal; a
     keep and a check are only logged; a verdict for a fact not in the batch is refused. The morning line.
  2b. The second look: a `check` fact is read once more in one call with tools (the prompt names the folders);
     its keep settles the check, is logged as a look with tools, and isn't looked at again. The tool flags
     (--restricted, the data root denied to files and commands, git only inside the folders and only to read,
     no git -c, --output or `..`, no command that takes a path) and the stream reader.
  3. Read once: the next night has no candidates until a newer memory comes; then the fact is read again.
  4. dry_run: verdicts come back, nothing changes, nothing is logged.
  5. snapshot_worded; `remember` and `wrap_up` note snapshot wording; `remember(replaces=)` logs a `replaced` change that
     `review` can undo.
Uses a throwaway data folder (memory-layer-tests/still-true-test). Needs Ollama (embedding model only); no
Claude call leaves the machine.
Run: python scripts/still_true_test.py
"""

import asyncio
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "still-true-test"
shutil.rmtree(TEST_DATA, ignore_errors=True)
TEST_DATA.mkdir(parents=True)
os.environ["MEMORY_LAYER_DATA"] = str(TEST_DATA)  # before importing memory_layer
sys.path.insert(0, str(ROOT))

from memory_layer import memory, server, still_true, thinker  # noqa: E402

OLD, NEWER, YOUNG = "2026-11-01T09:00:00", "2026-11-20T09:00:00", "2026-12-08T09:00:00"
NIGHT, NIGHT2 = "2026-12-10T03:00:00", "2026-12-11T03:00:00"
results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))
    results.append(ok)


def short(i):
    return i[:memory.SHORT_ID]


def main() -> int:
    con = memory.connect()
    add = lambda text, who, status, at: memory.add_fact(con, text, who=who, status=status, created=at)  # noqa: E731
    shed = add("Since 2026-11-01 the shed's garden tools hang on the north wall of the shed.", "both", "done", OLD)
    shed_new = add("On 2026-11-20 the shed's garden tools moved from the north wall to the new rack by the door.",
                   "both", "done", NEWER)
    roof = add("As of 2026-11-01 Jack has decided the shed roof is painted green this year.", "user", "decided", OLD)
    roof_new = add("Jack decided on 2026-11-20 that the shed roof stays unpainted this year after all.", "user",
                   "decided", NEWER)
    fence = add("As of 2026-11-01 the garden fence's gate latch is currently broken.", "claude", "to_check", OLD)
    add("On 2026-11-20 the garden fence's gate latch was looked at and still sticks a little.", "claude", "done", NEWER)
    young = add("Since 2026-12-08 the porch light is currently on a timer at the porch.", "both", "done", YOUNG)
    add("On 2026-12-09 the porch light timer was moved to dusk at the porch.", "both", "done", NIGHT)
    lesson = add("As of 2026-11-01 I currently check the shed's garden tools wall before saying where they hang.",
                 "claude", "lesson", OLD)
    lonely = add("Since 2026-11-01 the attic fan is currently set to its lowest speed.", "both", "done", OLD)

    # 1. candidates
    found = {f["id"]: newer for f, newer in still_true.candidates(con, NIGHT)}
    check("old snapshot facts with something newer nearby are read",
          {shed, roof, fence} <= set(found) and shed_new in {r["id"] for s, r in found[shed]}, str(len(found)))
    check("too young, a lesson, nothing newer nearby: not read",
          not {young, lesson, lonely} & set(found))

    # 2. a night with a fake Claude
    seen = []

    def fake(system, user, schema, *, purpose="", model=None):
        seen.append(user)
        return {"verdicts": [
            {"id": short(shed), "action": "rewrite", "why": "the tools moved on 11-20",
             "text": "From 2026-11-01 to 2026-11-20 the shed's garden tools hung on the north wall; then they moved "
                     "to the rack by the door."},
            {"id": short(roof), "action": "retire", "by": short(roof_new), "why": "Jack changed it on 11-20"},
            {"id": short(fence), "action": "check", "why": "only a look at the gate can tell"},
            {"id": "ffffffff", "action": "keep", "why": "not in the batch"}],
            thinker.ANSWERED_BY: "claude-test"}

    n_changes = con.execute("SELECT count(*) FROM changes").fetchone()[0]
    dry = still_true.run(con, ask=fake, at=NIGHT, dry_run=True, tool_facts=0)
    check("dry run: verdicts back, nothing changed or logged",
          len(dry["verdicts"]) == 3 and memory.get(con, shed)["superseded_by"] is None
          and con.execute("SELECT count(*) FROM changes").fetchone()[0] == n_changes and not still_true.LOG.exists())

    out = still_true.run(con, ask=fake, at=NIGHT, tool_facts=0)
    check("one call for the batch, the fact and its newer memory in it",
          len(seen) == 2 and short(shed) in seen[-1] and "rack by the door" in seen[-1])
    check("counts", (out["read"], out["applied"], out["check"], out["refused"]) == (3, 2, 1, 1), str(out))
    new_shed = memory.get(con, shed)["superseded_by"]
    sorted_ = sorted((c for c in memory.recent_changes(con, at=NIGHT) if c["action"] == "sorted"),
                     key=lambda c: "roof" in c["what"])
    check("shared fact rewritten: cold behind the history, a `sorted` change by the model that answered",
          new_shed and "rack" in memory.get(con, new_shed)["text"] and len(sorted_) == 2
          and sorted_[0]["model"] == "claude-test")
    check("the user's decision retired too, logged, no proposal (the pass decides alone)",
          memory.get(con, roof)["superseded_by"] == roof_new and "roof" in sorted_[1]["what"]
          and con.execute("SELECT count(*) FROM review").fetchone()[0] == 0)
    check("check: the fact untouched, logged",
          memory.get(con, fence)["superseded_by"] is None and short(fence) in still_true.LOG.read_text())
    memory.undo_change(con, sorted_[0]["id"])
    memory.undo_change(con, sorted_[1]["id"])
    check("the rewrite and the retire undo from `review`", memory.get(con, shed)["superseded_by"] is None
          and memory.get(con, roof)["superseded_by"] is None)
    line = memory.night_line({"finished": NIGHT, "still_true": out})
    check("morning line", "still-true: 2 stale fact(s) sorted (undoable in `review`), 1 need a look" in line,
          line)
    check("the check's id kept in the night's counts", out["check_ids"] == [short(fence)], str(out))
    rec = {"finished": NIGHT, "still_true": out}
    check("with the store, an open check still counts", "1 need a look" in memory.night_line(rec, con))
    con.execute("UPDATE memories SET superseded_by=? WHERE id=?", (shed, fence))
    line = memory.night_line(rec, con)
    check("a check settled since the night counts no longer", "0 need a look" in line, line)
    old = {"finished": NIGHT, "still_true": {"applied": 0, "check": 1}}
    check("an older record without ids keeps its count", "1 need a look" in memory.night_line(old, con))
    con.execute("UPDATE memories SET superseded_by=NULL WHERE id=?", (fence,))

    # 2b. the second look
    due = lambda: [f["id"] for f, _ in still_true.to_look_at(con, still_true.open_ids(still_true._last()), 10)]  # noqa: E731
    check("the check is up for a second look", due() == [fence])
    looks = []

    def fake_look(system, user, schema, *, purpose="", model=None, tools=None):
        looks.append((system, user, tools))
        return {"verdicts": [{"id": short(fence), "action": "keep", "why": "the gate's notes say it was fixed"}],
                thinker.ANSWERED_BY: "claude-test"}

    tools = thinker.Tools((Path("/garden"),), ("shed-lock status *",))
    LOOK_AT = "2026-12-10T06:00:00"
    out2 = still_true.run(con, ask=fake_look, at=LOOK_AT, calls=0, tools=tools)
    system, user, given = looks[0] if looks else ("", "", None)
    check("one call with the tools, the prompt naming the folders and commands",
          len(looks) == 1 and given == tools and "/garden" in system and "shed-lock status" in system
          and short(fence) in user and "gate latch" in user)
    check("its keep settles the check, counted with the night's", (out2["kept"], out2["looked"], out2["check_ids"])
          == (1, 1, []), str(out2))
    last = still_true._last()[fence]
    check("logged as a look with tools", last["tools"] and last["action"] == "keep", str(last))
    check("not looked at again", due() == [])
    flags = thinker._tool_flags(tools)
    check("tool flags: restricted, no prompts, the data root denied, the folders added, git -C only to read",
          "--restricted" in flags and flags[flags.index("--permission-prompts") + 1] == "none"
          and f"Read({memory.DATA_DIR}/**)" in flags and "/garden" in flags and "Bash(shed-lock status *)" in flags
          and any(f.startswith("Bash(*") and "memory-layer-tests" in f for f in flags)
          and {"Bash(*.ssh*)", "Bash(*..*)", "Bash(git *-c *)", "Bash(git *--output*)", "Bash(git -C /garden log *)",
               "Bash(git -C /garden/* show *)"} <= set(flags)
          and not any(f.startswith(("Bash(ls", "Bash(stat", "Bash(git log", "Bash(git -C *")) for f in flags)
          and not any(f.startswith("Bash(git -C") and not any(w in f for w in (" log", " show", " status", " config"))
                      for f in flags), " ".join(flags[:12]))
    stream = "\n".join(json.dumps(e) for e in (
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read",
                                                        "input": {"file_path": "/garden/gate.md"}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "is_error": True,
                                                  "content": "Permission to read /x has been denied."}]}},
        {"type": "user", "message": "a plain string"},
        {"type": "result", "num_turns": 2, "structured_output": {"verdicts": []}}))
    final, calls, denied = thinker._read_stream(stream + "\nnot json")
    check("the stream reader: the result, the calls, the denials",
          final["num_turns"] == 2 and calls == ["Read: /garden/gate.md"] and denied == 1, str((calls, denied)))

    # 3. read once, again when something newer comes
    again = {f["id"] for f, _ in still_true.candidates(con, NIGHT2)}
    check("next night: nothing read twice", not {shed, roof, fence} & again, str(again))
    add("On 2026-12-10 the garden fence's gate latch was replaced, so the gate latch closes cleanly.",
        "claude", "done", "2026-12-10T12:00:00")
    again = {f["id"] for f, _ in still_true.candidates(con, NIGHT2)}
    check("a newer memory nearby: read again", fence in again and shed not in again, str(again))

    # 5. the writing side
    check("snapshot wording",
          memory.snapshot_worded("Since 2026-12-02 X is in Y.") and memory.snapshot_worded("Z is now on the laptop.")
          and not memory.snapshot_worded("On 2026-12-02 X moved to Y.")
          and not memory.snapshot_worded("As of 12-02 I check first.", "lesson"))
    con.close()
    reply = asyncio.run(server.remember("Since 2026-12-05 the shed key is currently on the hook by the back door.",
                                        who="both", status="done"))
    check("remember notes snapshot wording", memory.SNAPSHOT_NOTE in reply, reply)
    plain = asyncio.run(server.remember("On 2026-12-05 Jack hung the shed key on the hook by the back door.",
                                        who="both", status="done"))
    check("no note for dated history", memory.SNAPSHOT_NOTE not in plain, plain)
    wrapped = asyncio.run(server.wrap_up(
        title="Shed key and gate", summary="Jack and I sorted the shed key and the gate.",
        facts=[server.Fact(text="The garden gate is now painted green.", who="user", status="done"),
               server.Fact(text="On 2026-12-05 Jack oiled the garden gate's hinge.", who="user", status="done")]))
    check("wrap_up notes snapshot wording once, naming only that fact",
          wrapped.count(memory.SNAPSHOT_NOTE) == 1
          and re.search(re.escape(memory.SNAPSHOT_NOTE) + r" \(id [0-9a-f]+\)", wrapped) is not None,
          wrapped)
    con = memory.connect()
    key = con.execute("SELECT id FROM memories WHERE text LIKE 'On 2026-12-05 Jack hung%'").fetchone()["id"]
    reply = asyncio.run(server.remember("On 2026-12-06 the shed key moved from the back door hook to the kitchen "
                                        "drawer.", who="both", status="done", replaces=short(key)))
    rep = [c for c in memory.recent_changes(con) if c["action"] == "replaced"]
    check("remember(replaces=) logs a `replaced` change", "Replaced:" in reply and len(rep) == 1, reply)
    memory.undo_change(con, rep[0]["id"])
    check("...and `review` undoes it", memory.get(con, key)["superseded_by"] is None)

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
