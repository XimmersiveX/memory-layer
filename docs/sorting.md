# Sorting memory by how fast it goes stale

A wrong claim usually starts from current state stored as prose: a fact, a start-here line or a summary
that was true when written and has gone stale since.

So memory keeps what stays true, and something goes back over old facts once things change.

## The shape

1. **Things that stay true are facts:** who the user is, their preferences, decisions with their reasons,
   lessons.
2. **Current state is never stored as prose.** A fact does one of two things, and never says "X is Y now":
   - it says what happened and when ("on <date> the notes moved into the store");
   - it points to where the live state is (a command, a file, a tool).
3. **History is moments:** dated, never edited, read as the past.
4. **A project's start-here note is a short structured list** (below, "The start-here note").

## What is built

| Part | Where |
|---|---|
| Sorting a stored fact: rewrite it as dated history, or retire it behind the fact that settles it | `memory.sort_fact` |
| A nightly pass that reads old state facts against newer memories and sorts the stale ones | `still_true.py` |
| Corrections made in a session are logged and undoable like a sort | `memory.log_replacement`, from `remember` and `wrap_up` |
| A correction or rewrite keeps what the change leaves untouched and drops what it makes untrue or uncertain: only the new text stays live (replayed: details lost in 6 of 40 lossy replacements instead of 27, 3 stale in 60) | `remember`'s `replaces` text, `skills/memory-keep/`, `still_true` rewrite rule |
| A note under a new fact that is worded as a snapshot | `memory.snapshot_worded`, `SNAPSHOT_NOTE` |
| The stretch step's facts prompt and the `memory-keep` skill ask for dated history | `summarize.facts_prompt`, `skills/memory-keep/` |
| A check on a start-here note when it is saved | `notes.start_here_problems` |

## What is not built

- **No tool sorts a fact from a session.** `sort_fact` is called only by the nightly pass. A session
  corrects a fact with `remember` and `replaces=<id>`, which is logged as `replaced`.
- **Reversed decisions aren't caught.** The pass reads snapshot wording and state statuses. A `decided`
  or `stated` fact that a later decision reversed is read only if it is worded as a snapshot.
- **Notes are not evidence.** The pass reads a fact against newer memories, and on its second look against
  files and commands, not against note sections.
- **Nothing blocks at write time.** Snapshot wording gets a note in the reply; the fact is still saved.
  The start-here check never refuses.
- **Nothing checks that a claim has one home** (memory, or the project's own docs and notes).

## Sorting a fact

`memory.sort_fact(con, ref, text= | by=, status=, why=, model=)` does one of two things to a live fact.

### Rewrite (`text=`)

- The fact becomes the dated history that stays true.
- The old fact goes cold, linked as a correction.
- The new fact (origin `sorting`) keeps the old one's `who` and status.
- The exception is when `status` is given, say when an open question is now settled.
- If a live fact already says the new text, that fact is strengthened and takes its place instead of a
  copy.

### Retire (`by=`)

The fact goes cold behind a live fact that already says what came of it.

### Logged and undoable

- Each sort is a `sorted` row in `changes`, with its undo.
- `review` lists it and `review(undo=[id])` takes it back.
- An undone rewrite brings the old fact back and puts the new one cold behind it.
- Nothing is deleted.
- A fact already replaced can't be sorted.

More: [changes.md](changes.md).

## Keeping it sorted

### The still-true pass

The still-true pass is the night's last step before the morning line.

**What it reads.** Live facts at least 7 days old, not lessons, that either:

- are worded as a snapshot (`memory.SNAPSHOT_WORDING`): the fact starts with "Since" or "As of", or says
  "is now", "are now", "currently" or "as of <date>";
- have a state status: `done`, `open`, `planned` or `to_check`.

**Only when memory can settle it.**

- A fact is read only if a newer memory, fact or moment, scores 0.65 or more among its 4 nearest newer
  ones (`STILL_TRUE_MIN_SCORE`, `STILL_TRUE_NEAR`).
- With nothing newer nearby no call is made.

**How.**

- One `claude -p` call per 10 facts.
- At most 3 calls a night, oldest facts first. The rest wait a night.
- Each fact goes with its newer memories in full.
- The model is `thinker.still_true_model`.

**The answers.**

| Answer | Meaning |
|---|---|
| `keep` | Still holds, or already reads as dated history. |
| `rewrite` | Comes with the text. |
| `retire` | Comes with the id of the newer live fact. |
| `check` | Only the machine or the code can tell. |

When in doubt, keep.

**What happens.**

- A rewrite or retire goes through `sort_fact`.
- One that can't apply is counted as refused.

**The user's own facts.** The prompt carries `memory.USER_DECISIONS_RULE`: a fact holding the user's own
words or decision changes only when newer memory shows the user changed it, never on something the
assistant merely said.

**The log.**

- Every verdict is a line in `system/still_true.jsonl`.
- A fact is read again only when a newer memory has come since its last read.
- The morning line gives the counts.
- The night's record keeps the `check` facts' ids. So a check whose fact has been replaced since no longer
  counts (`memory.open_checks`).

**The second look.** A fact answered `check` is read once more, with read-only tools:

- One call a night, at most `still_true.tool_facts` facts (10), oldest first, after the batches. Claude backend
  only.
- The same prompt and evidence, and a paragraph saying what it can look at: Read, Grep and Glob in
  `still_true.tool_dirs` (default: memory-layer's own code), and commands that read and take no path outside
  those folders (`thinker._commands`: `git -C <a tool folder> log/show/status/config --get`, `git config --global
  --get`, `which`, `systemctl --user status`/`list-timers`, `journalctl --user`, plus `still_true.tool_commands`).
  A fact about code, a config or the machine is kept only on what it saw.
- `claude -p --restricted --permission-prompts none`: anything not allowed is denied. Never read, by a file
  tool or a command naming it: the data root, `~/.claude`, `~/.ssh`, `~/.gnupg`, `.env`, tokens, `secrets/`
  (the file tools also keys). A folder reached through a symlink counts as where it leads. Git never gets
  `-c`, `--output` or `--exec-path`, which run a program or write a file, and no command holds `..`. A rule
  matches a command's words before the shell expands them, so no allowed command takes a path of its own
  (listing is Glob's job); a command you add in `tool_commands` is yours to keep that way. Claude Code's own
  read-only commands (`tail`, `grep`, ...) run too, but only on paths inside the folders: checked, a glob
  reaching outside them (`ls ~/.ss?`) is denied.
- Its verdicts go the same way; its log line adds `"tools": true`. The calls it made are in
  `system/thinker_calls.jsonl` (`looked`, with the turns and denials).
- A `check` it gives is final: it is read again only when a newer memory brings the fact back to the batches.
- Its counts go with the night's (the morning line's); `looked` is how many facts it got.

On a replay of 26 facts, without tools 3 of 6 checks stayed open, with tools none; where the two differed (12),
the tools were right on 9.

**If the model can't answer,** the pass stops at that call and the rest are read the next night.

**By hand.**

```bash
python -m memory_layer.still_true --list
python -m memory_layer.still_true --dry-run
```

| Option | What it does |
|---|---|
| `--list` | Lists tonight's candidates without a model call. |
| `--dry-run` | Reads and decides without changing or logging anything. |

Code: `memory_layer/still_true.py`.

### `remember` with `replaces` is logged

- It is logged as a `replaced` change (`memory.log_replacement`, the same undo as a sort).
- That holds from `remember` and from a wrap-up's facts.
- So a correction made in a session can be undone from `review` too.

### Snapshot wording is noted when a fact is written

- `remember` and `wrap_up` add a short note under a new fact that reads as how things stand.
- The note suggests dated history or a pointer to the live state, and `remember` again with `replaces`.
- It is mechanical and comes at the moment of writing, because a rule line alone doesn't change what gets
  written.
- Lessons are exempt: they are rules, not states.

## The start-here note

A project's start-here note (`<project>/start-here.md`) is what a new session there reads first. So status prose
in it goes stale the day after.

### The shape

A start-here note holds:

- what the project is;
- **Open**, one line each: what, waiting on whom (the user, the assistant, a date), how to check;
- how to run it;
- gotchas;
- what's settled (decisions not to bring up again).

What stays out of it:

- How things stand lives in the thing itself: git log, the live site, the logs.
- A finished item is deleted and gets a line in the project's `history.md`.
- Open items stay in the start-here note, not in memory threads.

### The check

When `notes_edit` saves a `start-here.md`, its reply says so, with the shape (`notes.START_HERE_HINT`), if
the file:

- is over 80 lines (`START_HERE_MAX_LINES`);
- has more than 3 status words (`STATUS_WORDS`: LIVE, pushed, shipped, deployed, merged, committed).

It never refuses.

Also:

- `notes_read` puts the check-first line above every `start-here.md`.
- The `memory-wrap-up` and `notes-lint` skills describe the same shape.

More: [wake-and-rules.md](wake-and-rules.md). Code: `notes.start_here_problems`.

## Where to look

| Part | Where |
|---|---|
| Sorting and the snapshot note | `memory_layer/memory.py`: `sort_fact`, `log_replacement`, `_replacement_undo`, `snapshot_worded`, `SNAPSHOT_WORDING`, `SNAPSHOT_NOTE`, `USER_DECISIONS_RULE` |
| The still-true pass | `memory_layer/still_true.py`; its place in the night: `night.py` |
| The `replaced` log, the snapshot note | `memory_layer/server.py`: `_store` (the `replaced` log), `remember` and `wrap_up` (the snapshot note) |
| The start-here check | `memory_layer/notes.py`: `start_here_problems`, `START_HERE_HINT` |
| Tests | `scripts/sorting_test.py`, `still_true_test.py`, `night_test.py` (the night's order) |
