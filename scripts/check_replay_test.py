"""Tests for scripts/check_replay.py: the commit check that asks for a Replay: line.

check() on its own, then the hook end to end in a throwaway git repo (a real `git commit`, refused and
let through). Touches no memory data; MEMORY_LAYER_DATA points at a temp folder all the same.
"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
TMP = Path(tempfile.mkdtemp(prefix="memory-layer-tests-"))
os.environ["MEMORY_LAYER_DATA"] = str(TMP / "data")

from check_replay import HOOK, WATCHED, check  # noqa: E402

passed = 0


def ok(cond: bool, what: str) -> None:
    global passed
    if not cond:
        print(f"FAIL: {what}")
        sys.exit(1)
    passed += 1


try:
    code = ["memory_layer/push_hook.py"]
    ok(check([], "Docs only") is None, "no watched files need nothing")
    w = lambda *fs: [f for f in fs if WATCHED.match(f)]  # noqa: E731
    ok(w("docs/plan.md", "scripts/x.py", "memory_layer/sub/x.py") == [], "docs, scripts, deeper modules unwatched")
    ok(w("skills/memory-keep/SKILL.md", "templates/settings.toml", "memory_layer/memory.py") ==
       ["skills/memory-keep/SKILL.md", "templates/settings.toml", "memory_layer/memory.py"], "watched paths")
    ok(check(code, "Push: tweak") == "no Replay: line", "watched file without a line is refused")
    ok(check(code, "Push\n\nReplay: 171 labels since 11-29, the third slot dropped 29") is None, "a replay passes")
    ok(check(code, "Push\n\nReplay: none, a bug fix in the cap") is None, "none with a reason passes")
    ok(check(code, "Push\n\nReplay: none") is not None, "bare none is refused")
    ok(check(code, "Push\n\nReplay: none.") is not None, "none with only punctuation is refused")
    ok(check(code, "Push\n\nReplay: yes") is not None, "a one-word replay is refused")
    ok(check(code, "Push\n# Replay: none, a comment line\n") == "no Replay: line", "comment lines don't count")
    verbose = "Push\n# ------------------------ >8 ------------------------\nReplay: in the diff, not the message"
    ok(check(code, verbose) == "no Replay: line", "the verbose diff below the scissors doesn't count")

    # End to end: the installed hook in a real repo, run by a real git commit.
    repo = TMP / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "memory_layer").mkdir()
    shutil.copy(HERE / "check_replay.py", repo / "scripts")
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "-c", f"core.hooksPath={repo}/.git/hooks"]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    r = subprocess.run([sys.executable, "scripts/check_replay.py", "--install"], cwd=repo, capture_output=True, text=True)
    ok(r.returncode == 0 and (repo / ".git/hooks/commit-msg").read_text() == HOOK, "--install writes the hook")
    (repo / "memory_layer/a.py").write_text("x = 1\n")
    subprocess.run(git + ["add", "-A"], check=True)
    r = subprocess.run(git + ["commit", "-q", "-m", "Change a"], capture_output=True, text=True)
    ok(r.returncode != 0 and "no Replay: line" in r.stderr, "a real commit without the line is refused")
    r = subprocess.run(git + ["commit", "-q", "-m", "Change a\n\nReplay: none, first commit of a test"],
                       capture_output=True, text=True)
    ok(r.returncode == 0, f"a real commit with the line goes in ({r.stderr.strip()})")
    (repo / "notes.txt").write_text("hi\n")
    subprocess.run(git + ["add", "-A"], check=True)
    r = subprocess.run(git + ["commit", "-q", "-m", "Notes"], capture_output=True, text=True)
    ok(r.returncode == 0, "a commit of unwatched files needs no line")
    r = subprocess.run([sys.executable, "scripts/check_replay.py", "--install"], cwd=repo, capture_output=True, text=True)
    ok(r.returncode == 0, "--install again is harmless")
    print(f"{passed}/{passed} passed")
finally:
    shutil.rmtree(TMP, ignore_errors=True)
