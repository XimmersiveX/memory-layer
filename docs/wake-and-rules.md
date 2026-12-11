# What every session starts with: the rules and the wake note

The SessionStart hook (`wake_client.py`) asks the service's `/wake` for one text: a short header, the rules,
then the wake note about the folder the session opens in. Built by `memory_layer/wake_hook.py`
(`memory.session_wake_text`); when the service is down the hook builds it locally. Each delivery is a line
in `system/wakes.jsonl`. It is sent again after a compaction.

## The rules

The rules note (`wake.rules_note`, default `how-we-work.md`) is in the personal store and arrives whole with
every wake, so no `@` import in `~/.claude/CLAUDE.md` is needed. Change it only with `notes_edit`, which warns
past `WAKE_RULES_WARN_CHARS` (6,000) so the note leaves room for the wake note. Its last good copy is kept in
`system/rules.md` and sent when the store can't be read. Reference material that only some sessions need
belongs in skills, which load only their name and description until used; the rules note keeps what every
session must follow.

A broken `settings.toml` shows above the rules in every session until it is fixed (`settings.problems()`).

## The wake note

About where the session is:

- **A check-first line** (`memory.CHECK_FIRST`): the note is a snapshot, not the live state; check the
  thing itself before repeating a status or count. `notes_read` adds the same line to every
  `start-here.md`. Why: the night judge linked 6 lessons as one mistake (repeating a status without
  checking), 4 of them from a hand-over or this note, and the rule in the rules note alone didn't hold.
- **Last time here:** the newest session in this folder.
- **The hand-over**, only to the first session opened in the folder since it was written; that session
  claims it (`memory.find_handover`, `claim_handover`; the claim waits `WAKE_LOCK_WAIT_MS` for another
  writer, then shows the hand-over unclaimed).
- **Due soon, from any project:** threads from 7 days before their date to 7 after, at most 3
  (`WAKE_DUE_DAYS`, `WAKE_DUE_THREADS`). A thread's `due` is read from the date its text starts with
  ("Around 2026-12-18: ...", "late December 2026"; `memory.due_from_text`), so `wrap_up` needs no date field.
- **This project's open threads**, undated, at most 5 (`WAKE_HERE_THREADS`); a dated one waits for its week.
- **In the home project only** (`wake.home_project`, default `memory-layer`): last night's run and any
  proposal still open (the judge decides it the next night).
- **One closing line** says how to ask for the rest: another project's hand-over (`notes_read
  <project>/start-here.md`), recent sessions (`moments`), all threads (`threads`).

A folder with no project (a scratch folder) gets only what's due. Another project's news, older sessions
and other projects' undated threads are left out. Why: in a hand count of 30 sessions, 9 opened with
another project's news unprompted, and of 120 older sessions shown, 2 were used; the session's own
hand-over and git were what sessions used almost always.

## A hand-over without a wrap-up

Wrap-up is optional. `memory.handover_items` gives a wrap-up's `next_session` note, or, when the folder's
newest moment has none and isn't a wrap-up's, the open items ingest found in it, shown as "Left open last
time" (at most `WAKE_LEFT_OPEN`, 4, each cut to `WAKE_LINE`; the rest pointed to `moments`). Claimed once,
like a wrap-up's, and never shown to the session it came from. A wrap-up's own open items stay out: they
became threads, which the note already shows. Without this, 50 of 105 wakes came with no hand-over;
replayed on 71 folders' newest moments, 33 gained one and 10 still had none. Tests: `scripts/wake_test.py`.

## The size cap

**Claude Code cuts a hook's context at 10,000 characters** (measured with a test hook: a marker at 9,900
arrived; at 10,100 Claude saw a preview and a file path). So the whole text stays under `WAKE_MAX_CHARS`
(9,000): the full note if it fits, else the compact one (no session text, no undated threads), else that
cut at a line with a pointer to `moments` and `threads`. Which one was sent is in the log line. Delivery
takes about 33 ms at the median.
