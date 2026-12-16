"""Each project's files folder: <data root>/personal/files/<project>/.

A project's git-ignored `notes` link points here. It holds what isn't a note: screenshots, mockups, fixtures,
scratch files. Notes themselves (start-here notes, ideas, history, the wiki, how-we-work) live only in the store and
are read and changed with notes_read and notes_edit; nothing writes them out as files any more.

A Markdown file left here by habit is never lost: adopt() takes it in as the note at the same path (a new
note, a revision of the note already there, or a removed note brought back) and then deletes the file, which
the store now holds. The day worker runs it every few minutes.
"""

import logging
from pathlib import Path

from memory_layer import data_root, notes, notes_import

log = logging.getLogger(__name__)

WHY = "written as a file in the project's notes folder, taken into the store"


def strays(home: Path | None = None) -> list[tuple[str, Path]]:
    """Every Markdown note under the files folder, as (note path, file). Hidden folders are never read."""
    home = home or data_root.files()
    if not home.is_dir():
        return []
    found = []
    for f in home.rglob("*.md"):
        path = f.relative_to(home).as_posix()
        if notes_import.wanted(path):  # not in a hidden folder, a valid note path
            found.append((path, f))
    return found


def _take(con, path: str, body: str) -> str:
    """Put one file's text into the store; returns which count it adds to."""
    note = notes.get(con, path)
    if note is None:
        notes.create(con, path, body, reason=WHY)
        return "adopted"
    if note["removed"]:
        notes.restore_text(con, path, body, reason=WHY)
        return "changed"
    if body != note["body"]:
        notes.hand_edit(con, path, body, reason=WHY)
        return "changed"
    return "same"


def adopt(con, *, home: Path | None = None, found: list | None = None) -> dict:
    """Take every stray Markdown note into the store, then delete its file. `found`: strays() already run."""
    out = {"adopted": 0, "changed": 0, "same": 0}
    for path, f in strays(home) if found is None else found:
        try:
            key = _take(con, path, f.read_text(encoding="utf-8", errors="replace"))
        except notes.NoteError as e:
            log.warning("files sweep: %s: %s", path, e)
        else:
            out[key] += 1
            f.unlink()
    return out
