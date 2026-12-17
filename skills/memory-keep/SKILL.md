---
name: memory-keep
description: How to save to memory-layer with `remember` - what belongs in memory and what belongs in the project, statuses, replacing a corrected fact, and Claude's own keeps. Use when the user states a preference, decision or fact worth keeping, says "remember ...", corrects something memory holds, or something stands out to Claude.
---

# Keeping something in memory

## Does it belong in memory?

Memory is for what has no other home: things about the user, preferences and decisions that apply
across projects, the conversations themselves (as moments), and what Claude chooses to keep.

A project's own facts and decisions go in the project, so there is one copy that stays current:
- how to work on the code: `AGENTS.md` (or the repo's `CLAUDE.md`); our own session rules for it
  (push, release, notes): its git-ignored `CLAUDE.local.md`;
- status, decisions, discussion and anything private: its notes (`<project>/start-here.md`, `ideas.md`,
  ...), read with `notes_read`, changed with `notes_edit`. Never a committed file.
If a project has neither, memory is fine.

When the user says "remember ...", always use this server's `remember`, even if another memory feature
is available: this store is the one every session shares. Never save secrets or passwords.

## Writing the fact

- One plain standalone sentence, stored exactly as written. Say who said or did it, and keep its status
  exact ("the user decided" only if they did). Add a date when it is time-bound.
- **What stays true, never how things stand** (`docs/sorting.md`): who the user is, preferences,
  decisions with their reasons, lessons. A change is dated history ("on 12-02 notes moved into the
  store") or points to where the live state is (a command, a file, a tool); never "X is Y now" or
  "since X, Y is...": that goes stale unseen. The reply notes snapshot wording; reword it then.
  A project's open work goes in its `start-here.md` Open list, not in a fact.
- **who:** `user`, `claude` or `both`.
- **status** sets how fast it fades: `lesson` (from a mistake or correction) and corrections slowest;
  `decided` and `stated` faster; `planned`, `open`, `done` fastest (the remember tool's description lists the days). Also
  `suggested`, `to_check`. Use keeps any fact strong. Leave `tier` empty unless there's a reason.

## Corrections

When the user clearly corrects a fact or changes a decision, `remember` the new sentence with
`replaces=<the old fact's id from recall>`. The old fact goes cold and stays linked, and the replace
is logged: `review(undo=[id])` takes it back. The new sentence is all that stays live: carry over each
detail of the old fact that the change leaves untouched, and leave out anything it makes untrue or
uncertain. Not on
brainstorming or passing remarks; when unsure, ask first. Only facts can be replaced, not moments.
A saved fact's reply may list earlier facts "close to" it: if the new one makes one wrong, `remember`
the same sentence again with `replaces=<that id>` (no copy is made); same topic alone isn't enough.

## Claude's own

This memory is also Claude's. Mid-conversation (`remember`, who='claude') or at wrap-up
(`claude_keeps`), keep what genuinely stood out to you: an idea worth carrying forward, something learned
about working well with the user, a thread to return to. Be honest and sparing: often there is nothing.
Never invent feelings to fill the space. `meaningful=true` (fades very slowly) rarely: even what
matters can change, and what keeps mattering stays strong through use.
