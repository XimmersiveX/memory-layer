"""One step test: the pieces around saving a stretch's facts at once.
  1. session_project: a session's project is the nearest folder up with notes, or a git worktree's main checkout.
  2. facts_prompt: the memory-keep rule is in it, and a project with notes is kept out of memory.
  3. A wrap-up after the stretch's facts were saved strengthens them instead of saving reworded copies.
  4. apply_now: a crash mid-way leaves nothing that blocks a later try; a repeat is the same change when
     it links the same lessons, whatever the mistake is called.
Uses a throwaway data folder, so real memory is untouched. Needs Ollama (embedding model only).
"""

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "one-step-test"
shutil.rmtree(TEST_DATA, ignore_errors=True)
TEST_DATA.mkdir(parents=True)
os.environ["MEMORY_LAYER_DATA"] = str(TEST_DATA)  # before importing memory_layer
sys.path.insert(0, str(ROOT))

from memory_layer import ingest, stretch_facts, memory, notes, server, summarize  # noqa: E402
from memory_layer.transcript import Session, Turn  # noqa: E402

results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))
    results.append(bool(ok))


con = memory.connect()

# 1. session_project
notes.create(con, "garden/start-here.md", "# Garden\n\nBeds built.\n", reason="test")
tree = TEST_DATA / "tree"
(tree / "garden" / "src").mkdir(parents=True)
(tree / "garden" / ".git" / "worktrees" / "beds").mkdir(parents=True)
(tree / "garden-beds").mkdir()
(tree / "garden-beds" / ".git").write_text(f"gitdir: {tree / 'garden' / '.git' / 'worktrees' / 'beds'}\n")
(tree / "porch").mkdir()


def proj(cwd):
    return ingest.session_project(con, Session("s", "x", cwd=str(cwd) if cwd else ""))


check("the project's own folder", proj(tree / "garden") == ("garden", True), str(proj(tree / "garden")))
check("a subfolder belongs to the project above", proj(tree / "garden" / "src") == ("garden", True))
check("a worktree belongs to its main checkout", proj(tree / "garden-beds") == ("garden", True),
      str(proj(tree / "garden-beds")))
check("a folder without notes is itself, without notes", proj(tree / "porch") == ("porch", False))
check("a folder that's gone still gets its name", proj(tree / "gone" / "shed") == ("shed", False))
check("no folder: no project", proj("") == ("", False))

# 2. facts_prompt
p_notes, p_none = summarize.facts_prompt("garden", True), summarize.facts_prompt("porch", False)
check("the memory-keep rule is in the prompt", summarize.belongs_rule()[:60] in p_none)
check("a project with notes stays out of memory", "nothing about garden itself goes in memory" in p_notes)
check("a project without notes may go in", "porch, has no notes of its own" in p_none)

# 3. a wrap-up after the stretch's facts were saved
sess = Session("s-porch", "porch", cwd=str(tree / "porch"), title="Porch light", started="2026-11-26T20:00:00",
               ended="2026-11-26T21:00:00",
               turns=[Turn("user", "Let's hold the porch light at 40% brightness after midnight.")])
mid = memory.upsert_moment(con, sess.session_id, title="Porch light", summary="Jack dimmed the porch light.",
                           source="code", started=sess.started, ended=sess.ended, origin="ingest")
fact = {"text": "Jack decided to dim the porch light to 40% after midnight.", "who": "user", "status": "decided",
        "quote": "hold the porch light at 40% brightness"}
saved = stretch_facts.save(con, mid, sess, [fact], "claude-opus-5-5")
stretch = con.execute("SELECT * FROM memories WHERE kind='fact' AND session_id='s-porch'").fetchone()
check("saved at once, marked as from a stretch", saved and stretch["origin"] == "keep_pass", stretch["origin"])
n = con.execute("SELECT count(*) FROM memories WHERE kind='fact'").fetchone()[0]
reworded = "After midnight the porch light runs at 40 percent, as Jack chose."
sim = float(memory.embed(reworded) @ memory.embed(fact["text"]))
fid, line, restated = server._store(con, reworded, who="user", status="decided", tier="", replaces="",
                                    origin="wrap_up", session_id="s-porch")
check("the wrap-up's reworded copy strengthens the stretch's fact", fid == stretch["id"] and restated
      and con.execute("SELECT count(*) FROM memories WHERE kind='fact'").fetchone()[0] == n
      and "this session's stretch" in line and sim < memory.DUPLICATE_SIMILARITY, f"similarity {sim:.2f}: {line}")
fid2, line2, _ = server._store(con, reworded, who="user", status="decided", tier="", replaces="",
                               origin="wrap_up", session_id="s-other")
check("...but not another session's wrap-up", "this session's stretch" not in line2, line2)

# 4. apply_now
real = memory.add_or_reinforce


def broken(*a, **k):
    raise RuntimeError("Ollama went away")


memory.add_or_reinforce = broken
other = {**fact, "text": "Jack keeps the porch light off on full-moon nights.", "quote": "hold the porch light"}
try:
    stretch_facts.save(con, mid, sess, [other], "claude-opus-5-5")
    crashed = False
except RuntimeError:
    crashed = True
memory.add_or_reinforce = real
check("a crash mid-way is raised", crashed)
check("...and leaves nothing open", memory.count_open_reviews(con) == 0)
check("...nor a fact half saved", not con.execute("SELECT 1 FROM memories WHERE text LIKE '%full-moon%'").fetchone())
retry = stretch_facts.save(con, mid, sess, [other], "claude-opus-5-5")
check("a later try saves it", retry and retry.startswith("Saved"), str(retry))

a = memory.add_fact(con, "Check the heredoc quoting before running it.", who="claude", status="lesson",
                    session_id="s-one", created="2026-11-20T10:00:00")
b = memory.add_fact(con, "Check heredoc backslashes before running the script.", who="claude", status="lesson",
                    session_id="s-two", created="2026-11-22T10:00:00")
first = memory.apply_now(con, "repeat", {"lessons": [a, b], "mistake": "heredoc quoting"}, why="t", source="test")
again = memory.apply_now(con, "repeat", {"lessons": [b, a], "mistake": "shell escaping"}, why="t", source="test")
check("a repeat is linked once", first is not None and again is None, f"{first!r} / {again!r}")
check("one change logged for it", con.execute("SELECT count(*) FROM review WHERE kind='repeat'").fetchone()[0] == 1)

con.close()
shutil.rmtree(TEST_DATA, ignore_errors=True)
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
