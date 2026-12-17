# What every session starts with: the rules and the wake note

A starting session gets one text before anything is typed:

1. a short header;
2. the rules;
3. the wake note about the folder it opens in.

So what memory holds about this place is in front of the assistant without a tool call.

## How it arrives

- In Claude Code the SessionStart hook (`wake_client.py`) posts its input to the service's `/wake`.
- `wake_hook.respond` builds the text.
- The hook prints the reply as the hook's added context.
- SessionStart fires again after a compaction, so the text is sent again then.

### If the service doesn't answer

- The hook builds the same text locally from the store.
- If the store can't be opened either, the session still gets the rules: the last copy sent, kept in
  `system/rules.md`.
- On a machine with only the plugin it shows the last wake that worked, marked as old
  ([plugin.md](plugin.md)).

### The log

Each delivery is a line in `system/wakes.jsonl`:

- who built it (`via`);
- the session;
- the folder;
- which hand-over it carried;
- its size;
- whether it was trimmed.

## The rules

- The rules note lives in the personal store. By default it is `how-we-work.md`.
- It arrives whole, without its front matter, with every wake.
- So the client's own instruction file needs no import of it.

Setting: `wake.rules_note`.

### A new install

- A new install starts with a short rules note, `templates/how-we-work.md`, put there by
  `scripts/install.sh`.
- It holds the few rules memory itself needs, and a place for the user's own.
- With no rules note the header says so, and how to make one: `notes_edit` on that path.

### Changing it

- Change it only with `notes_edit`.
- `notes_edit` warns past 6,000 characters (`WAKE_RULES_WARN_CHARS`), so the note leaves room for the wake
  note.

### What belongs in it

- It keeps what every session must follow.
- What only some sessions need belongs in skills, which load only their name and description until used.

### A broken settings file

A broken `settings.toml` (an unknown key, a bad value) shows above the rules in every session until it is
fixed (`settings.problems()`).

## The wake note

The wake note has these parts, in this order:

| # | Part | What it shows |
|---|---|---|
| 1 | A check-first line | The note is a snapshot, not the live state; check the thing itself before repeating a status or a count. |
| 2 | Last time here | The newest moment from a session in this folder, with its summary. |
| 3 | The hand-over | Only for the first session opened in the folder since it was written (below). |
| 4 | Last night's run, in the home project only | One line, for 36 hours after the run finished, with what was applied since the night before ([changes.md](changes.md)). |
| 5 | Due soon, from any project | Open threads dated from 7 days before today to 7 days after, soonest first, at most 3, quiet ones included. |
| 6 | This project's open threads | Undated, at most 5. A dated one waits for its week. |
| 7 | One closing line | How to ask for the rest: another project's start-here note (`notes_read` `<project>/start-here.md`), recent sessions (`moments`), every thread (`threads`), anything else (`recall`). |

About the check-first line:

- `notes_read` adds the same line to every `start-here.md`.
- It is said where the claims come in because the rule alone, in the rules note, did not hold.

Setting: `wake.home_project`. Code: `memory.session_wake_text`, `memory.CHECK_FIRST`; the constants
`WAKE_DUE_DAYS`, `WAKE_DUE_THREADS`, `WAKE_HERE_THREADS`.

### Rules the code depends on

**A folder is matched by its last part,** case-insensitive. So a project is the same project at another
path or on another machine.

**Only this folder.**

- A folder memory knows nothing about gets only what's due.
- Left out: another project's news, older sessions and other projects' undated threads.
- Sessions rarely used them, and they are one tool call away.

**A thread's due date is read from its text.**

- It is the first date in the thread's lead, as in "Around YYYY-MM-DD: ..." or "late <month> <year>".
- `early` is the 1st, `mid` the 15th, `late` the 20th.
- So `wrap_up` needs no date field.
- A date later in the sentence is history, not a due date.

**It is a snapshot,** built when the session starts from memories that are as fresh as the last wrap-up or
ingest.

Code: `memory.folder_name`, `memory.due_from_text`.

## The hand-over

The hand-over is what the last session in a folder leaves for the next one.

| The last session | What is handed on | Shown as |
|---|---|---|
| Was wrapped up | Its `next_session` note. | "What I left for this session" |
| Wasn't wrapped up (wrap-up is optional) | The open items ingest found in the folder's newest moment. | "Left open last time" |

- "Left open last time" shows at most 4 items (`WAKE_LEFT_OPEN`), each cut to 150 characters
  (`WAKE_LINE`). The rest is pointed to `moments`.
- A wrap-up's own open items are not shown this way. They became threads, which the note already shows.

Code: `memory.handover_items`.

### It goes to one session

- Only the folder's newest moment can hand something on.
- It never goes to the session that wrote it.
- The first session opened in the folder claims it.
- That session gets it again when it resumes or compacts. No other session does.
- When two sessions open at once, one claim wins.
- If the store stays locked past 2 s (`WAKE_LOCK_WAIT_MS`), the hand-over is shown unclaimed instead of
  being held back.

Code: `memory.find_handover`, `claim_handover`, the `wake_claims` table.

### Not the start-here note

A project's start-here note, `<project>/start-here.md`, is a different thing: a note that stays, sent in
full by its own hook (below). The hand-over is only this short message, shown once.

## The start-here note

A second SessionStart hook sends the start-here note of the project the session opens in.

- The project is found as ingest finds it (`memory.project_folders`): the session's folder, then each folder
  up to the home folder, and for a git worktree its main checkout. The first name with a
  `<name>/start-here.md` note wins, any case: `~/Work/Shop/src` and a worktree of `~/Work/Shop` both get
  `shop/start-here.md`.
- `start_here_client.py` posts to the service's `/start-here`; `wake_hook.start_here` answers. With the
  service down it reads the store itself. A machine with only the plugin then gets nothing.
- When the service may have got the request but was slow, the client still sends the note, but doesn't count
  the use again (`push_client.unanswered`).
- The note is found on a read-only connection (`connect_read_only(notes=True)`), then counted on a writable
  one that waits at most `WAKE_LOCK_WAIT_MS`. A locked store still gets the note, uncounted.
- The whole note without its front matter, under a line naming its path, rev and last change, and the
  check-first line.
- Its own hook because Claude Code cuts each hook's text at 10,000 characters, separately (measured: two
  hooks of 9,208 each both arrived whole). The wake note uses most of its own room.
- Over `WAKE_MAX_CHARS`: cut at a line, with a pointer to `notes_read`.
- No note for the folder: nothing.
- Counted as a use of the note (`note_uses`, how `wake`), and logged in `system/wakes.jsonl` with
  `part: start-here` and `counted`.

Why: sessions had to remember to `notes_read` it. Of 129 sessions from 12-02 in folders with one, 84 read
it in their first 6 tool calls, 33 later (some 40 to 78 calls in), 12 never.

## The size cap

Claude Code cuts a hook's added context at 10,000 characters. So the whole text stays under 9,000
(`WAKE_MAX_CHARS`).

`wake_hook.fit` sends the first of these that fits:

1. the full note;
2. the compact one: no session summary, no undated threads;
3. the compact one, cut at a line, with a pointer to `moments` and `threads`.

Which one was sent is in the log line (`trimmed`).

## The file note

`memory.write_wake` also rewrites `system/wake.md`, a whole-memory version (`memory.wake_text`). It does so
after:

- a wrap-up;
- a thread or review change;
- ingest;
- the night run.

The plugin doesn't load it. A setup without the SessionStart hook can import the file instead.

## Where to look

| Part | Code |
|---|---|
| The hooks, their fallbacks | `memory_layer/wake_client.py`, `start_here_client.py` |
| `respond`, `fit`, `_rules`, `start_here` | `memory_layer/wake_hook.py` |
| The note | `memory_layer/memory.py`: `session_wake_text`, `last_moment_in`, `handover_items`, `find_handover`, `claim_handover`, `due_threads`, `due_from_text`, `night_line`, `CHECK_FIRST` |
| The `WAKE_*` constants | `memory_layer/config.py` |

Tests: `scripts/wake_test.py`, `service_test.py` (`/wake`, a machine with only the plugin).
