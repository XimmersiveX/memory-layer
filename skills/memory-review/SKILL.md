---
name: memory-review
description: How to go over memory-layer's review queue with the user - what the night judge decided (merges, thread closures, contradictions, facts kept from sessions that weren't wrapped up, lessons learned again; every change undoable) and any proposal still open, asking in plain words what to do with the memories. Use when the user says "review memory", asks what the night found or decided, or wants to take back something the night changed.
---

# Reviewing memory with the user

The review queue holds proposals, each with the one action an approval applies. The night judge
(`docs/judge.md`) decides every one, approve or reject, logged and undoable (nothing
waits for the user). So a review is now mostly the week's look at what
the judge and the still-true pass changed, and an undo where one was wrong. A proposal is open only until
the next night; if the user asks to decide one first, you are the judge: read what it cites, say plainly
what you think, and let the user decide.

## 1. List

Call `review` with no arguments. Tell the user how many proposals wait and that you'll go one at a
time; if there are more than about eight, offer to do the clear ones in a batch. Below them it lists
what the night judge decided in the last 7 days, and any `settings` changes (action `setting`: the user's,
not the judge's), `sorted` (the night's still-true pass, or Claude, rewrote or retired a stale fact) and
`replaced` (a `remember` with `replaces`): if the user asks, or once a week, go over those in a line
each; `review` with `undo=[id]` takes one back (an undone reject opens the proposal again).

## 2. One at a time

For each proposal:
1. **Read what it rests on before judging.** Moments: `moments` with the title as the query. Facts:
   `recall` with the fact's words. Threads: `threads` (add `quiet=true` if it isn't listed). Don't judge
   from the one-line labels alone.
2. **Say what it would do and what you think**, in a sentence or two (the night judge's view, if it
   has one, is a second opinion read from the same evidence, not a reason to skip step 1): "These two moments are the same
   session, once from the wrap-up and once from ingest; keeping the wrap-up one loses nothing. I'd
   approve." Or: "The thread isn't done: the later session only planned it. I'd reject."
3. **Ask what to do with the memories, in plain words**, never "keep or skip" or "approve or reject"
   ("keep" reads as keeping the memories, the opposite of approving a merge). Merge: "Merge them into
   one, or leave both?" Thread: "Close this thread, or leave it open?" Contradiction: "Change it to the
   newer one, or leave it?" Keep pass: "Save these facts, or not?" Wait for the answer. Never decide
   for the user, even when you're sure.
4. **If a pair looks like a deliberate repeat, ask.** Two memories can match in content and still be
   an experiment (the same question to two models). The user may merge anyway and want the record
   kept somewhere else.

Then call `review` with `approve=[id]` or `reject=[id]` and `note` if the user gave a reason. Several
answered at once can go in one call.

## Judging each kind

- **merge**: same event recorded twice? Check dates and what each says. If the one to be retired holds
  something the kept one lacks, say so; the user may prefer to reject and keep both. Two sessions that
  ran at the same time with the same question on different models are a comparison made on purpose, not
  a duplicate: keep both.
- **thread_closure**: did the cited session actually finish it, or only talk about it?
- **contradiction**: which is true now? The newer one usually wins, but a decision the user made is not
  overturned by something Claude merely said. If neither proposed fix is right, reject it and, with the
  user, use `remember` with `replaces` to write the right one.
- **keep_pass**: facts written after the fact, from a transcript. Would the user want each one kept?
  It's all or nothing: if one fact is wrong, reject and `remember` the good ones.
- **repeat**: lessons the night read as one mistake made again. Same cause, so one fix would have
  prevented both? A shared topic isn't enough. Ask: "Link these as the same mistake, or not?" If yes,
  approve, then do what the reply says: pick the stronger fix yourself (a guard, a rule in the project's
  `AGENTS.md`, a line in how-we-work), put it in place and tell the user; ask first only for hooks,
  global settings and the other machine. If the fix belongs in another project, say so and note it there.

## Notes

- "Approve all" is fine when the user says it; do the rest in one `review` call.
- A proposal that "no longer applies" (something already changed it) should be rejected.
- Unanswered proposals expire after 14 days; a rejected one is never proposed again.
- Keep it short: the user is deciding, not reading a report.
