---
name: memory-wrap-up
description: How to close a session with memory-layer, Claude's long-term memory of its work with the user. Use when the user says "wrap up", "let's wrap it up", "that's it for today", or otherwise ends the session.
---

# Wrapping up a session

`wrap_up` saves this conversation as a moment, its lasting facts, open threads and the note the next
session reads first. In a project folder it comes **last**, never instead of the project's own close.
It is the richer way to end a session, not the only one: a session that just stops gets its moment and
facts (for review) from the day worker within minutes, and the next session in its folder gets the open
items that moment found (wrap-up is optional). One that goes on after a wrap-up gets its
new part read as its own stretch; a later wrap-up covers everything since the last one.

## 1. Close the project first (in a project folder)

1. Bring the start-here note up to date with what this session did, with `notes_edit`: in the project's
   `start-here.md`, its Open list (delete what's done, add what's new, one line each: what, waiting on
   whom, how to check; bump `updated`), and an entry in its `history.md` for what got done
   (its own dated `##` heading, a line or two).
   Without notes for the project, its roadmap or status section.
2. Commit the project's finished work (the store commits the notes itself). Never push unless the
   user asked for that push.

## 2. Call `wrap_up`

- **title:** at most 8 words.
- **summary:** your memory of this conversation, about 150 words, first person ("I"), the user by name.
  A memory, not minutes: start with what mattered most. Both sides: what the user said and asked, what
  you said back, where you pushed back or changed your mind. What you got wrong or weren't sure of, and
  how it was settled. In a working session, what got built, found or fixed, briefly. One or two of the
  user's own words quoted. How the user seemed only if it clearly showed. Never invent feelings. Keep
  hedges: "might" stays "might", above all on legal, money and health matters.
- **decisions:** real choices the user made or agreed to. Empty for casual talk.
- **open_items:** what should reach the user even when they're not working in this project; each
  becomes a thread. Dated reminders start with their date ("Around 2026-12-18: ...", "Around late
  December 2026: ..."): every session's wake note shows them from a week before. Undated ones (life and
  business items, anything spanning projects) show in the project's own wake note (set `project`) and
  through `threads`. Work done when they're next in the project goes
  in its status doc instead (`<project>/start-here.md`), not here: two copies drift.
- **closes:** ids of open threads (from `threads`) this conversation finished.
- **next_session:** 1 to 3 sentences for the next session to read first: where things stand, what to
  pick up, a question worth starting with. Not a summary. It reaches only the next session opened in
  this project's folder, so leave out what the project's `start-here.md` already says (that
  session starts with it, in its own hook); say what only this session knows.
- **facts:** 0 to 6 lasting facts. Skip anything already in memory, anything only useful in this
  conversation, and project details that belong in the project's docs. Add a date when one is
  time-bound. `status` only `decided` or `done` if it really was; `replaces` only when the user clearly
  corrected a fact or changed a decision. The `memory-keep` skill says how to write them.
- **claude_keeps:** what genuinely stood out to you, if anything: an idea worth carrying forward,
  something learned about working well with the user, a thread to return to. Usually empty. Be honest;
  never invent feelings to fill it; `meaningful=true` rarely.
- **model:** your own model id, if you know it.
- **used:** ids of the memories `recall`, `moments` or a push showed you that you actually drew on:
  stated, relied on or acted on. Not ones that only came up. Only these get stronger, so a memory that
  merely matched fades as it should. Empty if none.
- **push_labels:** only when a push header asked for them (feedback mode, off by default): one per
  pushed memory, the unhelpful ones most of all, as the tool's description says.

## 3. Close what this session finished

The reply lists open threads close to this session. Close one with `threads` done=[id] (a short
`note` on how) only if it clearly happened in this conversation; a thread on the same topic that is
still unfinished stays open. If unsure, ask the user. Most wrap-ups close none.

It may also list earlier facts "close to" a new fact or decision. Replace one (`remember`
replaces=<id>, as the reply says) only if this conversation made it wrong: a changed decision, an
update, a correction. Most are only the same topic and stay. If unsure, ask the user.

## 4. Tell the user

The reply says where it was filed and who wrote it; pass that on in one line ("Filed under <folder>.
Written by <model>."), with any warning it gave, any threads closed or facts replaced, and what was committed.
