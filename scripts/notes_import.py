"""Import the notes home into the store (ADR-001, docs/one-store.md).

Dry run by default: reads the notes home's git history, prints each file's kind and revision count, checks
that every last revision equals its file byte for byte, and writes nothing.

  --apply        write into the store (a second run skips notes already there)
  --notes-home   the notes home (default: config.NOTES_HOME)

The notes go into the personal and library stores (docs/spaces-split.md), so this writes a whole data root:
the live one, or a copy named by MEMORY_LAYER_DATA (try a copy first). On the live root, --apply first copies
the personal and library stores to data/backups/ through SQLite's backup.
Run: ~/.local/share/memory-layer/venv/bin/python scripts/notes_import.py [--apply]
"""

import argparse
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from memory_layer import data_root, memory, notes_import  # noqa: E402
from memory_layer.config import DATA_DIR, NOTES_HOME  # noqa: E402

PROJECT_ROOTS = [Path.home() / "Work"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--notes-home", type=Path, default=NOTES_HOME)
    a = ap.parse_args()

    revs, problems = notes_import.histories(a.notes_home)
    kinds = Counter()
    for path in sorted(revs):
        kind = notes_import.kind_for(path)[0]
        kinds[kind] += 1
        state = "removed" if revs[path][-1]["action"] == "remove" else ""
        print(f"{kind:9} {len(revs[path]):3} revs  {path} {state}")
    total = sum(len(h) for h in revs.values())
    print(f"\n{len(revs)} notes, {total} revisions; " + ", ".join(f"{k} {n}" for k, n in sorted(kinds.items())))
    for p in problems:
        print(f"note: {p}")
    bad = notes_import.check_against_files(a.notes_home, revs)
    for b in bad:
        print(f"MISMATCH: {b}")
    print("byte check: " + ("every note equals its file" if not bad else f"{len(bad)} mismatches"))
    projects = notes_import.find_projects(a.notes_home, PROJECT_ROOTS)
    for name, p in sorted(projects.items()):
        print(f"project {name}: remote {p['remote'] or '-'}, folders {', '.join(p['folders'])}")
    if not a.apply:
        print("\nDry run: nothing written. --apply to import.")
        return 1 if bad else 0
    if bad:
        print("Not importing while files and history disagree.")
        return 1

    if not data_root.explicit():  # the live root: back up the stores the import writes
        stamp = time.strftime('%Y%m%d-%H%M%S')
        for space in memory.NOTE_SPACES:
            backup = DATA_DIR / "backups" / f"{space}-before-notes-import-{stamp}.db"
            data_root.backup(data_root.store(space, DATA_DIR), backup)
            print(f"backup: {backup}")
    con = memory.connect()
    t0 = time.perf_counter()
    done = notes_import.import_all(con, a.notes_home, revs)
    notes_import.save_projects(con, projects)
    con.close()
    print(f"imported {done['imported']} notes ({done['revisions']} revisions), skipped {done['skipped']} already "
          f"there, {len(projects)} projects, in {time.perf_counter() - t0:.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
