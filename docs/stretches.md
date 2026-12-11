# Stretches: capture without session ends

Sessions rarely end: a Desktop session left open sends nothing. So capture works in **stretches**, runs of
a session with no quiet gap longer than the stretch gap, and each stretch gets its own dated moment.

## 1. The rules

1. **A stretch closes on time alone:** no activity (a message, a reply, a tool call) for the **stretch
   gap**. Not on midnight, a compaction or a SessionEnd. A SessionEnd is only a hint that ends the wait
   early.
2. **The stretch gap is a plain setting,** `capture.stretch_gap`, default 30 minutes (20–120), read as
   `config.STRETCH_GAP_MINUTES`. It isn't learned: the number hardly matters, and learning it needed guards
   (`docs/settings.md`, "Step 3").
3. **One dated moment per stretch, never rewritten.** It is filed under the session id and the stretch's
   start, and linked to the session's earlier moments. "Tuesday 08:31–08:42: built the deck, checking
   15–26" stays true. Search, `moments` by date and the wake note see each stretch on its own. A single
   moment rewritten as a session grows blurs it and turns what was true at the time into something false.
4. **A small later stretch makes no moment of its own:** under `MIN_STRETCH_CHARS` (4,000 characters) of
   dialogue, it is marked read and left to the transcript (`passages` finds its words). The first stretch
   of a session always gets a moment, however short. Joining it to the previous moment would mean
   rewriting a moment, often a wrap-up's, for a "thanks".
5. **A wrap-up covers everything since the last wrap-up** (section 4, "A wrap-up covers"). Turns after it start a new stretch.
6. **The wake note** shows the latest stretch's moment. It doesn't say "in a session still open": whether a
   session is still open can't be known, so the line would guess.
7. **The night's ingest step is only a catch-up** (the worker missed it, the machine was asleep). It never
   decides that a session is over.
8. **Keep-pass facts per stretch:** the stretch's own call writes them under the rule for what belongs in
   memory, and they are saved at once as one change per stretch's moment, undoable (`docs/changes.md`).

## 2. Why these numbers

A replay over a month of sessions (315 sessions, 5,635 typed messages). The gap between typed messages:
84.6% under 5 minutes, 95.1% under 16, 97.9% under 30, 99.0% under 60 (p95 15.8 min, p98 32.0, p99 60.5).

| Gap | Stretches | Tiny (≤1 typed msg) | Cut while Claude was working | Over midnight | Sessions with 2+ stretches |
|---|---|---|---|---|---|
| 10 | 615 | 22.4% | 9 | 5 | 132 |
| 15 | 512 | 18.2% | 2 | 5 | 103 |
| 20 | 459 | 16.1% | 0 | 5 | 85 |
| 30 | 398 | 14.3% | 0 | 5 | 56 |
| 45 | 374 | 12.8% | 0 | 5 | 42 |
| 60 | 354 | 11.9% | 0 | 6 | 29 |
| 120 | 334 | 10.2% | 0 | 6 | 15 |

- **Under 20 minutes, cuts land in Claude's own work** (a long build or test run with no record for that
  long). 20 minutes is the floor.
- **Midnight hardly matters:** 5–7 stretches in a month cross it. Dropping it makes the rule purely time,
  the same for a night owl and a day worker.
- **Stretches add few moments:** at 30 minutes, 398 against 315 sessions, about 2.6 more a day. A busy
  day's count comes from the number of sessions.
- **Half the later stretches are tiny:** 41–47% at every gap have two typed messages or fewer. Coming back
  to say "thanks" or "one more thing" shouldn't make a moment (rule 4).
- **Compactions aren't a boundary:** the converted copies don't mark one, and it doesn't change what is
  read (the file keeps the lines from before it).

## 3. How it is built

- **`transcript.py`:** each turn records its `last` record's time (tool calls and results included), so a
  long tool run isn't a break; `stretch_starts(session, gap)` gives the turns that begin a stretch.
- **The store:** the index `one_moment_per_stretch` (session id, `details.started`). `get_moment(con, sid)`
  gives the session's latest, `at=` the moment of the stretch that started then, `before=` the latest from
  an earlier stretch (`memory.STRETCH_START` is the key); `upsert_moment(..., by_stretch=True)` replaces only
  the moment of the stretch that started exactly at `started`.
- **Ingest:** the unread part (after the last wrap-up and the bookmark) is cut into stretches. Each closed
  one is summarized alone (`summarize(earlier=<the moment before it>)`, as context) into its own moment with
  its keep pass (NEW / NEXT); a later one under `MIN_STRETCH_CHARS` is marked read (TAIL); a wrapped-up part
  is never read again (`--force` only drops the bookmark). The last stretch waits while the copy changed in
  the gap (WAIT); earlier closed stretches of a session still going are done meanwhile. A copy read within
  the gap after its last change is read again on the next run, so a stretch that closes on time alone is
  seen. The day worker's journal shows NEW, NEXT and TAIL (`worker.SHOWN`), not WAIT, which a session still
  going would print every 10 minutes.
- Tests: `scripts/session_test.py` (sessions with several stretches, a small tail, a wrap-up mid-session).
  The parser counts 386 stretches at 30 minutes on the replay's month against the replay's 398 (it drops
  harness-only records and compaction recaps).

## 4. A wrap-up covers

A wrap-up's summary is "your memory of this conversation": the whole session since the last wrap-up, not
one stretch. Filed under the current stretch only, a wrap-up after a break retold the moment ingest had
already written for the part before it (8 of 131 wrap-ups came after a 30-minute break).

- `server._wrap_span` reads the service's copy and files the moment at the first turn after the session's
  last successful wrap-up (its first turn if none), where ingest's first stretch after a wrap-up also
  starts. A wrap-up with no 30-minute break after it starts no span, so a wrap-up again in the same run
  replaces it. With no copy it replaces the session's latest moment. Read off the event loop.
- `upsert_moment(keep_old=True)` takes over that stretch's ingest moment, and `memory.cover_stretches` the
  later stretches' ones: each stays, superseded by the wrap-up and linked (`rewrites`); a wrap-up's,
  rewritten or edited moment is never touched.
- The wrap-up takes the first moment's strength and date. Facts the stretches already saved stay; a wrap-up
  fact at 0.80 or more like one of them (`SAME_SESSION_DUPLICATE_SIMILARITY`: the same session rewording
  itself; `memory.from_stretch_of`, in `add_or_reinforce`) strengthens it instead of adding a copy, as does one at 0.92 or more
  like any live fact. Those facts have origin `keep_pass`. The reply says how many
  moments it covered. A wrapped session spanning days is one moment.
- Its moment has the whole conversation in view, with `next_session` and Claude's keeps.
