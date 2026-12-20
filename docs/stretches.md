# Stretches: capture without session ends

Sessions rarely end: one left open sends no end signal. So capture works in **stretches**: runs of a
session with no quiet gap as long as the stretch gap.

- Each closed stretch that nobody wrapped up gets its own dated moment, and its facts.
- Ingest writes them (`memory_layer/ingest.py`).
- The day worker runs ingest every 10 minutes. The night run runs it as a catch-up.

## The rules

### 1. A stretch closes on time alone

- It closes after no activity for the stretch gap. Activity is a message, a reply, a tool call or its
  result.
- Not at midnight, not at a compaction.
- A SessionEnd only ends the wait early.

### 2. The stretch gap is a plain setting

- 30 minutes by default, 20 to 120.
- Under 20 a cut can land inside the assistant's own long tool run.
- Nothing tunes it on its own.

Setting: `capture.stretch_gap`. More: [settings.md](settings.md). Code: `config.STRETCH_GAP_MINUTES`.

### 3. One dated moment per stretch, never rewritten

- It is filed under the session id and the stretch's start, so what it says stays true as of its date.
- Search, `moments` by date and the wake note see each stretch on its own.
- One moment rewritten as a session grows would blur it and turn what was true at the time into something
  false.

### 4. Every stretch gets a moment, however short

- A short later stretch is often where open work was finished: "push it", "deploy", "undo that". Its moment
  is what updates the start-here Open list and the next session's hand-over.
- Under a 4,000-character cut, 9 such stretches in two weeks made no moment; 5 of them changed a status, and
  3 of those reached no note or hand-over (the other 2 only because the session saved them by hand).
- A stretch of one or two turns starts at the weakest tier (`detail`), so a "thanks" fades fast.

### 5. Ingest never reads a wrapped-up part again

- A wrap-up covers everything since the last wrap-up, and ingest never reads that part again.
- Turns after the wrap-up start a new stretch.

More: below, "A wrap-up covers".

### 6. The wake note shows the latest stretch's moment

It never says a session is still open: that can't be known.

### 7. The night's ingest is only a catch-up

- It is for what the worker didn't get to.
- It never decides that a session is over.

### 8. A stretch's facts are written by the same call as its moment

- They are saved at once as one change per stretch, undoable ([changes.md](changes.md)).
- Each is dated by the stretch's start (`as_of`), not by when ingest read it.

### 9. A stretch's Open-list edits come from the same call

- For a project with a start-here note, the call also returns edits to the note's Open list.
- They are applied at once as one revision and one change, undoable ([changes.md](changes.md)).

## How it is built

### Finding stretches

- Each turn records the time of its last record, tool calls and results included. So a long tool run isn't
  a break.
- `stretch_starts(session, gap)` gives the turns that begin a stretch: the first, and each that starts
  `gap` minutes or more after the previous turn's last record.

Code: `transcript.py`.

### What ingest reads

For each copy in `memory/transcripts/`:

**Unchanged copies.**

- A copy unchanged since it was last read is skipped without parsing, once its last change is at least the
  gap older than that read.
- A copy read within the gap after a change is read again on a later run. So a stretch that closes on time
  alone is seen.

**The unread part.**

- It starts after the session's last successful wrap-up and after the bookmark in the `sessions` table
  (`dialogue_chars`: how much dialogue was read).
- It is cut into stretches (`stretches_from`).
- A part that starts mid-stretch counts as a stretch of its own.

**The last stretch.**

- It waits while the copy changed within the gap, unless the copy ends with an `ended` record.
- Earlier closed stretches of a session still going are done meanwhile.

Code: `ingest.py`.

### Writing a stretch

One model call writes the moment and the facts:

```python
summarize(part, facts=True, earlier=<title of the session's moment before it>, project=, has_notes=)
```

**The writer:**

- the model that had the session, the one that wrote most of its replies;
- `thinker.claude_model` when the transcript names none;
- `--model` overrides it.

With `--thinker local` the local model writes the moment and no facts.

**The steps:**

1. The moment is stored with `upsert_moment(by_stretch=True)`: origin `ingest`, tier `normal`, or `detail`
   for a stretch of one or two turns.
2. The facts are checked and saved (`stretch_facts.run_one`).
3. Only then is the bookmark moved.

A stretch whose facts failed is done again, in place, on the next run.

### The store

- The unique index `one_moment_per_stretch` is on (session id, `details.started`) for live moments.
- `upsert_moment(by_stretch=True)` replaces only the moment of the stretch that started exactly at
  `started`.

| Call | Gives |
|---|---|
| `get_moment(con, sid)` | the session's latest moment |
| with `at=` | the one of the stretch that started then |
| with `before=` | the latest from an earlier stretch |

Code: `memory.py`.

### One ingest at a time

The lock is `system/ingest.lock`.

- The worker skips its run if another holds the lock.
- The night's ingest waits up to 30 minutes for a worker's run to finish.

### When something fails

After a failed summary, fact save or read, one tiny call checks whether the model and Ollama answer at all.

- **If they don't,** ingest stops and the rest waits for the next run.
- **If they do,** the failure is that session's:
  - It is counted in `ingest_failures`.
  - It waits 20 hours (`INGEST_RETRY_HOURS`) before its next try, so the worker's 10-minute runs don't use
    up its tries in half an hour.
  - After 3 failed tries (`INGEST_MAX_TRIES`), about three days, it is skipped quietly until its copy
    changes.

### What ingest prints

One line per stretch:

| Line | Means |
|---|---|
| `NEW` | a session's first moment |
| `NEXT` | a later stretch's moment |
| `WAIT` | the last stretch is still going |
| `FAIL`, `GAVE UP` | this session failed (tried again in 20 hours); given up after 3 tries |
| `STOP` | the model or Ollama can't be reached; nothing more this run |
| `BUSY` | another ingest holds the lock |

The worker's journal leaves out `WAIT`, which a session still going would print every 10 minutes
(`worker.SHOWN`).

### By hand

```bash
python -m memory_layer.ingest
```

| Option | What it does |
|---|---|
| `--dry-run` | Lists, changes nothing. |
| `--only <id prefix>` | Takes the sessions whose id starts with the prefix. |
| `--force` | Drops the bookmark and reads again from the last wrap-up, without waiting for the gap. |
| `--thinker local` | Uses the local model. |
| `--model <model>` | Names the model that writes. |

## A wrap-up covers

A wrap-up's summary is the assistant's memory of the conversation: the whole session since the last
wrap-up, not one stretch. So its moment takes the place of the moments ingest wrote for that span.

### Where the span starts

- `server._wrap_span` reads the service's copy.
- The span starts at the first turn after the session's last successful wrap-up that a break followed, or
  at the session's first turn.
- The moment is filed there, where ingest's first stretch after a wrap-up also starts.
- A wrap-up with no break after it starts no span. So wrapping up again in the same run takes the place of
  the first wrap-up's moment.

### What it takes over

- `upsert_moment(by_stretch=True, keep_old=True)` supersedes the moment already at that start.
- `memory.cover_stretches` supersedes the live ingest moments of later stretches.
- Each stays, superseded by the wrap-up's moment and linked (`rewrites`).
- A wrap-up's, a rewrite's or an edited moment is never updated in place.

### Strength and date

The wrap-up's moment takes:

- the strength, last use, half-life and creation date of the moment it replaces at the span's start;
- tier `key`.

### Facts

- Facts the stretches already saved stay.
- A wrap-up fact at 0.80 or more like one of them strengthens it instead of adding a copy. That is the
  same session rewording itself.
- So does one at 0.92 or more like any live fact.

Code: `SAME_SESSION_DUPLICATE_SIMILARITY`; `memory.from_stretch_of`, inside `add_or_reinforce`.

### Without a copy

Without a copy (the service has no lines of the session yet), the wrap-up takes the place of the session's
latest moment:

- an ingest moment is updated in place;
- any other is kept, superseded and linked.

### The reply

- The reply says how many stretch moments it covered.
- A wrapped-up session spanning days is one moment.

## Where to look

| Part | Code |
|---|---|
| Finding stretches | `memory_layer/transcript.py` (`Turn.last`, `stretch_starts`) |
| Ingest and writing | `memory_layer/ingest.py`, `summarize.py`, `stretch_facts.py`, `worker.py` |
| The store | `memory_layer/memory.py`: `upsert_moment`, `get_moment`, `cover_stretches`, `STRETCH_START` |
| The wrap-up | `memory_layer/server.py`: `_wrap_span`, `wrap_up` |

Tests: `scripts/session_test.py` (several stretches, a small tail with its own moment, a wrap-up mid-session),
`transcript_test.py`, `stretch_facts_test.py`, `one_step_test.py`.
