"""Open-list edits test: a stretch's edits to its project's start-here note, applied as one revision and one
change, skipped when they don't match, made once per stretch, and undone. No Claude calls: the edits are given.
Uses a throwaway data folder, so real memory is untouched. Needs Ollama (embedding model only, for the note).
Run: ~/.local/share/memory-layer/venv/bin/python scripts/open_edits_test.py
"""

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "open-edits-test"
shutil.rmtree(TEST_DATA, ignore_errors=True)
TEST_DATA.mkdir(parents=True)
os.environ["MEMORY_LAYER_DATA"] = str(TEST_DATA)  # before importing memory_layer
sys.path.insert(0, str(ROOT))

from memory_layer import memory, notes, open_edits, summarize  # noqa: E402

results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))
    results.append(ok)


NOTE = """# porch: start here

## Open

- **Dimmer:** hold at 40% after midnight; waiting on Jack to try it,
  check the schedule log.
- **Gate sensor:** battery dies in a week; Claude, check `sensor.log`.

## Settled

- The porch light stays warm white.
"""

# 1. apply: add goes at the end of the list, close takes the whole item (continuation line too), change keeps
#    the marker, and the Settled section is never touched.
body, made, skipped = open_edits.apply(NOTE, [
    {"op": "close", "old": "hold at 40% after midnight", "new": "", "why": "done"},
    {"op": "change", "old": "Gate sensor", "new": "**Gate sensor:** new battery in; check it lasts a month.", "why": ""},
    {"op": "add", "old": "", "new": "- **Doorbell:** chime too quiet; waiting on Jack.", "why": ""}])
check("three edits made", len(made) == 3 and not skipped, f"{made} {skipped}")
check("close took the whole item", "Dimmer" not in body and "check the schedule log" not in body, body)
check("change kept the marker", "- **Gate sensor:** new battery in; check it lasts a month." in body, body)
check("add went at the end of Open, before Settled",
      body.index("Doorbell") < body.index("## Settled") and body.index("Gate sensor") < body.index("Doorbell"), body)
check("Settled untouched", body.endswith("## Settled\n\n- The porch light stays warm white.\n"), body)

# 2. Skips: an old that matches no item or two, one in Settled only, an add already there, past MAX_EDITS.
_, made2, skipped2 = open_edits.apply(NOTE, [
    {"op": "close", "old": "no such item", "new": "", "why": ""},
    {"op": "close", "old": "check", "new": "", "why": ""},
    {"op": "close", "old": "warm white", "new": "", "why": ""},
    {"op": "add", "old": "", "new": "- **Gate sensor:** battery dies in a week; Claude, check `sensor.log`.", "why": ""}]
    + [{"op": "add", "old": "", "new": f"Item {i}", "why": ""} for i in range(4)])
whys = [s["skipped"] for s in skipped2]
check("no match, two matches, Settled-only and a repeat add are skipped",
      whys[:4] == ["old matches 0 items", "old matches 2 items", "old matches 0 items", "already in the note"], str(whys))
check("under the limit nothing more is skipped", len(made2) == 4 and len(whys) == 4, str(whys))
many = [{"op": "add", "old": "", "new": f"Item {i}", "why": ""} for i in range(7)]
_, made3, skipped3 = open_edits.apply(NOTE, [{"op": "close", "old": "no such item", "new": "", "why": ""}] + many)
check("the limit counts edits made, not asked", len(made3) == open_edits.MAX_EDITS
      and [s["skipped"] for s in skipped3] == ["old matches 0 items", "past the limit", "past the limit"],
      str([s["skipped"] for s in skipped3]))
cb, cm, _ = open_edits.apply(NOTE, [{"op": "change", "old": "hold at 40%", "new": "", "why": ""}])
check("a change to nothing is a close: no blank line left", cm[0]["op"] == "close" and "Dimmer" not in cb
      and "## Open\n\n- **Gate sensor" in cb and "`sensor.log`.\n\n## Settled" in cb, cb)
eb, _, _ = open_edits.apply("# x\n\n## Open\n\n## Settled\n", [{"op": "add", "old": "", "new": "First."}])
check("an add to an empty list keeps the blank line under the heading", eb == "# x\n\n## Open\n\n- First.\n\n## Settled\n", repr(eb))
check("no Open section: everything skipped",
      [s["skipped"] for s in open_edits.apply("# x\n\nNothing open.\n", [{"op": "add", "new": "a", "old": ""}])[2]]
      == ["no Open section"])
fenced = "# x\n\n## Open\n\n- Run it:\n  ```\n  # a shell comment\n  ```\n- Second.\n\n## Settled\n\n- Done.\n"
fb, fm, _ = open_edits.apply(fenced, [{"op": "close", "old": "Second.", "new": "", "why": ""}])
check("a # line inside a fence doesn't end the Open section", len(fm) == 1 and "Second." not in fb
      and "# a shell comment" in fb, fb)
nb, nm, _ = open_edits.apply("# x\n\n## Open\n\n1. First thing.\n2. Second thing.\n", [{"op": "add", "old": "", "new": "- Third."}])
check("a numbered list gets the next number", "2. Second thing.\n3. Third." in nb, nb)

# 3. undo takes each step back in reverse, whatever else the note gained meanwhile.
later = body + "\n## Gotchas\n\n- New section a session wrote.\n"
for step in reversed(made):
    later = open_edits.undo(later, step)
check("undo restores the Open list", later.startswith(NOTE.split("## Settled")[0]), later)
check("undo keeps what came later", "New section a session wrote." in later)
try:
    open_edits.undo(body.replace("chime too quiet", "chime fixed"), made[2])
    check("undo refuses an item changed since", False)
except ValueError:
    check("undo refuses an item changed since", True)

# 4. save: one revision, one `open_edits` change; again for the same moment: nothing; undo_change restores.
con = memory.connect()
notes.create(con, "porch/start-here.md", NOTE, who="claude")
edits = [{"op": "close", "old": "Gate sensor", "new": "", "why": "replaced"},
         {"op": "add", "old": "", "new": "**Doorbell:** chime too quiet.", "why": ""}]
r = open_edits.save(con, "porch", edits, session_id="s-porch-1", model="claude-test", moment_id="m1")
note = notes.get(con, "porch/start-here.md")
check("saved as one revision", r["rev"] == 2 and note["rev"] == 2 and "Doorbell" in note["body"]
      and "Gate sensor" not in note["body"], str(r))
rev = con.execute("SELECT who, model, session_id FROM note_revisions WHERE note_id=? AND rev=2", (note["id"],)).fetchone()
check("the revision records its writer", tuple(rev) == ("claude", "claude-test", "s-porch-1"), str(tuple(rev)))
ch = con.execute("SELECT * FROM changes WHERE action='open_edits'").fetchall()
check("one change logged", len(ch) == 1 and ch[0]["id"] == r["change"], str([dict(c) for c in ch]))
again = open_edits.save(con, "porch", edits, session_id="s-porch-1", model="claude-test", moment_id="m1")
check("the same stretch again changes nothing", not again["made"] and notes.get(con, "porch/start-here.md")["rev"] == 2
      and again["skipped"][0]["skipped"] == "already made for this stretch", str(again))
check("a project with no note: skipped", open_edits.save(con, "nowhere", edits, session_id="s", model=None, moment_id="m2")["skipped"][0]
      ["skipped"] == "no start-here note")
log = [json.loads(x) for x in open_edits.LOG.read_text().splitlines()]
check("each stretch with edits logged", len(log) == 3 and log[0]["change"] == r["change"], str(len(log)))

from memory_layer import night  # noqa: E402
check("the morning line counts it", night._changes_since(con, "", "2000-01-01T00:00:00").get("open_edits") == 1
      and "1 start-here Open list(s) updated" in memory.night_line({"changes": {"open_edits": 1}}))

print(memory.undo_change(con, r["change"][:8]))
note = notes.get(con, "porch/start-here.md")
check("undo_change restores the note", note["body"] == NOTE and note["rev"] == 3, note["body"])
check("the change is marked undone",
      con.execute("SELECT undone FROM changes WHERE id=?", (r["change"],)).fetchone()[0] is not None)

# 4b. One item at a time (`id:n`, numbered as `review` lists them): a wrong item goes, a right one stays.
r = open_edits.save(con, "porch", edits, session_id="s-porch-2", model="claude-test", moment_id="m2")
cid = r["change"][:8]
listed = memory.format_change(con.execute("SELECT * FROM changes WHERE id=?", (r["change"],)).fetchone())
check("review numbers the items", "undo=[id:n]: 1 close" in listed and "2 add" in listed, listed)
print(memory.undo_change(con, cid + ":2"))
body = notes.get(con, "porch/start-here.md")["body"]
check("item 2 taken back, item 1 kept", "Doorbell" not in body and "Gate sensor" not in body, body)
row = con.execute("SELECT * FROM changes WHERE id=?", (r["change"],)).fetchone()
check("the change is not undone yet", row["undone"] is None)
check("review marks the item undone", "(undone)" in memory.format_change(row), memory.format_change(row))
for bad in (cid + ":2", cid + ":3", cid + ":x"):
    try:
        memory.undo_change(con, bad)
        check(f"{bad} refused", False)
    except ValueError as e:
        check(f"{bad} refused", True, str(e))
print(memory.undo_change(con, cid))  # the rest: item 1 only, item 2 isn't taken back twice
body = notes.get(con, "porch/start-here.md")["body"]
check("the whole undo takes back what's left", body == NOTE, body)
check("then the change is undone",
      con.execute("SELECT undone FROM changes WHERE id=?", (r["change"],)).fetchone()[0] is not None)
r = open_edits.save(con, "porch", edits, session_id="s-porch-3", model="claude-test", moment_id="m3")
for n in ("1", "2"):
    memory.undo_change(con, r["change"][:8] + ":" + n)
check("undoing every item undoes the change", notes.get(con, "porch/start-here.md")["body"] == NOTE and
      con.execute("SELECT undone FROM changes WHERE id=?", (r["change"],)).fetchone()[0] is not None)

# 5. summarize asks for open_edits only with a start-here note, and in the last call only.
calls = []
real_ask = summarize.thinker.ask
summarize.thinker.ask = lambda system, user, schema, **kw: (calls.append((system, user, schema)) or
                                                           {"title": "t", "summary": "s", "decisions": [],
                                                            "open_items": [], "keep": "", "facts": [],
                                                            "open_edits": [{"op": "add", "old": "", "new": "x",
                                                                            "why": ""}]})
try:
    from memory_layer.transcript import Session, Turn
    sess = Session("s1", "porch", started="2026-12-01T10:00:00", ended="2026-12-01T11:00:00",
                   turns=[Turn("user", "Fix the doorbell."), Turn("assistant", "Done.")])
    out = summarize.summarize(sess, backend="claude", facts=True, project="porch", has_notes=True, start_here=NOTE)
    system, user, schema = calls[-1]
    check("with a note: prompt, note and schema ask for open_edits",
          open_edits.PROMPT in system and NOTE in user and "open_edits" in schema["required"]
          and out["open_edits"][0]["new"] == "x")
    summarize.summarize(sess, backend="claude", facts=True, project="porch", has_notes=True)
    system, user, schema = calls[-1]
    check("without one: not asked", open_edits.PROMPT not in system and "open_edits" not in schema["properties"])
finally:
    summarize.thinker.ask = real_ask

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
