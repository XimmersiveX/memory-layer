"""Commit check: a commit that changes how memory-layer behaves says what was replayed first.

The rule (AGENTS.md, working rules): before building a change meant to improve behaviour, replay it on
the transcript archive or the logs. A written rule alone didn't hold (it was
broken three times), so this check asks at the one point that can't be skipped: the commit.

A commit that touches memory_layer/*.py, skills/ or the settings template needs a line in its message:

    Replay: <what was replayed, and the result>
    Replay: none, <why not> (a bug fix, a refactor, wording, a test)

Anything else is refused, with the reason. `git log --grep "Replay: none"` lists every commit that went
without one. Run from the repo's .git/hooks/commit-msg (installed by `--install`); standard library only.

    python3 scripts/check_replay.py <commit message file>     # what the hook runs
    python3 scripts/check_replay.py --install                 # write .git/hooks/commit-msg
"""

import re
import subprocess
import sys
from pathlib import Path

WATCHED = re.compile(r"^(memory_layer/[^/]+\.py|skills/.+|templates/settings\.toml)$")
REPLAY = re.compile(r"^Replay:\s*(.*)$", re.IGNORECASE | re.MULTILINE)

HOOK = """#!/usr/bin/env bash
# memory-layer's own commit-msg hook (written by scripts/check_replay.py --install).
exec python3 "$(git rev-parse --show-toplevel)/scripts/check_replay.py" "$1"
"""


def message_text(raw: str) -> str:
    """The message as git will keep it: comment lines and the verbose diff dropped."""
    raw = raw.split("# ------------------------ >8 ------------------------")[0]
    return "\n".join(ln for ln in raw.splitlines() if not ln.startswith("#"))


def check(watched: list[str], message: str) -> str | None:
    """None if the commit may go in, else why it may not. `watched`: its files the rule covers."""
    if not watched:
        return None
    m = REPLAY.search(message_text(message))
    if not m:
        return "no Replay: line"
    if len(m.group(1).split()) < 3:  # "none" alone, "yes", "done": no what or why
        return "the Replay: line needs what was replayed and the result, or 'none, <why not>'"
    return None


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()


def watched_files() -> list[str]:
    """The staged files the rule covers."""
    return [f for f in git("diff", "--cached", "--name-only").splitlines() if WATCHED.match(f)]


def install() -> int:
    hooks = Path(git("rev-parse", "--git-common-dir")) / "hooks"
    hook = hooks / "commit-msg"
    if hook.exists() and hook.read_text() != HOOK:
        print(f"{hook} exists and is something else; not overwritten")
        return 1
    hooks.mkdir(parents=True, exist_ok=True)
    hook.write_text(HOOK)
    hook.chmod(0o755)
    print(f"installed {hook}")
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["--install"]:
        return install()
    if len(argv) != 1:
        print(__doc__)
        return 2
    if (Path(git("rev-parse", "--git-dir")) / "MERGE_HEAD").exists():
        return 0
    watched = watched_files()
    why = check(watched, Path(argv[0]).read_text(encoding="utf-8", errors="replace"))
    if why is None:
        return 0
    print(f"commit refused: {why}.\n  It changes {', '.join(watched)}.\n"
          "  Add a line:  Replay: <what was replayed, and the result>\n"
          "          or:  Replay: none, <why not>   (a bug fix, a refactor, wording, a test)\n"
          "  The rule and why: AGENTS.md, working rules; scripts/check_replay.py.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
