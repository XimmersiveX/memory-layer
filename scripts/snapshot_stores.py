"""Copy every space's store out of a data root, safely, for a backup (docs/spaces-split.md, decision 5).

    python -I scripts/snapshot_stores.py <data root> <dest folder>

Backups ask this script what to copy instead of naming files, so a store added later can't be left out.
Each space's store (data_root.SPACES, at the path spaces.toml gives it) is copied through SQLite's backup API
(safe while the service writes) to the same relative path under <dest folder>, checked with
integrity_check, and only then put in place (`.part`, then renamed). The stores are copied one after
another, seconds apart: nothing links across spaces yet, so they don't need to be one instant.

The raw store files (`*/store.db`, `-wal`, `-shm`) must be left out of any file-level copy of the root;
a backup script that copies the rest should do that and call this for the stores.

Standard library only (data_root.py), so the system's python3 runs it. Prints one line per store and
exits 1 if a store is missing or a copy fails.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run with python -I

from memory_layer import data_root  # noqa: E402  (standard library only)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__.strip().splitlines()[2].strip(), file=sys.stderr)
        return 2
    root, dest = Path(argv[0]), Path(argv[1])
    failed = 0
    for space in data_root.SPACES:
        src = data_root.store(space, root)
        if not src.is_file():
            print(f"{space}: FAILED, no store at {src}")
            failed = 1
            continue
        try:
            rel = src.relative_to(root)  # a store spaces.toml puts outside the root fails here, on its own line
            data_root.backup(src, dest / rel)
            print(f"{space}: copied {rel}")
        except Exception as e:  # noqa: BLE001  (each store reported on its own)
            print(f"{space}: FAILED ({e})")
            failed = 1
    return failed


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
