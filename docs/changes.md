# Changes applied at once

Everything memory changes without the user is applied at once, logged and undoable.

- No second model call decides it.
- Nothing waits for the user.
- The rule for what to keep is in the call that writes.
- What gets undone is the check on that rule.

## What makes changes

| Where | Logged as | What it does |
|---|---|---|
| The stretch step: ingest, run by the day worker and as the night's catch-up ([stretches.md](stretches.md)) | `keep_pass` | Saves the facts the stretch's own summary call wrote, after the code checks. |
| The stretch step, for a project with a start-here note | `open_edits` | Adds, closes or changes items in the note's Open list, as the stretch's own summary call asked. |
| The night, repeats (`repeats.py`) | `repeat` | Links lessons read as one mistake made again, and opens a thread for a stronger fix. |
| The night, the finder (`finder.py`) | `merge` | Retires a resumed session's second moment behind the one that covers the whole conversation. |
| The night, still-true (`still_true.py`, [sorting.md](sorting.md)) | `sorted` | Rewrites a stale fact as dated history, or retires it behind the fact that settles it. |
| A session: `remember` or `wrap_up` with `replaces` | `replaced` | The old fact goes cold, linked to its correction. |
| A session: the `settings` tool ([settings.md](settings.md)) | `setting` | Changes one key in `settings.toml`. |

How each is recorded:

- The first three go through `memory.apply_now`. Each has a row in `review` (kind `keep_pass`, `repeat`,
  `merge`) and one in `changes` (action `approved`).
- The others write only a `changes` row, with that action.

## A stretch's facts

The stretch step is the one step that writes new facts on its own. So its quality comes from the writing
call.

Its changes are stored under the kind `keep_pass`, the name from when a separate pass wrote them.

### The rule is in the prompt

- The stretch call carries the `memory-keep` skill's "Does it belong in memory?" section.
- The section is read from the skill file, so sessions and the stretch step follow one rule.
- The call may write 0 to 6 facts, each with a quote copied from the conversation.

Code: `summarize.facts_prompt`.

### Code says what the model can't know

- The code says whether the session's project keeps its own notes. If it does, nothing about that project
  goes in memory.
- The project is the session's folder, or the nearest folder up that has notes. For a git worktree, its
  main checkout counts too. A Windows path is walked the same way.

Code: `ingest.session_project`, `memory.project_folders`.

### Code checks before saving

A fact is dropped when:

- its quote (2 words or more) isn't found in the transcript;
- a live fact already says it (0.92 or more);
- the session saved it itself (0.80 or more to any fact of that session, a replaced one too);
- it is past 6 facts (`REVIEW_MAX_FACTS`).

Code: `stretch_facts.check`.

### Saved as one change per stretch

- Each fact goes through `add_or_reinforce` with origin `keep_pass`.
- Each has the stretch's moment as its source, and the writing model recorded.
- All facts are embedded first, so a failure saves none.

Code: `stretch_facts.save`.

### Every stretch read is logged

The log is `system/stretch_facts.jsonl`. A line holds:

- each fact the call wrote, with its quote;
- whether it was kept or dropped, and why;
- whether the kept ones were saved.

A stretch with no facts is a line too. So the log counts stretches as well as drops.

### Only the `claude` backend writes facts

With the local model a stretch gets its moment and no facts.

### Why no second call

A second reader mostly caught what the writer was never told, at twice the cost. So the rule goes where
the facts are written.

## A stretch's Open-list edits

A stretch that closes with no wrap-up leaves its project's start-here note as it was. The next session gets
the open items in its hand-over, but on a replay the next wrap-up left about 1 in 4 of them out of the note.
So the stretch call keeps the Open list current itself.

### Same call, one more field

- For a project with a start-here note, the stretch call also sees the note as it stands and returns
  `open_edits`: `add`, `close` or `change`, each with `old` (a part of the item, word for word), `new` and `why`.
- The prompt asks only for the project's own work a later session needs to pick it up: no figures, no
  status the thing itself shows, no reminders for elsewhere. Usually 0 to 3 edits.
- A session too long for one call: only the last, combining call sees the note.

Code: `open_edits.PROMPT`, `summarize.summarize(start_here=)`.

### Code finds the item

- An edit touches one whole item of the `## Open` section: a bullet or numbered line and its indented lines.
  Nothing outside that section changes.
- `old` must match exactly one item. One that matches none or several is skipped, and so is an `add` the
  note already has, and anything once 5 are made (`MAX_EDITS`). A change to nothing is a close.
- A new item goes at the end of the list, with the list's own marker (the next number, or `- `).

Code: `open_edits.apply`.

### Saved as one revision and one change per stretch

- The note gets one revision, written by the session's model, with the session id.
- One `changes` row, action `open_edits`, in the same transaction as the revision; the note is embedded first,
  outside the write lock. A stretch read again makes no second one (its steps carry the moment id).
- Edits apply only after the stretch's facts are saved; a failure here never stops ingest.
- Every stretch with edits leaves a line in `system/open_edits.jsonl`: each edit made or skipped, and why.

Code: `open_edits.save`, `ingest.open_edits_line`.

### Replayed

On 20 unwrapped stretches, two runs: 11 edits each, 8 or 9 useful, 1 or 2 noise, none wrong; they kept 5 and 8
of the 12 items the next wrap-ups had dropped.

## How a change is applied

`apply_now(con, kind, action, why=, source=, model=, cites=)`:

1. **Checks the action against the store** (`_check_action`).
   - Short ids are made full, and every memory it names must still be live.
   - An action that no longer applies raises `ValueError` and records nothing. The finder and repeats skip
     it and go on.
2. **Never the same change twice** (`made_before`).
   - A `review` row for the same kind and action, in any status but `expired` or `failed`, means it was
     made, refused or undone. `apply_now` returns `None`.
   - A repeat is the same change when it links the same lessons, whatever the mistake is called that
     night.
3. **Records it and applies it.**
   - It writes a `review` row (status `approved`, note "applied at once by <source>").
   - It then runs the action itself through `_decide` and `_apply`, the same code that approves an open
     proposal.
4. **Logs the undo** in `changes`, with what it did, why, and the model that wrote it.
5. **A crash while applying** (Ollama down, the disk) marks the row `failed`, so a later try makes it.

### Limits per run

- The finder applies at most 5 merges (`FINDER_LIMIT`).
- Repeats link at most 5 groups a night (`REPEAT_MAX_LINKS`).
- The exception is repeats' first run, which links every group it finds.

### A linked repeat opens a thread

- The thread reads "Put a stronger fix in place for a mistake made again: …".
- It is opened under the home project, so it shows in that project's wake note.
- One mistake, one thread: a repeat that shares a lesson with an open fix thread joins it (one more use)
  instead of opening another, however the mistake is worded that night. The change log knows each fix
  thread's lessons: a repeat's undo steps name the thread it opened (`drop_thread`) or joined (`fix_thread`).
- Shared means one hop too: a lesson of an earlier repeat group that shares a lesson with this one counts.
  A group whose own thread was dropped as a duplicate still bridges to the open one. Replayed on all 20
  repeats so far, this changed two (both the same mistake as the thread they would join) and merged none
  that differ.
- A fix that didn't hold: when the thread for the same lessons was closed as done, the new one quotes the
  date and the closing note and asks for a stronger kind of fix than that one.
- The fix itself (a line in the rules note, a project's `AGENTS.md`, a guard) is made by a live session,
  which closes the thread.
- The night never edits rules or commits in a repository.

Setting: `wake.home_project`.

### Not in the change log

A session can save a lesson that says an earlier lesson from another conversation again (0.80 or more,
`REPEAT_LESSON_SCORE`).

- `remember` or `wrap_up` itself links the two as `repeats`.
- The reply says so.

## The change log and undo

- `review` with no arguments lists the changes of the last 7 days (`CHANGES_SHOWN_DAYS`), each with an id.
- `review(undo=[id])` takes one back (`memory.undo_change`).
- A stretch's Open-list edits can also go one item at a time: `review` numbers them, `undo=["id:n"]` takes
  back item n and keeps the rest. The change is marked `undone` once every item is.
- An undo's steps run in one transaction. A note's revision is made first, so a refused one changes nothing.
- The `changes` row stays, marked `undone`.

| Change | Undo puts back |
|---|---|
| A stretch's facts (`keep_pass`) | Each fact it saved goes cold (strength 0, never deleted). A fact it strengthened instead gets its strength, half-life and last use back. |
| Repeat | The links it added are removed. A fix thread it opened is dropped if still open; one it joined stays. |
| Merge | The retired moment is live again. The link it added is removed. |
| Sorted or replaced, with a new fact | The old fact is live again. The new one goes cold behind it. |
| Sorted or replaced, onto a fact that was already there | The old fact is live again. A fact strengthened instead is back as it was. |
| Setting | The file has what it had before. |
| A stretch's Open-list edits | One new revision of the note: each item it wrote goes back to what it was (an added one goes, a closed one returns where it stood). Refused whole if an item it wrote was changed since. `id:n` takes back only item n. |

### Rules the code depends on

- **Nothing is deleted.** Taking back a saved fact means letting it go cold, the same as fading.
- **One shape for every replacement.** A merge, a sort and `remember` with `replaces` are undone by the
  same steps (`memory._replacement_undo`).
- **An undone set of stretch facts, repeat or merge is never made again.** Its `review` row becomes
  `rejected`, which `made_before` counts.
- **A memory replaced again since is not revived.** That undo is refused whole and is done by hand. A
  setting changed again since is refused the same way.
- **The undo is logged as soon as the change is applied,** before anything else runs (a repeat's thread
  is opened after it). So no applied change is left without one.

### Where changes show up

- The morning line counts what was applied since the night before, the day's stretch facts included:
  "applied since the night before: 3 stretch fact sets saved, 1 repeat(s) linked".
- The morning line also counts the still-true pass's sorts.
- The dashboard lists and undoes through the same functions ([dashboard.md](dashboard.md)).

## Open proposals

The `review` table can also hold a proposal that waits (status `open`).

- `memory.propose` writes one.
- No step in the code calls it.

The rest still works on such a row:

- `review` lists open proposals first.
- `review(approve=[id])` applies one through the same `_apply`. `reject=[id]` refuses it.
- Neither is logged in `changes`, so a decision made this way has no undo.
- An open proposal expires after 14 days (`REVIEW_DAYS`).
- `_apply` also knows two kinds nothing makes at once: `thread_closure` (close a thread) and
  `contradiction` (replace a fact, or retire it behind another).
- A row that carries a judge's view (`judged`, `judge_why`, `judge_fix`, `judged_at`, `judge_model`)
  shows it in the listing.
- Undoing a `changes` row with action `rejected` reopens its proposal.

## The tables

Both are in `memory/store.db` (`memory.SCHEMA`).

**`review`**

| Column | Notes |
|---|---|
| `id` | |
| `kind` | |
| `payload` | The action, as JSON. |
| `status` | `open`, `approved`, `rejected`, `expired` or `failed`. |
| `created` | |
| `cites` | |
| `reason` | |
| `source` | `keep_pass`, `repeats` or `finder`. |
| `decided` | |
| `note` | |

**`changes`**

| Column | Notes |
|---|---|
| `id` | |
| `at` | |
| `review_id` | Empty for a sort, a replacement or a setting. |
| `action` | `approved`, `rejected`, `sorted`, `replaced` or `setting`. |
| `what` | |
| `why` | |
| `model` | |
| `undo` | A JSON list of steps. |
| `undone` | |

## Where to look

| Part | Where |
|---|---|
| Applying, logging and undoing | `memory_layer/memory.py`: `apply_now`, `made_before`, `_check_action`, `_apply`, `_decide`, `undo_change`, `_replacement_undo`, `log_replacement`, `change_setting`, `recent_changes` |
| A stretch's facts | `memory_layer/stretch_facts.py`, `summarize.py` (`facts_prompt`, `belongs_rule`), `ingest.py` (`stretch_facts_line`, `session_project`) |
| The night's steps | `memory_layer/finder.py`, `repeats.py`, `still_true.py` |
| The `review` tool | `memory_layer/server.py` |
| How a session goes over the list with the user | `skills/memory-review/SKILL.md` |
| Tests | `scripts/stretch_facts_test.py`, `one_step_test.py`, `repeats_test.py`, `finder_test.py`, `review_test.py`, `sorting_test.py`, `invariants_test.py` |
