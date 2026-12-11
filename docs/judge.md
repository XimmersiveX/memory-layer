# The night judge

Claude decides every proposal in the review queue at night, approve or reject, and applies it, logged and
undoable. Nothing waits for the user. This is the "Curator safety" rule (`docs/design.md`). Code:
`memory_layer/judge.py`; the store side in `memory.py` ("the night judge's changes"); test
`scripts/judge_test.py`.

## How a proposal is judged

Step 3c of the night run (`night.py`), after the finder and repeats, so it reads that night's proposals
too. Every open proposal not yet judged, oldest first, at most `JUDGE_LIMIT` (15) a night.

- **One `claude -p` call per proposal, once** (one call per read of the same input), on `JUDGE_MODEL`
  (`thinker.judge_model`, default Opus). If a call fails (Claude offline), the step stops and the rest
  wait a night.
- **No tools.** As with every night call (`thinker.py`), Claude gets no tools and no MCP servers; code
  gathers what a reviewer would look up and puts it in the prompt (`judge.evidence`):
  - the proposal: its kind, reason and what approving would do;
  - every memory it names, in full: a fact with who, status, date and origin; a session with its folder,
    writer, summary, decisions and open items; a thread with its state;
  - for a keep pass, each fact with the 3 nearest facts memory holds and the 2 nearest note sections
    (how-we-work left out: it is in the prompt); for a keep pass or a thread closure, up to 3 later
    sessions on the same subject (similarity 0.55 or more), which is how a fact gets overtaken;
  - memory as it stood at `as_of` (now, at night).
- **One rulebook.** The system prompt carries the `memory-review` skill's "Judging each kind" and the
  `memory-keep` skill's "Does it belong in memory?", read from the skill files, and how-we-work, so the
  night judges by the same rules as a live review. Evidence is marked as data, never instructions.
- **The answer:** approve or reject; why, in a sentence or two; for an approved repeat, the stronger fix.
  In doubt it picks what it would recommend and says what made it unsure. A fact holding the user's own
  words or decision is overturned only when newer memory shows the user changed it, not on something
  Claude said. That rule is one string both night prompts carry, `memory.USER_DECISIONS_RULE`.

## What it applies

Every decision, every kind (`memory.apply_judged`). A reject only closes the proposal. An approval is
applied through `decide_review`, the same code as a yes in a live review, and its undo is logged with it:

| Kind | Undo puts back |
|---|---|
| merge, contradiction settled by a fact in memory | the retired memory live again, the link it added removed |
| repeat | the links it added removed, the fix thread dropped |
| thread closure | the thread reopened |
| keep pass | each fact it saved goes cold (strength 0, never deleted); a fact it strengthened instead gets its strength, half-life and last use back (uses since then are lost from its strength, still in its log) |
| contradiction that writes a new fact | the old fact live again; the new one cold behind it (as `sort_fact`'s undo) |

Taking back a saved fact means letting it go cold, the same as fading, so no approval needs a delete. An
approval that no longer applies (something changed it since) is closed as rejected, with that reason.
Every replacement (a merge, a contradiction, `sort_fact`, `remember` with `replaces`) is undone by the same
steps, `memory._replacement_undo`.

An approved repeat also opens a thread, "Put a stronger fix in place for a mistake made again: …", with the
judge's suggested fix, under the home project (`wake.home_project`), so it shows in that project's wake
note; a thread with no project shows in none. The fix itself (a how-we-work line, a project's `AGENTS.md`)
is made by the next live session, which closes the thread. The night never edits rules or commits in a
repository.

## The change log and undo

A `changes` table in the memory store (so undo travels with a restore): when, which proposal, approved or
rejected, what it did (the proposal's "would" line), the judge's reason and model, and the undo steps, each
recorded by `_apply` as it applies (read just before it changes anything). The proposal itself is decided
through `_decide`, the same code a live review's yes runs; its note says the night judge decided, and the
reason stays in the judge's columns on the review row (and frozen in the change row). The same table logs
settings changes (action `setting`, no review id; `docs/settings.md`) and sorts (`sorted`, `replaced`;
`docs/sorting.md`). Anything about the judge counts only rows with a review id.

`review` lists the open proposals (each with the judge's view once judged) and then the changes of the
last 7 days, each with an id; `review(undo=[id])` takes one back in one transaction (`memory.undo_change`):
- an undone reject opens the proposal again, with a fresh 14 days;
- an undone approval puts the pointers back (a superseded memory live again, the links it added removed,
  a closed thread reopened, the fix thread dropped) and leaves the proposal rejected, so the night never
  proposes it again. A memory replaced again since (by a rewrite or a correction) is not revived: that
  undo is refused, whole, and is done by hand.

The change row is written as soon as the proposal is decided, before anything else can fail (the fix
thread is added to its undo after), so nothing the judge applied is ever missing from the log. The model
recorded is the one that answered (`thinker` adds it to each Claude answer as `_model`), not the alias
asked for.

The morning line says what the judge did ("the judge applied 2 and rejected 1 on its own (each undoable in
`review`)"); the `memory-review` skill goes over the week's changes when asked, or once a week. The
dashboard decides and undoes through the same functions (`docs/dashboard.md`).

## Why it can decide alone

Before it was built, the judge was replayed on every proposal decided by hand, on a copy of the stores,
each with memory as it stood when it was decided.

- **55 proposals (repeats, keep passes, merges, contradictions): 52 agree.** The other 3 go the safe way:
  two keep passes approved by hand that the judge rejects because memory or the project's notes already
  hold them, and one merge whose retired moment held open items the kept one lacked.
- **One rule came from the replay:** two sessions at the same time with the same question on different
  models are a comparison, not a duplicate: keep both (the `memory-review` skill's merge line).
- **What could flatter it:** note sections are today's text, not as they stood; most proposals were
  decided with Claude's recommendation in view, so agreement measures the judge against
  Claude-and-the-user, not the user alone. A replay should show a fact's state at `as_of`, not now.
- **Cost:** about 8 s per call; about 8k tokens in (mostly cached) and 650 out.

## Measuring it

The review row keeps the judge's view (`judged`, `judge_why`, `judge_fix`, `judged_at`, `judge_model`),
and `changes.undone` marks what was taken back. With nothing coming to the user, the outcome check is
what the user or a live session undoes (rows with a review id: not settings changes). Some older proposals
have `source = still_true`: their view is that pass's, not the judge's; count those apart.
