"""Where the data root is, and what is in it: the one place that says so (docs/spaces-split.md).

Standard library only, so the hooks can import it without slowing down. MEMORY_LAYER_DATA overrides
(every test sets it before importing memory_layer). Otherwise the root is the installed place,
~/.local/share/memory-layer/data.

Functions, not constants: a script may read the live root, then point MEMORY_LAYER_DATA at a throwaway
copy before importing the rest; a value fixed at first import would send the copy's writes to the live
memory.

Inside the root: `spaces.toml` (each space's store), one folder per space (`memory/` with its store,
`transcripts/`; `personal/` and `library/`, each with its store;
docs/spaces-split.md), `system/` (logs, the service token, hook notes, locks, the night's record), `lab/`
(private evidence and benchmark data:
kept, never read by the memory itself), `cache/` (built from the rest and built again at will: the
transcript index). Backups are kept outside it (scripts/snapshot_stores.py).

The rule that goes with it: nothing ever creates the live root or a new live memory.db on its own,
since a wrong path would start a second, empty memory unnoticed. With no root, the hooks do nothing
and `memory.connect()` refuses (as it does when any space's store is missing); only an explicit MEMORY_LAYER_DATA (a test, a scratch run) or the
installer makes one.
"""

import os
import sqlite3
from pathlib import Path

DEFAULT = Path.home() / ".local" / "share" / "memory-layer" / "data"
# Each space's store when spaces.toml doesn't name one. Order matters: memory.connect() attaches the others in
# this order, and SQLite resolves an unqualified table name in the first store that has it.
STORES = {"memory": "memory/store.db", "personal": "personal/store.db", "library": "library/store.db"}
SPACES = tuple(STORES)
# Whether recall searches a space unless asked (spaces.toml's `searched_by_default` overrides): the library holds
# what was read from outside, reached through the research that cites it.
SEARCHED_BY_DEFAULT = {"memory": True, "personal": True, "library": False}


def explicit() -> bool:
    return "MEMORY_LAYER_DATA" in os.environ


def root() -> Path:
    return Path(os.environ["MEMORY_LAYER_DATA"]) if explicit() else DEFAULT


def missing() -> bool:
    """True when the live root isn't there (the link gone, a machine not set up)."""
    return not explicit() and not root().is_dir()


def off() -> bool:
    """True when MEMORY_LAYER_OFF=1: every hook does nothing, so a `claude -p` check run from a session (does a
    project's CLAUDE.local.md load?) is neither woken, pushed to nor archived as a session."""
    return os.environ.get("MEMORY_LAYER_OFF") == "1"


def settings(base: Path | None = None) -> Path:
    """The user's settings file (memory_layer/settings.py, docs/settings.md)."""
    return (base or root()) / "settings.toml"


def system(base: Path | None = None) -> Path:
    return (base or root()) / "system"


def lab(base: Path | None = None) -> Path:
    return (base or root()) / "lab"


def cache(base: Path | None = None) -> Path:
    """What the memory builds from its own data and can build again: the transcript index
    (transcript_index.py). Safe to delete while the service is stopped; backups may leave it out."""
    return (base or root()) / "cache"


def files(base: Path | None = None) -> Path:
    """Each project's files folder, personal/files/<project>/ (memory_layer/note_files.py): its `notes` link
    points there. Screenshots, fixtures, scratch: what isn't a note."""
    return (base or root()) / "personal" / "files"


def transcripts(base: Path | None = None) -> Path:
    """The cold copies of sessions, in the memory's folder: one `<session id>.jsonl` each, in convert.py's
    format, written by the service from /turns (turns.py). A fixed place, not read from spaces.toml."""
    return (base or root()) / "memory" / "transcripts"


def raw_transcripts(base: Path | None = None) -> Path:
    """The raw Claude Code copies an older archive hook made before /turns: `<folder>/<session>.jsonl`,
    frozen and no longer written. The memory reads the converted copies in transcripts()."""
    return (base or root()) / "memory" / "transcripts-raw"


def backup(src: Path, dst: Path) -> None:
    """A store copied safely (SQLite's backup API, so a writer can keep going), checked with integrity_check,
    and only then put at `dst` (written as `.part`, then renamed). Raises if the copy isn't sound."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    part = dst.with_name(dst.name + ".part")
    part.unlink(missing_ok=True)
    source = sqlite3.connect(Path(src).resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
    target = sqlite3.connect(part)
    try:
        source.backup(target)
        ok = target.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        target.close()
        source.close()
    if not ok:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"integrity_check failed on the copy of {src}")
    part.replace(dst)


def _entry(space: str, base: Path) -> dict:
    """The space's table in spaces.toml, {} when there is no file or no entry."""
    spaces_file = base / "spaces.toml"
    if not spaces_file.is_file():
        return {}
    import tomllib  # only here: the hooks that don't import config never need it
    with open(spaces_file, "rb") as f:
        return tomllib.load(f).get("spaces", {}).get(space) or {}


def store(space: str = "memory", base: Path | None = None) -> Path:
    """A space's store file: spaces.toml's `store` for it, relative to the root, else STORES."""
    base = base or root()
    entry = _entry(space, base)
    return base / entry["store"] if entry.get("store") else base / STORES[space]


def searched_by_default(space: str, base: Path | None = None) -> bool:
    """Whether recall searches this space unless asked: spaces.toml's setting, else SEARCHED_BY_DEFAULT."""
    return bool(_entry(space, base or root()).get("searched_by_default", SEARCHED_BY_DEFAULT[space]))
