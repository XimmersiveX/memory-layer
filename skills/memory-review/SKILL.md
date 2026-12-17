---
name: memory-review
description: How to go over what memory-layer changed on its own with the user - facts kept from stretches that weren't wrapped up, lessons linked as a mistake made again, merged duplicates, stale facts sorted, settings changed (every change applied at once and undoable) - and take back what was wrong. Use when the user says "review memory", asks what the night or the worker found or changed, or wants to take back something memory changed.
---

# Reviewing memory with the user

Memory changes things on its own and applies them at once, logged and undoable (`docs/changes.md`):
nothing waits for the user. So a review is the look at what changed, and an undo where something was
wrong. The user asks for it, or you offer once a week.

## 1. List

Call `review` with no arguments. It lists the changes of the last 7 days, each with an id and what it
did: `keep_pass` (facts saved from a stretch that wasn't wrapped up), `repeat` (lessons linked as one
mistake made again), `merge` (a resumed session's duplicate moment retired), `sorted` (the still-true
pass, or Claude, rewrote or retired a stale fact), `replaced` (a `remember` with `replaces`) and
`setting` (the user's own settings changes). Tell the user how many there are, by kind, and go over the
ones that matter in a line each; don't read out the list.

## 2. Check what looks wrong

For a change that might be wrong, read what it rests on before saying so: facts with `recall` on their
words, moments with `moments` on the title, threads with `threads`. Don't judge from the one-line label.
Then say plainly what you think and ask in plain words: "Take back these saved facts?", "Unlink these two
lessons?", "Bring the retired moment back?". On a yes, `review` with `undo=[id]` and `note` if the user
gave a reason. A saved fact that's undone goes cold, never deleted; an undone change is never made again.

What makes a change wrong, by kind:
- **keep_pass**: a fact about one project that has its own notes (it belongs there), something memory
  already held, a to-do that will be stale in days, or not what was said. If only one fact of a set is
  wrong, undo the set and `remember` the good ones.
- **open_edits**: an item that isn't a real open item (an "only if" offer nobody asked for) or says
  something untrue. If only one item of a change is wrong, `undo=["id:n"]` takes back just that one.
- **repeat**: not the same cause (one fix wouldn't have prevented both); a shared topic isn't enough. A
  linked repeat opens a thread for the stronger fix: pick it yourself (a guard, a rule in the project's
  `AGENTS.md`, a line in how-we-work; stronger than an earlier fix it says didn't hold), put it in place, tell the user and close the thread; ask first
  only for hooks, global settings and the other machine.
- **merge**: two sessions at the same time with the same question on different models are a comparison
  made on purpose, not a duplicate: bring the retired one back.
- **sorted**: a fact holding the user's own words or decision changes only when newer memory shows the
  user changed it.

## Judging each kind

For a proposal still open from before changes were applied at once (`review` lists them first, if any):
- **merge**: same event recorded twice? If the one to be retired holds something the kept one lacks,
  keep both.
- **thread_closure**: did the cited session actually finish it, or only talk about it?
- **contradiction**: which is true now? The newer one usually wins, but a decision the user made is not
  overturned by something Claude merely said. If neither fix is right, reject it and, with the user, use
  `remember` with `replaces` to write the right one.
- **keep_pass**: would the user want each fact kept, by the rule for what belongs in memory?
- **repeat**: as above.

Ask the user in plain words, then `review` with `approve=[id]` or `reject=[id]`. Unanswered ones expire
after 14 days.

## Notes

- Keep it short: the user is checking, not reading a report.
- An undo that is refused (the memory was replaced again since) is done by hand: `recall` shows what
  replaced it.
