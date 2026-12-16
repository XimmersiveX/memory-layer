"""Claude's sorting of stored facts (docs/sorting.md): memory.sort_fact, its change log and its undo.

  1. A rewrite: the old fact goes cold, linked to a new fact with the old one's who and status; one `sorted`
     change in `changes`, listed by recent_changes; undo puts the old fact back live and the new one cold
     behind it (nothing deleted); a second undo is refused.
  2. A retire (by=): the old fact goes cold behind a fact already live; undo puts it back, the other untouched.
  3. Refused, with nothing changed or logged: both text and by, neither, a fact already replaced, by itself.
  4. The start-here check (notes.start_here_problems, step 3): flags a start-here over 80 lines or with more
     than 3 status words; says nothing for a short one or for any other note.
Uses a throwaway data folder (memory-layer-tests/sorting-test). Needs Ollama (embedding model only).
Run: python scripts/sorting_test.py
"""

import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "sorting-test"
shutil.rmtree(TEST_DATA, ignore_errors=True)
TEST_DATA.mkdir(parents=True)
os.environ["MEMORY_LAYER_DATA"] = str(TEST_DATA)  # before importing memory_layer
sys.path.insert(0, str(ROOT))

from memory_layer import memory, notes  # noqa: E402

AT = "2026-12-01T09:00:00"
results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))
    results.append(ok)


def live(con, mid) -> bool:
    return memory.get(con, mid)["superseded_by"] is None


def refused(fn) -> bool:
    try:
        fn()
    except ValueError:
        return True
    return False


def main() -> int:
    con = memory.connect()
    stale = memory.add_fact(con, "Since 2026-11-25 the shed's notes live in the blue binder.", who="both",
                            status="done", created=AT)
    n_mem = con.execute("SELECT count(*) FROM memories").fetchone()[0]

    # 1. a rewrite
    cid, new = memory.sort_fact(con, stale[:8], text="From 2026-11-25 to 2026-12-02 the shed's notes lived in the "
                                "blue binder; since 2026-12-02 they are in the green box.",
                                why="the binder was retired", model="claude-test")
    old, made = memory.get(con, stale), memory.get(con, new)
    check("rewrite: the old fact is cold behind the new one", old["superseded_by"] == new and live(con, new))
    check("rewrite: the new fact keeps who and status, origin sorting",
          (made["who"], made["status"], made["origin"]) == ("both", "done", "sorting"))
    check("rewrite: linked as a correction",
          con.execute("SELECT 1 FROM links WHERE a=? AND b=? AND kind='corrects'", (new, stale)).fetchone() is not None)
    changes = [c for c in memory.recent_changes(con) if c["id"] == cid]
    check("rewrite: one `sorted` change, listed", len(changes) == 1 and changes[0]["action"] == "sorted"
          and changes[0]["why"] == "the binder was retired" and changes[0]["model"] == "claude-test")
    memory.undo_change(con, cid[:8])
    check("rewrite undone: the old fact live, the new one cold behind it, nothing deleted",
          live(con, stale) and memory.get(con, new)["superseded_by"] == stale
          and con.execute("SELECT count(*) FROM memories").fetchone()[0] == n_mem + 1)
    check("a second undo is refused", refused(lambda: memory.undo_change(con, cid[:8])))

    # 2. a retire
    done = memory.add_fact(con, "On 2026-11-30 the shed got its green box for notes.", who="both", status="done",
                           created=AT)
    cid2, to = memory.sort_fact(con, stale, by=done, why="the plan happened")
    check("retire: cold behind the fact that settles it", to == done and memory.get(con, stale)["superseded_by"] == done
          and live(con, done))
    memory.undo_change(con, cid2)
    check("retire undone: both live", live(con, stale) and live(con, done))

    # 3. refusals leave nothing behind
    n_changes = con.execute("SELECT count(*) FROM changes").fetchone()[0]
    check("refused: text and by, neither, by itself, an already replaced fact",
          refused(lambda: memory.sort_fact(con, stale, text="x", by=done))
          and refused(lambda: memory.sort_fact(con, stale))
          and refused(lambda: memory.sort_fact(con, stale, by=stale))
          and refused(lambda: memory.sort_fact(con, new, text="y")))
    check("refused: nothing logged, the fact still live",
          con.execute("SELECT count(*) FROM changes").fetchone()[0] == n_changes and live(con, stale))

    hp = notes.start_here_problems
    short, long_ = "# x\n\n## Open\n\n- never pushed\n", "\n".join(["- a line"] * 81)
    status = "Deployed 12-01. Pushed. Merged. Shipped LIVE.\n"
    check("start-here check: quiet for a short one and for other notes",
          hp("p/start-here.md", short) == [] and hp("p/history.md", long_ + status) == [])
    check("start-here check: flags length and status words",
          len(hp("p/start-here.md", long_)) == 1 and "81 lines" in hp("p/start-here.md", long_)[0]
          and len(hp("p/start-here.md", status)) == 1 and "5 status words" in hp("p/start-here.md", status)[0])

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
