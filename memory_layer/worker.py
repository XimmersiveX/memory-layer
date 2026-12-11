"""The day worker (docs/service.md): ingest every few minutes, not only at night.

Each stretch of a session that has closed (quiet for STRETCH_GAP_MINUTES, or a SessionEnd mark) gets its own
moment and keep-pass facts within minutes, while the session itself may still be going (docs/stretches.md). It is ingest itself
(memory_layer/ingest.py) under ingest's own lock: if another ingest is going (the night's, or a worker's
that runs long), this run is skipped, and the night's waits for a worker's to finish. Quiet when there is nothing to do: it prints only what it
processed. Run: python -m memory_layer.worker (timer: scripts/night/memory-worker.timer).

It also takes in Markdown notes left as files in a project's notes folder (note_files.adopt): each
becomes the note at that path (new, a revision, or brought back) and the file is deleted.
"""

import contextlib
import io
import sys

from memory_layer import ingest, memory, note_files


def sweep_notes() -> None:
    """Take stray Markdown notes in the files folders into the store; says only what it found. Never fails
    the worker."""
    try:
        stray = note_files.strays()
        if not stray:  # the usual case: no store connection needed
            return
        con = memory.connect()
        try:
            found = note_files.adopt(con, found=stray)
        finally:
            con.close()
    except Exception as e:  # the notes sweep must never stop ingest
        print(f"NOTES sweep failed: {e}")
        return
    if any(found.values()):
        print(f"NOTES taken in from files: new {found['adopted']}, changed {found['changed']}, "
              f"already there {found['same']}")


# Ingest's lines for what it processed, kept for the journal (an indented line belongs to the one above it).
# WAIT is left out on purpose: a session that is still going would print it every 10 minutes.
SHOWN = ("NEW", "NEXT", "TAIL", "REDO", "MORE", "FAIL", "GAVE UP", "STOP", "     ")


def shown(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.startswith(SHOWN)]


def run() -> int:
    sweep_notes()
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = ingest.main([], wait_s=0)
    if code == ingest.BUSY:
        return 0  # another ingest is going: normal for a timer every 10 minutes
    lines = shown(out.getvalue())
    if lines:
        print("\n".join(lines))
    return code


if __name__ == "__main__":
    sys.exit(run())
