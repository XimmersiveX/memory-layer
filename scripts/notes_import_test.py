"""The notes-home import (memory_layer/notes_import.py, docs/one-store.md), on a fixture git repo and, read-only,
on the real notes home.

  1. add, edit, rename and delete commits become the right revisions; a delete is a tombstone with the commit subject
  2. non-Markdown files are left out; uncommitted and untracked Markdown is picked up
  3. the byte check passes when history and files agree, and catches it when they don't
  4. importing loads every revision; a second run adds nothing
  5. kinds by path; remotes normalized; projects found from `notes` links
  6. the real notes home: every file accounted for, byte check clean, revision count equals git's (read-only)

Embeddings are faked, so no Ollama. Uses throwaway folders under data/notes-import-test.
Run: ~/.local/share/memory-layer/venv/bin/python scripts/notes_import_test.py
"""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "notes-import-test"
shutil.rmtree(TEST_DATA, ignore_errors=True)
TEST_DATA.mkdir(parents=True)
os.environ["MEMORY_LAYER_DATA"] = str(TEST_DATA)  # before importing memory_layer
sys.path.insert(0, str(ROOT))

from memory_layer import memory, notes, notes_import  # noqa: E402

results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ""))
    results.append(bool(ok))


def fake_embed_many(texts):
    out = []
    for t in texts:
        v = np.frombuffer(hashlib.sha256(t.encode()).digest(), dtype=np.uint8).astype(np.float32) - 127.5
        out.append(v / np.linalg.norm(v))
    return np.stack(out) if out else np.zeros((0, 32), dtype=np.float32)


memory.embed_many = fake_embed_many

NOTES_HOME = ROOT.parent / "notes"  # the real one, read only
REPO = TEST_DATA / "notes-home"
REPO.mkdir()
ENV = {**os.environ, "GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
       "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@example.invalid", "GIT_CONFIG_GLOBAL": "/dev/null"}


def git(*args, date="2026-11-20T10:00:00-07:00"):
    subprocess.run(["git", "-C", str(REPO), *args], check=True, capture_output=True,
                   env={**ENV, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date})


def write(rel, text):
    p = REPO / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def commit(msg, date):
    git("add", "-A")
    git("commit", "-q", "-m", msg, date=date)


git("init", "-q")
write("proj/start-here.md", "# Proj\n\nFirst.\n")
write("proj/gone.md", "# Gone\n\nSoon deleted.\n")
write("proj/shot.png", "not markdown")
commit("Start proj", "2026-11-20T10:00:00-07:00")
write("proj/start-here.md", "# Proj\n\nSecond.\n")
commit("Proj: second", "2026-11-21T10:00:00-07:00")
git("mv", "proj/start-here.md", "proj/handover.md")
commit("Rename the start-here note", "2026-11-22T10:00:00-07:00")
(REPO / "proj/gone.md").unlink()
commit("Drop gone.md", "2026-11-23T10:00:00-07:00")
write("wiki/sources/Paper 2026-11-24.md", "# Paper\n\nQuoted text.\n")
write("how-we-work.md", "# How we work\n\nRules.\n")
commit("Wiki source and rules", "2026-11-24T10:00:00-07:00")
write("proj/handover.md", "# Proj\n\nSecond, edited but not committed.\n")
write("proj/untracked.md", "# Untracked\n\nNever committed.\n")

# 1 and 2
revs, problems = notes_import.histories(REPO)
check("every Markdown note found, the png left out",
      sorted(revs) == ["how-we-work.md", "proj/gone.md", "proj/handover.md", "proj/untracked.md",
                       "wiki/sources/Paper 2026-11-24.md"], str(sorted(revs)))
h = revs["proj/handover.md"]
check("the renamed note keeps its history under its new path: add, edit, rename, uncommitted",
      [v["reason"] for v in h] == ["Start proj", "Proj: second", "Rename the start-here note (renamed from proj/start-here.md)",
                                   "uncommitted change in the notes home"], str([v["reason"] for v in h]))
check("...each revision has the text of its commit", [v["body"] for v in h[:2]] == ["# Proj\n\nFirst.\n",
                                                                                    "# Proj\n\nSecond.\n"])
check("...and the commit's date, in local time", h[0]["at"].startswith("2026-11-20") and len(h[0]["at"]) == 19)
g = revs["proj/gone.md"]
check("a deleted file ends in a tombstone carrying the commit subject",
      g[-1]["action"] == "remove" and "Drop gone.md" in g[-1]["reason"] and g[-1]["body"] == g[0]["body"])
check("an untracked file is picked up and reported", "proj/untracked.md" in revs and
      any("never committed" in p for p in problems))

# 3
check("byte check passes when history and files agree", notes_import.check_against_files(REPO, revs) == [])
broken = {k: [dict(v) for v in hist] for k, hist in revs.items()}
broken["how-we-work.md"][-1]["body"] = "something else"
check("...and catches a mismatch", any("how-we-work.md" in b for b in notes_import.check_against_files(REPO, broken)))

# 4
con = memory.connect()
done = notes_import.import_all(con, REPO, revs)
check("import loads every note and revision",
      done["imported"] == 5 and done["revisions"] == sum(len(v) for v in revs.values()), str(done))
n = notes.get(con, "proj/handover.md")
check("...the last revision is the current body, rev = number of revisions",
      n["body"] == (REPO / "proj/handover.md").read_text() and n["rev"] == 4)
check("...the deleted one is a tombstone", notes.get(con, "proj/gone.md")["removed"] is not None)
check("...and the history reads back", [r["rev"] for r in notes.history(con, "proj/handover.md")] == [4, 3, 2, 1])
again = notes_import.import_all(con, REPO, revs)
check("a second run adds nothing", again["imported"] == 0 and again["skipped"] == 5)

# 5
check("kinds by path", [notes_import.kind_for(p)[0] for p in
                        ("how-we-work.md", "wiki/sources/x.md", "wiki/Mem0.md", "wiki/index.md",
                         "proj/retro-2026-11-27.md", "proj/research.md", "proj/to-research.md", "proj/ideas.md")]
      == ["rule", "source", "research", "rule", "research", "research", "note", "note"])
check("a source is untrusted", notes_import.kind_for("wiki/sources/x.md")[2] == "untrusted")
check("remotes normalized", [notes_import.normalize_remote(u) for u in
                             ("git@github.com:Owner/repo.git", "https://github.com/Owner/repo", "ssh://git@host/x/y.git")]
      == ["github.com/Owner/repo", "github.com/Owner/repo", "host/x/y"])
proj_root = TEST_DATA / "work"
(proj_root / "proj-code").mkdir(parents=True)
(proj_root / "proj-code" / "notes").symlink_to(REPO / "proj")
(proj_root / "unrelated").mkdir()
found = notes_import.find_projects(REPO, [proj_root])
check("projects found from notes links", list(found) == ["proj"] and found["proj"]["folders"] == ["proj-code"])

# 6: the real notes home, read-only
if (NOTES_HOME / ".git").exists():
    real, real_problems = notes_import.histories(NOTES_HOME)
    files = {f.relative_to(NOTES_HOME).as_posix() for f in NOTES_HOME.rglob("*.md") if ".git" not in f.parts}
    live = {p for p, hist in real.items() if hist[-1]["action"] != "remove"}
    check("real notes home: every Markdown file is a live note",
          live == {f for f in files if notes_import.wanted(f)})
    check("...byte check clean", notes_import.check_against_files(NOTES_HOME, real) == [])
    out = subprocess.run(["git", "-C", str(NOTES_HOME), "log", "--name-only", "--format=", "--", "*.md"],
                         check=True, capture_output=True, text=True).stdout.split("\n")
    in_git = sum(1 for line in out if line and notes_import.wanted(line))
    extra = sum(1 for hist in real.values() for v in hist if v["git_commit"] is None)
    check("...one revision per commit that touched each file", sum(len(h) for h in real.values()) == in_git + extra,
          f"{sum(len(h) for h in real.values())} vs {in_git} + {extra}")
else:
    print("SKIP  the real notes home (not found)")

con.close()
shutil.rmtree(TEST_DATA, ignore_errors=True)
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
