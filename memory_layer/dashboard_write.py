"""The dashboard's only writes: decide a proposal, undo a change (docs/dashboard.md).

Both call the functions the `review` tool calls (`memory.decide_review`, `memory.undo_change`), so a decision made
on the page is the same decision, with the same checks, as one made by asking Claude; nothing else here writes.
`dashboard.py` stays read-only. Each call opens its own connection, like the MCP tools do, and rewrites the wake
note afterwards, as `review` does.
"""

import sqlite3

from memory_layer import memory

NOTE_MAX = 500


def _note(note) -> str:
    if note is None:
        return ""
    if not isinstance(note, str):
        raise ValueError("the note must be text")
    return note.strip()[:NOTE_MAX]


def _write(work) -> str:
    con = memory.connect()
    try:
        msg = work(con)
        memory.write_wake(con)
        return msg
    finally:
        con.close()


def decide(ref, approve, note="") -> str:
    """Approve (apply what it says) or reject one open proposal. ValueError says why not."""
    if not isinstance(ref, str) or not isinstance(approve, bool):
        raise ValueError("a proposal id and approve true or false are needed")
    note = _note(note)
    return _write(lambda con: memory.decide_review(con, ref, approve, note=note))


def undo(ref, note="") -> str:
    """Take back one change (applied at once, a sort or a setting). ValueError says why not."""
    if not isinstance(ref, str):
        raise ValueError("a change id is needed")
    note = _note(note)
    try:
        return _write(lambda con: memory.undo_change(con, ref, note=note))
    except sqlite3.Error as e:
        raise ValueError(str(e)) from e
