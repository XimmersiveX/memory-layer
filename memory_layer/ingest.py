"""Turn archived Code-tab transcripts into moments, one per stretch (docs/stretches.md).

A stretch is a run of a session with no break of STRETCH_GAP_MINUTES (the `capture.stretch_gap` setting) or
more; a wrap-up also closes one. For each archived session, the part not read yet (after its last wrap-up and
after the bookmark in the `sessions` table) is cut into stretches, and each closed one:
  1. is summarized on its own (summarize.py) by the model that had the session, with the title of the
     session's moment so far as context: Claude via `claude -p`, or the local model with --thinker local
  2. is stored as its own dated moment (memory.upsert_moment, by_stretch): earlier stretches keep theirs,
     nothing is rewritten as the session grows
  3. gets its facts: the same call writes them, each with a quote, under the rule for what belongs in
     memory (told whether the project keeps its own notes); they are checked and saved at once, one change per
     stretch, logged and undoable (memory_layer/stretch_facts.py, docs/changes.md). If saving them fails, the
     stretch isn't marked read and counts as a failure, tried again a day later (below).
A later stretch with less than MIN_STRETCH_CHARS characters of dialogue ("thanks", "one more thing") makes no
moment of its own (TAIL): the transcript keeps it. The session's last stretch waits while the copy changed in
the last STRETCH_GAP_MINUTES (WAIT), unless the copy ends with a SessionEnd; earlier closed stretches of a
session still going are done meanwhile.

What a wrap-up covered (its moment, written by Claude with the whole conversation in view) is never read
again. Ingest moments start at INGEST_TIER, a stretch of one or two turns at SHORT_SESSION_TIER (wrap-up
moments stay 'key'). Each session is one file, `<session id>.jsonl`, the service's copy (/turns).

Each summary is written by the model that had the
session (the one that wrote most of its replies, from the transcript), in the conversation style
(config.SUMMARY_STYLE), and the moment records that model (model_from 'thinker'). With --thinker local
the local model writes it and is recorded instead. --model overrides the session's model, e.g. for an
old session whose model claude -p no longer offers.

When a session fails (its summary, saving its facts, or reading its file), one tiny call checks whether the
thinker and Ollama answer at all. If they don't, ingest stops there, counts nothing, and the rest waits for
the next run. If they do, the failure is the session's own: it is skipped (FAIL) and counted in the
ingest_failures table and waits INGEST_RETRY_HOURS before its next try, so the 10-minute worker doesn't spend
its tries in half an hour; after INGEST_MAX_TRIES tries (about as many days) it is given up (GAVE UP) and
skipped quietly until its transcript file changes. One session can no longer stop every night (docs/daily-use.md, "The night").
One ingest at a time (night.INGEST_LOCK): the day worker (memory_layer/worker.py, every 10 minutes) skips if
one is going; the night's waits.

Safe to re-run. Run:
  ~/.local/share/memory-layer/venv/bin/python -m memory_layer.ingest            # process what's new
  ~/.local/share/memory-layer/venv/bin/python -m memory_layer.ingest --dry-run  # show what would be processed
  ~/.local/share/memory-layer/venv/bin/python -m memory_layer.ingest --only <session-id-prefix>
"""

import argparse
import logging
import sys
import time
from pathlib import Path

from memory_layer import data_root, memory, notes, open_edits, thinker, turns
from memory_layer.config import (CLAUDE_MODEL, DATA_DIR, INGEST_MAX_TRIES, INGEST_RETRY_HOURS, INGEST_TIER, LLM_MODEL,
                                  SHORT_SESSION_TIER, SHORT_SESSION_TURNS, STRETCH_GAP_MINUTES, THINKER)
from memory_layer.config import INGEST_LOCK_STALE_HOURS, MIN_STRETCH_CHARS
from memory_layer.summarize import summarize
from memory_layer.thinker import ThinkerError
from memory_layer.transcript import Session, load, stretch_starts, to_text

ARCHIVE = data_root.transcripts(DATA_DIR)


def mark(con, sid: str, chars: int) -> None:
    """The session is processed up to `chars` characters of dialogue (committed with the caller's changes)."""
    con.execute("INSERT OR REPLACE INTO sessions VALUES (?,?,?)", (sid, chars, memory.now()))
    con.commit()


def file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return -1


def file_mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return -1


def tries(con, sid: str, size: int) -> int:
    """Tries (about a day apart) this session has failed. A file that changed since starts over."""
    row = con.execute("SELECT tries, size FROM ingest_failures WHERE session_id=?", (sid,)).fetchone()
    if row and row["size"] != size:
        con.execute("DELETE FROM ingest_failures WHERE session_id=?", (sid,))
        con.commit()
        return 0
    return row["tries"] if row else 0


def failed_lately(con, sid: str, size: int, at: float | None = None) -> bool:
    """True if this session failed less than INGEST_RETRY_HOURS ago (same file): it waits, so a try is a day,
    not one of the worker's 10-minute runs."""
    row = con.execute("SELECT size, at FROM ingest_failures WHERE session_id=?", (sid,)).fetchone()
    return bool(row and row["size"] == size
                and (at or time.time()) - memory._parse(row["at"]).timestamp() < INGEST_RETRY_HOURS * 3600)


def count_failure(con, sid: str, why: str, size: int) -> int:
    n = tries(con, sid, size) + 1
    con.execute("INSERT OR REPLACE INTO ingest_failures VALUES (?,?,?,?,?)", (sid, n, why[:300], size, memory.now()))
    con.commit()
    return n


def thinker_answers(backend: str) -> bool:
    """One tiny call to the thinker (default model) and one embedding: is either down for every session?"""
    try:
        thinker.ask("Answer with JSON only.", 'Reply {"ok": true}.', {"type": "object", "properties": {
            "ok": {"type": "boolean"}}, "required": ["ok"]}, backend=backend, purpose="ingest check")
        memory.embed("check")
        return True
    except Exception:  # noqa: BLE001
        return False


def archived(prefix: str = "") -> dict[str, Path]:
    """Session id -> the service's copy of it (memory/transcripts/<id>.jsonl, written through /turns), for
    sessions whose id starts with `prefix`. One file per session id, wherever the session ran."""
    return {f.stem: f for f in ARCHIVE.glob(f"{prefix}*.jsonl")}


def archived_sessions() -> list[Path]:
    """One file per session, oldest first."""
    return sorted(archived().values(), key=lambda p: p.stat().st_mtime)


def still_open(path: Path, at: float | None = None) -> bool:
    """True if the session's last stretch is probably still going: its copy changed in the last STRETCH_GAP_MINUTES and
    its last record isn't a SessionEnd (a session resumed after one is open again)."""
    recent = ((at or time.time()) - path.stat().st_mtime) < STRETCH_GAP_MINUTES * 60
    return recent and not turns.ended(path)  # the tail is read only for a copy changed in the window


def starting_tier(sess) -> str:
    """Ingest moments start weaker than wrap-up moments; one- or two-turn sessions weakest."""
    return SHORT_SESSION_TIER if len(sess.turns) <= SHORT_SESSION_TURNS else INGEST_TIER


def _dialogue(sess, turns) -> str:
    return to_text(type(sess)(sess.session_id, sess.project, turns=turns))


def last_wrap_up_turn(sess) -> int | None:
    """The index of the turn with the session's last successful wrap_up, or None. A call that failed
    (Ollama down, an error) saved no moment and doesn't count."""
    return max((i for i, t in enumerate(sess.turns) if t.wrapped_up), default=None)


def read_through(sess, end: int) -> int:
    """The bookmark for a session read up to turn `end` (turn_at's inverse)."""
    return len(_dialogue(sess, sess.turns[:end]))


def stretches_from(sess, start: int) -> list[tuple[int, int]]:
    """The session's turns from `start` on, cut into stretches (docs/stretches.md): [(first, end)]. A part that
    starts mid-stretch (after a wrap-up or what was read before) counts as a stretch of its own."""
    bounds = [start] + [i for i in stretch_starts(sess, STRETCH_GAP_MINUTES) if i > start] + [len(sess.turns)]
    return [(a, b) for a, b in zip(bounds, bounds[1:]) if a < b]


def stretch_part(sess, a: int, b: int) -> Session:
    """Turns a..b of a session as a session of their own, dated by its first and last record."""
    first, last = sess.turns[a], sess.turns[b - 1]
    return Session(sess.session_id, sess.project, title=sess.title, cwd=sess.cwd,
                   started=first.timestamp or sess.started, ended=last.last or last.timestamp or sess.ended,
                   turns=sess.turns[a:b], models=sess.models)


def turn_at(sess, chars: int) -> int:
    """The first turn after the first `chars` characters of dialogue (to_text): where a bookmark points."""
    total = 0
    for i, t in enumerate(sess.turns):
        block = _dialogue(sess, [t])
        if not block:
            continue
        if total >= chars:
            return i
        total += len(block) + 2
    return len(sess.turns)


def writer_for(sess, thinker: str, override: str | None = None) -> str:
    """The model that writes this session's moment: the local model, or else the override, the
    session's own model, or CLAUDE_MODEL when the transcript names none."""
    if thinker == "local":
        return LLM_MODEL
    return override or sess.main_model() or CLAUDE_MODEL


def session_project(con, sess) -> tuple[str, bool]:
    """The session's project and whether it keeps its own notes: then nothing about it goes in memory
    (summarize.facts_prompt). Notes name a project by its folder; a session in a subfolder or a git worktree
    belongs to the nearest folder up (or the worktree's main checkout) that has notes. With none, the
    session's own folder name."""
    if not sess.cwd:
        return "", False
    with_notes = {r[0] for r in con.execute("SELECT DISTINCT project FROM notes WHERE removed IS NULL")}
    for name in memory.project_folders(sess.cwd):
        if name in with_notes:
            return name, True
    return Path(sess.cwd).name, False


def stretch_facts_line(con, sess, facts, mid, writer) -> tuple[bool, str]:
    """A stretch's facts, for what no wrap-up covered (memory_layer/stretch_facts.py): check the facts the summary
    call wrote and save them at once, logged and undoable. Never stops ingest. Returns (ok, line): not ok
    means it failed and the session is tried again a day later, as a failure (the facts exist only in this
    call's answer). One change per stretch: `sess` is the stretch the facts come from, `mid` its moment; a
    saved change for that moment already means it was done."""
    from memory_layer import stretch_facts
    if con.execute("SELECT 1 FROM review WHERE kind='keep_pass' AND status != 'failed' AND json_extract(payload, '$.moment')=?",
                   (mid,)).fetchone():
        return True, "facts: already done for this part"
    try:
        r = stretch_facts.run_one(con, sess, facts, mid, model=writer)
    except Exception as e:  # noqa: BLE001
        return False, f"facts failed: {e}"
    why = "; ".join(d["why"][:60] for d in r["dropped"])
    got = f"{len(r['kept'])} saved (undoable in `review`)" if r["saved"] else "nothing to keep"
    return True, f"facts: {got}" + (f", {len(r['dropped'])} dropped ({why})" if r["dropped"] else "")


def open_edits_line(con, project, edits, sid, writer, mid) -> str:
    """The stretch's edits to its project's start-here Open list (memory_layer/open_edits.py), applied at once,
    logged and undoable. Never stops ingest: the moment and facts are saved by then, and a stretch's edits are
    worth less than reading the next one (a later wrap-up or stretch sees the note again)."""
    try:
        r = open_edits.save(con, project, edits, session_id=sid, model=writer, moment_id=mid)
    except Exception as e:  # noqa: BLE001  the note moved meanwhile, Ollama down for its embedding, ...
        return f"open edits failed: {type(e).__name__}: {e}"
    skipped = f", {len(r['skipped'])} skipped" if r["skipped"] else ""
    return (f"open list: {len(r['made'])} edit(s), rev {r['rev']} (undoable in `review`){skipped}" if r["made"]
            else f"open list: nothing changed{skipped}")


BUSY = 2  # main's return when another ingest holds the lock (the worker treats it as normal, the night as stopped)


def main(argv=None, wait_s: float = 60) -> int:
    """One ingest at a time (night.INGEST_LOCK): the day worker passes wait_s=0 and skips if one is going."""
    from memory_layer import night
    with night.lock(night.INGEST_LOCK, wait_s, stale_hours=INGEST_LOCK_STALE_HOURS) as got:
        if not got:
            print("BUSY another ingest is going; this one is skipped.")
            return BUSY
        return _main(argv)


def _main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="list what would be processed, change nothing")
    ap.add_argument("--only", help="process only sessions whose id starts with this")
    ap.add_argument("--force", action="store_true", help="reprocess even if unchanged")
    ap.add_argument("--thinker", choices=("claude", "local"), default=THINKER,
                    help=f"who writes the summaries (default from config: {THINKER})")
    ap.add_argument("--model", help="Claude model to write every summary, instead of each session's own")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)

    con = memory.connect()
    done = skipped = 0

    def failed(sid, label, why, size) -> bool:
        """Count a session's failure, unless the thinker or Ollama is down for everyone. False: stop."""
        if not thinker_answers(args.thinker):
            print(f"STOP {label}: {why}")
            print(f"{done} processed before stopping; the rest waits for the next run.")
            return False
        n = count_failure(con, sid, why, size)
        print(f"GAVE UP {label}: failed on {n} tries, a day apart ({why})" if n >= INGEST_MAX_TRIES
              else f"FAIL {label}: {why} (try {n} of {INGEST_MAX_TRIES}; next in {INGEST_RETRY_HOURS} h)")
        return True

    for path in archived_sessions():
        sid = path.stem
        if args.only and not sid.startswith(args.only):
            continue
        size = file_size(path)
        prev = con.execute("SELECT dialogue_chars, processed_at FROM sessions WHERE session_id=?", (sid,)).fetchone()
        if (prev and not args.force and 0 <= file_mtime(path)
                and file_mtime(path) + STRETCH_GAP_MINUTES * 60 <= memory._parse(prev["processed_at"]).timestamp()):
            # unchanged since it was last read, and its last stretch had closed by then: not even parsed (the worker
            # runs every 10 min). Read in the gap after a change, it is read again: that stretch closes on time alone.
            skipped += 1
            continue
        if tries(con, sid, size) >= INGEST_MAX_TRIES and not args.force:
            skipped += 1  # given up: quiet until the file changes
            continue
        if failed_lately(con, sid, size) and not args.force:
            skipped += 1  # failed less than a day ago: waits, so a try is a day
            continue
        try:
            sess = load(path)
        except Exception as e:  # noqa: BLE001  an unreadable file is this session's problem, not the night's
            if args.dry_run:
                print(f"FAIL {sid[:8]}: can't read the transcript: {type(e).__name__}: {e}")
            elif not failed(sid, sid[:8], f"can't read the transcript: {type(e).__name__}: {e}", size):
                return 1
            continue
        # Where the unread part starts: after the last wrap-up (its moment covers what came before, under this
        # session's id or an old wrap-<time> one) and after what ingest read before (--force: from the wrap-up).
        wrap = last_wrap_up_turn(sess)
        start = max((wrap + 1) if wrap is not None else 0,
                    turn_at(sess, prev["dialogue_chars"]) if prev and not args.force else 0)
        segments = stretches_from(sess, start)
        going = still_open(path) and not args.force
        if going and segments:
            segments.pop()  # the last stretch is still going: it waits until it has been quiet STRETCH_GAP_MINUTES
        writer = writer_for(sess, args.thinker, args.model)
        project, has_notes = session_project(con, sess)
        for a, b in segments:
            part = stretch_part(sess, a, b)
            ptext = to_text(part)
            label = (f"{sid[:8]} {sess.project} (turns {a + 1}-{b} of {len(sess.turns)}, {len(ptext):,} chars, "
                     f"by {writer})")
            # The session's moment from before this stretch (one of this stretch itself is one whose facts
            # failed: it is done again, in place).
            earlier = memory.get_moment(con, sid, before=part.started)
            if earlier is not None and len(ptext) < MIN_STRETCH_CHARS and not args.force:
                print(f"TAIL {label}: no moment of its own")  # "thanks", "one more thing": the transcript keeps it
                if not args.dry_run:
                    mark(con, sid, read_through(sess, b))
                skipped += 1
                continue
            verb = "NEXT" if earlier is not None else "NEW "
            if args.dry_run:
                print(f"{verb} {label}")
                continue
            t = time.perf_counter()
            try:
                # One call writes the moment, its facts and, for a project with a start-here note, its Open-list
                # edits (one read, one call).
                start_here = (notes.get(con, open_edits.path_for(project)) if has_notes and args.thinker == "claude"
                              else None)
                s = summarize(part, backend=args.thinker, model=None if args.thinker == "local" else writer,
                              facts=True, earlier=earlier["title"] if earlier is not None else "",
                              project=project, has_notes=has_notes,
                              start_here=start_here["body"] if start_here and not start_here["removed"] else "")
                mid = memory.upsert_moment(
                    con, sid, title=s["title"] or sess.title or "Untitled session", summary=s["summary"],
                    decisions=s["decisions"], open_items=s["open_items"], keep=s["keep"], source="code",
                    project=sess.project, cwd=sess.cwd, started=part.started, ended=part.ended, origin="ingest",
                    tier=starting_tier(part), model=writer, model_from="thinker", by_stretch=True,
                    reason="summarized by ingest")
                con.commit()
                done += 1
                print(f"{verb} {label} -> '{s['title']}' [{time.perf_counter() - t:.0f}s]")
                why = ""
                if "facts" in s:
                    ok, line = stretch_facts_line(con, part, s["facts"], mid, writer)
                    print("     " + line)
                    why = "" if ok else line  # marked only once its facts are saved, so a failed one is tried again
                if s.get("open_edits") and not why:
                    print("     " + open_edits_line(con, project, s["open_edits"], sid, writer, mid))
            except Exception as e:  # noqa: BLE001  ThinkerError, or anything else about this one session
                why = str(e) if isinstance(e, ThinkerError) else f"{type(e).__name__}: {e}"
            if why:
                if not failed(sid, label, why, size):
                    return 1
                break
            con.execute("DELETE FROM ingest_failures WHERE session_id=?", (sid,))
            mark(con, sid, read_through(sess, b))
        else:
            if not segments:
                if going:
                    print(f"WAIT {sid[:8]} (changed in the last {STRETCH_GAP_MINUTES} min, its stretch still going; "
                          "--force to summarize now)")
                elif not args.dry_run:
                    mark(con, sid, read_through(sess, len(sess.turns)))  # nothing unread (a wrap-up covered it)
                skipped += 1

    if not args.dry_run:
        memory.write_wake(con)  # the wake note every Code session loads (memory.WAKE_PATH)
        print(f"\n{done} processed, {skipped} unchanged.")
    return 0

if __name__ == "__main__":
    sys.exit(main())
