# Changes applied at once

Everything memory changes without the user is applied at once, logged and undoable. No second model call
decides it and nothing waits for the user. The rule for what to keep is in the call that writes; what gets
undone is the check on it.

## What makes changes

| Where | Logged as | What it does |
|---|---|---|
| The stretch step: ingest, run by the day worker and as the night's catch-up ([stretches.md](stretches.md)) | `keep_pass` | saves the facts the stretch's own summary call wrote, after the code checks |
| The night, repeats (`repeats.py`) | `repeat` | links lessons read as one mistake made again, and opens a thread for a stronger fix |
| The night, the finder (`finder.py`) | `merge` | retires a resumed session's second moment behind the one that covers the whole conversation |
| The night, still-true (`still_true.py`, [sorting.md](sorting.md)) | `sorted` | rewrites a stale fact as dated history, or retires it behind the fact that settles it |
| A session: `remember` or `wrap_up` with `replaces` | `replaced` | the old fact goes cold, linked to its correction |
| A session: the `settings` tool ([settings.md](settings.md)) | `setting` | one key in `settings.toml` |

The first three go through `memory.apply_now` and have a row in `review` (kind `keep_pass`, `repeat`,
`merge`) and one in `changes` (action `approved`). The last three write only a `changes` row, with that
action.

## A stretch's facts

It is the one step that writes new facts on its own, so its quality comes from the writing call. Its
changes are stored under the kind `keep_pass`, the name from when a separate pass wrote them.

- **The rule is in the prompt.** `summarize.facts_prompt` puts the `memory-keep` skill's "Does it belong
  in memory?" section into the stretch call, read from the skill file, so sessions and the stretch step
  follow one rule. The call may write 0 to 6 facts, each with a quote copied from the conversation.
- **Code says what the model can't know:** whether the session's project keeps its own notes. Then
  nothing about that project goes in memory. The project is the session's folder, or the nearest folder
  up (or a git worktree's main checkout) that has notes (`ingest.session_project`).
- **Code checks before saving** (`stretch_facts.check`). A fact is dropped when its quote (2 words or more)
  isn't found in the transcript, when a live fact already says it (0.92 or more), when the session saved
  it itself (0.80 or more to any fact of that session, a replaced one too), or past 6 facts
  (`REVIEW_MAX_FACTS`).
- **Saved as one change per stretch** (`stretch_facts.save`), each fact through `add_or_reinforce` with origin
  `keep_pass`, the stretch's moment as its source and the writing model recorded. All facts are embedded
  first, so a failure saves none.
- **Every stretch read is logged** in `system/stretch_facts.jsonl`: each fact the call wrote with its
  quote, kept or dropped and why, and whether the kept ones were saved. A stretch with no facts is a line
  too, so the log counts stretches as well as drops.
- **Only the `claude` backend writes facts.** With the local model a stretch gets its moment and no facts.

Why no second call: a second reader mostly caught what the writer was never told, at twice the cost. So
the rule goes where the facts are written.

## How a change is applied

`apply_now(con, kind, action, why=, source=, model=, cites=)`:

1. **Checks the action against the store** (`_check_action`): short ids made full, every memory it names
   still live. One that no longer applies raises `ValueError` and records nothing; the finder and repeats
   skip it and go on.
2. **Never the same change twice** (`made_before`). A `review` row for the same kind and action in any
   status but `expired` or `failed` means it was made, refused or undone: `apply_now` returns `None`. A
   repeat is the same change when it links the same lessons, whatever the mistake is called that night.
3. **Records it and applies it:** a `review` row (status `approved`, note "applied at once by
   <source>"), then the action itself through `_decide` and `_apply`, the same code that approves an open
   proposal.
4. **Logs the undo** in `changes`, with what it did, why, and the model that wrote it.
5. **A crash while applying** (Ollama down, the disk) marks the row `failed`, so a later try makes it.

- **Limits per run:** the finder applies at most 5 merges (`FINDER_LIMIT`). Repeats link at most 5 groups
  a night (`REPEAT_MAX_LINKS`), except on its first run, which links every group it finds.
- **A linked repeat opens a thread,** "Put a stronger fix in place for a mistake made again: …", under
  the home project (`wake.home_project`), so it shows in that project's wake note. The fix itself (a line
  in the rules note, a project's `AGENTS.md`, a guard) is made by a live session, which closes the
  thread. The night never edits rules or commits in a repository.
- **Not in the change log:** a session that saves a lesson saying an earlier lesson from another
  conversation again (0.80 or more, `REPEAT_LESSON_SCORE`) has the two linked as `repeats` by `remember`
  or `wrap_up` itself, and the reply says so.

## The change log and undo

`review` with no arguments lists the changes of the last 7 days (`CHANGES_SHOWN_DAYS`), each with an id.
`review(undo=[id])` takes one back (`memory.undo_change`): its steps run in one transaction, and the
`changes` row stays, marked `undone`.

| Change | Undo puts back |
|---|---|
| a stretch's facts (`keep_pass`) | each fact it saved goes cold (strength 0, never deleted); a fact it strengthened instead gets its strength, half-life and last use back |
| repeat | the links it added are removed; the fix thread is dropped if still open |
| merge | the retired moment is live again; the link it added is removed |
| sorted or replaced, with a new fact | the old fact is live again; the new one goes cold behind it |
| sorted or replaced, onto a fact that was already there | the old fact is live again; a fact strengthened instead is back as it was |
| setting | the file has what it had before |

Rules the code depends on:

- **Nothing is deleted.** Taking back a saved fact means letting it go cold, the same as fading.
- **One shape for every replacement.** A merge, a sort and `remember` with `replaces` are undone by the
  same steps (`memory._replacement_undo`).
- **An undone set of stretch facts, repeat or merge is never made again.** Its `review` row becomes `rejected`,
  which `made_before` counts.
- **A memory replaced again since is not revived.** That undo is refused whole and is done by hand; a
  setting changed again since is refused the same way.
- **The undo is logged as soon as the change is applied,** before anything else runs (a repeat's thread
  is opened after it), so no applied change is left without one.

The morning line counts what was applied since the night before, the day's stretch facts included
("applied since the night before: 3 stretch fact sets saved, 1 repeat(s) linked"), and the still-true
pass's sorts. The dashboard lists and undoes through the same functions ([dashboard.md](dashboard.md)).

## Open proposals

The `review` table can also hold a proposal that waits (status `open`); `memory.propose` writes one, and
no step in the code calls it. The rest still works on such a row:

- `review` lists open proposals first; `review(approve=[id])` applies one through the same `_apply`,
  `reject=[id]` refuses it. Neither is logged in `changes`, so a decision made this way has no undo.
- An open proposal expires after 14 days (`REVIEW_DAYS`).
- `_apply` also knows two kinds nothing makes at once: `thread_closure` (close a thread) and
  `contradiction` (replace a fact, or retire it behind another).
- A row that carries a judge's view (`judged`, `judge_why`, `judge_fix`, `judged_at`, `judge_model`)
  shows it in the listing.
- Undoing a `changes` row with action `rejected` reopens its proposal.

## The tables

Both in `memory/store.db` (`memory.SCHEMA`):

- **`review`**: `id`, `kind`, `payload` (the action, JSON), `status` (`open`, `approved`, `rejected`,
  `expired`, `failed`), `created`, `cites`, `reason`, `source` (`keep_pass`, `repeats`, `finder`),
  `decided`, `note`.
- **`changes`**: `id`, `at`, `review_id` (empty for a sort, a replacement or a setting), `action`
  (`approved`, `rejected`, `sorted`, `replaced`, `setting`), `what`, `why`, `model`, `undo` (JSON list of
  steps), `undone`.

## Where to look

- `memory_layer/memory.py`: `apply_now`, `made_before`, `_check_action`, `_apply`, `_decide`,
  `undo_change`, `_replacement_undo`, `log_replacement`, `change_setting`, `recent_changes`.
- `memory_layer/stretch_facts.py`, `summarize.py` (`facts_prompt`, `belongs_rule`), `ingest.py`
  (`stretch_facts_line`, `session_project`), `finder.py`, `repeats.py`, `still_true.py`.
- `memory_layer/server.py`: the `review` tool. `skills/memory-review/SKILL.md`: how a session goes over
  the list with the user.
- Tests: `scripts/stretch_facts_test.py`, `one_step_test.py`, `repeats_test.py`, `finder_test.py`,
  `review_test.py`, `sorting_test.py`, `invariants_test.py`.
