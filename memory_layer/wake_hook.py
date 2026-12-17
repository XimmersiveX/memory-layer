"""What a Claude Code session starts with: the rules (the WAKE_RULES_NOTE note), then its wake note about the
folder it opens in (memory.session_wake_text), under WAKE_MAX_CHARS (docs/wake-and-rules.md). Built by the
service's /wake, or here by wake_client.py. A hand-over goes only to the first session opened in its folder,
which claims it (memory.find_handover, claim_handover). The rules are kept in system/rules.md for when the store
can't be read. Each delivery is one line in system/wakes.jsonl.
A second SessionStart hook (start_here_client.py, the service's /start-here) sends the folder's start-here note
in full (start_here, below): Claude Code cuts each hook's text at 10,000 characters, so it gets its own room.
"""

import json
import time

from memory_layer import data_root, memory, notes, settings
from memory_layer.config import DATA_DIR, SYSTEM_DIR, WAKE_LOCK_WAIT_MS, WAKE_MAX_CHARS, WAKE_RULES_NOTE
from memory_layer.wake_client import RULES_COPY, hook_json  # stdlib-only, so the client needs no store

WAKE_LOG = SYSTEM_DIR / "wakes.jsonl"

HEADER = ("From memory-layer, Claude's own long-term memory, kept locally: first how we work, the rules for every "
          f"session (change them only with `notes_edit` on {WAKE_RULES_NOTE}); then the wake note, a snapshot of "
          "what memory holds about this folder.")
# With no rules note (a new install): the header mustn't promise rules that aren't there.
HEADER_NO_RULES = ("From memory-layer, Claude's own long-term memory, kept locally: the wake note, a snapshot of "
                   f"what memory holds about this folder. (No rules for every session yet: a note {WAKE_RULES_NOTE}, "
                   "made with `notes_edit`, comes first in every session's wake.)")

START_HERE_HEAD = ("From memory-layer: this project's start-here note, `{path}` (rev {rev}, last changed {updated}), "
                   "as it stood when this session opened. It changes at wrap-up: `notes_read` it again for the rev "
                   "before `notes_edit`.")
START_HERE_TAIL = "\n…cut to fit; `notes_read` has the rest.\n"


def start_here(payload: dict, via: str = "service", count: bool = True) -> str:
    """The second SessionStart hook's whole answer: the start-here note of the project the session opens in,
    counted as a use; '' if there is none. The project is the nearest folder up, or a git worktree's main
    checkout, with a `<name>/start-here.md` note, any case (memory.project_folders). `count=False`: the
    service may already have counted this start (the client gave up waiting), so only send and log it."""
    folder = payload.get("cwd") or ""
    names = memory.project_folders(folder)
    if not names:
        return ""
    paths = [f"{n.lower()}/start-here.md" for n in names]
    con = None
    try:
        con, writable = memory.connect(), True
        con.execute(f"PRAGMA busy_timeout={WAKE_LOCK_WAIT_MS}")
    except Exception:  # the store locked or unwritable: read the note stores directly, uncounted
        if con is not None:
            con.close()
        r, writable = _start_here_read_only(paths), False
    if writable:
        try:
            r = _nearest(con.execute(f"SELECT * FROM notes WHERE lower(path) IN ({','.join('?' * len(paths))}) "
                                     "AND removed IS NULL", paths).fetchall(), paths)
            if r is not None and count:
                try:
                    notes.use(con, r["id"], "wake")
                except Exception:  # a locked store: send the note anyway, uncounted
                    count = False
        finally:
            con.close()
    if r is None:
        return ""
    body = notes._without_front_matter(r["body"]).strip()
    text = (START_HERE_HEAD.format(path=r["path"], rev=r["rev"], updated=(r["updated"] or "")[:10]) + "\n"
            + memory.CHECK_FIRST + "\n\n" + body + "\n")
    cut = len(text) > WAKE_MAX_CHARS
    if cut:
        text = text[:WAKE_MAX_CHARS - len(START_HERE_TAIL)].rsplit("\n", 1)[0] + START_HERE_TAIL
    _log(via=via, part="start-here", session_id=payload.get("session_id") or "", folder=folder,
         source=payload.get("source", ""), note=r["path"], rev=r["rev"], chars=len(text), trimmed="cut" if cut else "",
         counted=bool(writable and count))
    return hook_json(text)


def _nearest(rows, paths: list[str]):
    """Of the start-here notes found, the one for the nearest project folder."""
    return min(rows, key=lambda r: paths.index(r["path"].lower()), default=None)


def _start_here_read_only(paths: list[str]):
    """The start-here note read from each note store on its own, read-only: connect_read_only has no note views."""
    rows = []
    for space in memory.NOTE_SPACES:
        try:
            ro = memory.connect_read_only(data_root.store(space, DATA_DIR))
        except Exception:  # noqa: BLE001
            continue
        try:
            rows += ro.execute(f"SELECT * FROM notes WHERE lower(path) IN ({','.join('?' * len(paths))}) "
                               "AND removed IS NULL", paths).fetchall()
        except Exception:  # noqa: BLE001 - a store without notes yet
            pass
        finally:
            ro.close()
    return _nearest(rows, paths)


def respond(payload: dict, via: str = "service") -> str:
    """The SessionStart hook's whole answer: the JSON Claude Code reads from stdout."""
    started = time.perf_counter()
    folder, sid = payload.get("cwd") or "", payload.get("session_id") or ""
    try:
        con, claim = memory.connect(), True
        con.execute(f"PRAGMA busy_timeout={WAKE_LOCK_WAIT_MS}")  # under the hook's 10 s, the client's 6 s
    except Exception:  # the store locked or unwritable: show it without claiming
        con, claim = memory.connect_read_only(), False
    try:
        last = memory.last_moment_in(con, folder)
        handover = memory.find_handover(con, folder, sid, last=last)
        if handover is not None and claim and sid and not memory.claim_handover(con, handover["id"], sid):
            handover = None  # another session opened at the same moment got it
        text, trimmed = fit(_rules(con), lambda compact: memory.session_wake_text(
            con, folder, last=last, handover=handover, compact=compact))
    finally:
        con.close()
    _log(via=via, session_id=sid, folder=folder, source=payload.get("source", ""), can_claim=claim,
         handover=handover["id"][:memory.SHORT_ID] if handover is not None else "",
         chars=len(text), trimmed=trimmed, ms=round((time.perf_counter() - started) * 1000))
    return hook_json(text)


def fit(rules: str, note) -> tuple[str, str]:
    """HEADER, the rules and the note, under WAKE_MAX_CHARS: the full note if it fits, else the compact one
    (`note(compact)`), else that cut at a line. Returns (text, what was trimmed: '', 'compact' or 'cut')."""
    problems = settings.problems()  # a broken settings.toml shows in every session until it is fixed
    head = ((HEADER if rules else HEADER_NO_RULES) + "\n\n" + ("\n".join(problems) + "\n\n" if problems else "")
            + (rules + "\n\n" if rules else ""))
    text = head + note(False)
    if len(text) <= WAKE_MAX_CHARS:
        return text, ""
    text = head + note(True)
    if len(text) <= WAKE_MAX_CHARS:
        return text, "compact"
    tail = "\n…cut to fit; `moments` and `threads` have the rest.\n"
    return text[:WAKE_MAX_CHARS - len(tail)].rsplit("\n", 1)[0] + tail, "cut"


def _rules(con) -> str:
    """The rules note's text, saved as the last good copy. When the note can't be read (a read-only store, used
    while another process holds the lock, has no note views), the last good copy instead; '' if neither."""
    try:
        from memory_layer import notes
        r = notes.get(con, WAKE_RULES_NOTE)
        text = "" if r is None or r["removed"] else notes._without_front_matter(r["body"]).strip()
    except Exception:  # noqa: BLE001
        try:
            return RULES_COPY.read_text(encoding="utf-8").strip()
        except OSError:
            return ""
    if text:
        _save_copy(text + "\n")
    return text


def _save_copy(text: str) -> None:
    """RULES_COPY, rewritten only when the rules changed (whole: written aside, then swapped in)."""
    try:
        if RULES_COPY.exists() and RULES_COPY.read_text(encoding="utf-8") == text:
            return
        tmp = RULES_COPY.with_name(f"rules.{time.time_ns()}.tmp")
        try:
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(RULES_COPY)
        finally:
            tmp.unlink(missing_ok=True)
    except OSError:
        pass


def _log(**entry) -> None:
    try:
        with open(WAKE_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": memory.now(), **entry}, ensure_ascii=False) + "\n")
    except OSError:
        pass
