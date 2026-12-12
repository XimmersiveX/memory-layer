# What every session starts with: the rules and the wake note

A starting session gets one text before anything is typed: a short header, the rules, then the wake note
about the folder it opens in. So what memory holds about this place is in front of the assistant without
a tool call.

## How it arrives

In Claude Code the SessionStart hook (`wake_client.py`) posts its input to the service's `/wake` and
prints the reply as the hook's added context; `wake_hook.respond` builds the text. SessionStart fires
again after a compaction, so the text is sent again then.

- **Service not answering:** the hook builds the same text locally from the store. If the store can't be
  opened either, the session still gets the rules: the last copy sent, kept in `system/rules.md`. On a
  machine with only the plugin it shows the last wake that worked, marked as old ([plugin.md](plugin.md)).
- **The log:** each delivery is a line in `system/wakes.jsonl`: who built it (`via`), session, folder,
  which hand-over it carried, its size, and whether it was trimmed.

## The rules

The rules note (`wake.rules_note`, default `how-we-work.md`) lives in the personal store and arrives
whole, without its front matter, with every wake. So the client's own instruction file needs no import of
it.

- A new install starts with a short one, `templates/how-we-work.md`, put there by `scripts/install.sh`:
  the few rules memory itself needs, and a place for the user's own. With no rules note the header says
  so, and how to make one: `notes_edit` on that path.
- Change it only with `notes_edit`, which warns past 6,000 characters (`WAKE_RULES_WARN_CHARS`) so the
  note leaves room for the wake note.
- It keeps what every session must follow. What only some sessions need belongs in skills, which load
  only their name and description until used.
- A broken `settings.toml` (an unknown key, a bad value) shows above the rules in every session until it
  is fixed (`settings.problems()`).

## The wake note

`memory.session_wake_text`, in this order:

1. **A check-first line** (`memory.CHECK_FIRST`): the note is a snapshot, not the live state; check the
   thing itself before repeating a status or a count. `notes_read` adds the same line to every
   `start-here.md`. It is said where the claims come in because the rule alone, in the rules note, did not
   hold.
2. **Last time here:** the newest moment from a session in this folder, with its summary.
3. **The hand-over**, only for the first session opened in the folder since it was written (below).
4. **In the home project only** (`wake.home_project`): last night's run in one line, for 36 hours after it
   finished, with what was applied since the night before ([changes.md](changes.md)).
5. **Due soon, from any project:** open threads dated from 7 days before today to 7 days after, soonest
   first, at most 3 (`WAKE_DUE_DAYS`, `WAKE_DUE_THREADS`), quiet ones included.
6. **This project's open threads**, undated, at most 5 (`WAKE_HERE_THREADS`). A dated one waits for its
   week.
7. **One closing line** on how to ask for the rest: another project's hand-over (`notes_read`
   `<project>/start-here.md`), recent sessions (`moments`), every thread (`threads`), anything else
   (`recall`).

Rules the code depends on:

- **A folder is matched by its last part,** case-insensitive (`memory.folder_name`), so a project is the
  same project at another path or on another machine.
- **Only this folder.** A folder memory knows nothing about gets only what's due. Another project's news,
  older sessions and other projects' undated threads are left out: sessions rarely used them, and they
  are one tool call away.
- **A thread's due date is read from its text** (`memory.due_from_text`): the first date in its lead, as
  in "Around YYYY-MM-DD: ..." or "late <month> <year>" (`early` the 1st, `mid` the 15th, `late` the 20th).
  So `wrap_up` needs no date field. A date later in the sentence is history, not a due date.
- **It is a snapshot,** built when the session starts from memories that are as fresh as the last
  wrap-up or ingest.

## The hand-over

What the last session in a folder leaves for the next one (`memory.handover_items`):

- **After a wrap-up:** its `next_session` note, shown as "What I left for this session".
- **Without a wrap-up** (wrap-up is optional): the open items ingest found in the folder's newest moment,
  shown as "Left open last time", at most 4 (`WAKE_LEFT_OPEN`), each cut to 150 characters (`WAKE_LINE`),
  the rest pointed to `moments`.
- A wrap-up's own open items are not shown this way: they became threads, which the note already shows.

It goes to one session (`memory.find_handover`, `claim_handover`, the `wake_claims` table):

- Only the folder's newest moment can hand something on.
- Never to the session that wrote it.
- The first session opened in the folder claims it. That session gets it again when it resumes or
  compacts; no other session does.
- Two sessions opened at once: one claim wins. If the store stays locked past `WAKE_LOCK_WAIT_MS` (2 s),
  the hand-over is shown unclaimed instead of being held back.

A project's own hand-over note, `<project>/start-here.md`, is separate: a session reads it with
`notes_read` ([sorting.md](sorting.md), "The hand-over").

## The size cap

Claude Code cuts a hook's added context at 10,000 characters, so the whole text stays under
`WAKE_MAX_CHARS` (9,000). `wake_hook.fit` sends the full note if it fits, else the compact one (no session
summary, no undated threads), else that cut at a line with a pointer to `moments` and `threads`. Which one
was sent is in the log line (`trimmed`).

## The file note

`memory.write_wake` also rewrites `system/wake.md` after a wrap-up, a thread or review change, ingest and
the night run: a whole-memory version (`memory.wake_text`). The plugin doesn't load it; a setup without
the SessionStart hook can import the file instead.

## Where to look

- `memory_layer/wake_client.py` (the hook, its fallbacks), `wake_hook.py` (`respond`, `fit`, `_rules`).
- `memory_layer/memory.py`: `session_wake_text`, `last_moment_in`, `handover_items`, `find_handover`,
  `claim_handover`, `due_threads`, `due_from_text`, `night_line`, `CHECK_FIRST`.
- `memory_layer/config.py`: the `WAKE_*` constants.
- Tests: `scripts/wake_test.py`, `service_test.py` (`/wake`, a machine with only the plugin).
