# Changes applied at once

Everything memory changes without the user is applied at once, logged and undoable. No second model call
decides it, and nothing waits for the user. This is the "Curator safety" rule (`docs/design.md`). Code:
`memory.apply_now` and the change log in `memory.py`; tests `scripts/keep_pass_test.py`,
`scripts/repeats_test.py`, `scripts/finder_test.py`, `scripts/invariants_test.py`.

## What makes changes

| Where | Kind | What it applies |
|---|---|---|
| The stretch step (the day worker every 10 minutes; the night's ingest only catches up) | keep pass | the facts the stretch's own summary call wrote, after the code checks (`docs/stretches.md`) |
| The night, repeats (`repeats.py`) | repeat | lessons read as one mistake made again, linked, and a thread for the stronger fix |
| The night, the finder (`finder.py`) | merge | a resumed session's second moment retired behind the one covering the whole conversation (an exact test: shared message ids) |
| The night, still-true (`still_true.py`, `docs/sorting.md`) | sorted | a stale fact rewritten as dated history, or retired behind the fact that settles it |

The keep pass is the one that writes new facts. Its quality comes from the writing call itself: the
`memory-keep` skill's "Does it belong in memory?" is in its prompt (`summarize.facts_prompt`, read from the
skill file, so sessions and the stretch step follow one rule), and code tells it whether the session's
project keeps its own notes, in which case nothing about that project goes in memory. Code then drops any
fact whose quote isn't in the transcript, any memory already holds, and any the session saved itself
(`keep_pass.check`). The project is the session's folder, or the nearest folder up (or a git worktree's
main checkout) that has notes (`ingest.session_project`).

`memory.apply_now` makes each change: one row in `review`, decided at once, and one in `changes` with its
undo. The same change is never made twice: a row for it in any status but `expired` or `failed` means it was
made, refused or undone (`made_before`; a repeat is the same when it links the same lessons). A change that
crashes while applying (Ollama down) is marked `failed` and made on a later try.

## Why no second call

Until the change, a stretch's facts were proposed and a night judge (one `claude -p` call per proposal)
approved or rejected them. In its last week it saw 35 keep-pass proposals: 15 expired unread (the session
was wrapped up later), 16 rejected, 2 approved; its usual reason was that a fact belonged in the project's
notes.

A replay on 34 of those stretches, same model, graded blind: the old prompt's facts (after the code
checks) 125, about 20% worth keeping, 51 project facts, 39 already known, 8 stale within days, 7 wrong. The
writing call with the rule in its prompt: 41 facts, 29 worth keeping (71%), 9 already known (missed by the
0.92 duplicate check), 3 project facts, none wrong. It found about six good facts the old prompt hadn't,
and missed about two it had. So the rule belongs where the facts are written; a second reader caught what
the first was never told.

## The change log and undo

`apply_now(con, kind, action, why=, source=, model=)` records the change as a row in `review` (status
`approved`, note "applied at once by <source>") and applies it through `_decide`, the same code a live
review's yes runs. Its undo goes into `changes` in the same transaction, before anything else can fail.
A change that names a memory replaced since raises `ValueError` and records nothing; the finder and repeats
skip that one and go on. The same change is never made twice: one made, refused or undone before returns
`None`.

| Kind | Undo puts back |
|---|---|
| merge, contradiction settled by a fact in memory | the retired memory live again, the link it added removed |
| repeat | the links it added removed, the fix thread dropped |
| thread closure | the thread reopened |
| keep pass | each fact it saved goes cold (strength 0, never deleted); a fact it strengthened instead gets its strength, half-life and last use back |
| contradiction that writes a new fact | the old fact live again; the new one cold behind it (as `sort_fact`'s undo) |

Taking back a saved fact means letting it go cold, the same as fading, so nothing needs a delete. Every
replacement (a merge, a contradiction, `sort_fact`, `remember` with `replaces`) is undone by the same steps,
`memory._replacement_undo`. The same table logs settings changes (action `setting`; `docs/settings.md`) and
sorts (`sorted`, `replaced`; `docs/sorting.md`). The model recorded is the one that wrote the change.

A linked repeat also opens a thread, "Put a stronger fix in place for a mistake made again: …", under the
home project (`wake.home_project`), so it shows in that project's wake note. The fix itself (a how-we-work
line, a project's `AGENTS.md`) is made by the next live session, which closes the thread. The night never
edits rules or commits in a repository.

`review` lists the changes of the last 7 days, each with an id; `review(undo=[id])` takes one back in one
transaction (`memory.undo_change`). A memory replaced again since is not revived: that undo is refused,
whole, and is done by hand. The morning line counts what was applied since the night before ("applied since
the night before: 3 stretch fact sets saved, 1 repeat(s) linked"). The dashboard lists and undoes through the
same functions (`docs/dashboard.md`).

## Older rows

Rows from before this are proposals a night judge decided: the review row keeps its view (`judged`,
`judge_why`, `judge_fix`, `judged_at`, `judge_model`). A proposal still open from then can be decided with
`review(approve=[id])` or `reject=[id]`, or left to expire after 14 days; the wake note doesn't list them.

## Measuring it

With nothing coming to the user, the outcome check is what the user or a live session undoes:
`changes.undone` on rows with a review id. For the stretch step, also the share of its facts later used
(push labels, recall) against wrap-up facts.
