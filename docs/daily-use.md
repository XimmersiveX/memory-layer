# Using memory-layer day to day

What happens on its own, what to ask the assistant, and how to run and repair it.

Today that means Claude Code sessions with the plugin, on Linux. The memory service and two timers run as
systemd user units.

- Why things are this way: [design.md](design.md).
- How each part works: the docs linked in each section below.

## The data root

The data root is `~/.local/share/memory-layer/data`, outside the repo. Set `MEMORY_LAYER_DATA` to use
another folder.

Inside it:

- `settings.toml` and `spaces.toml`.
- One folder per space:
  - `memory/`: `store.db` and `transcripts/`.
  - `personal/`: `store.db` for notes, and `files/`.
  - `library/`: `store.db` for outside sources.
- `system/`: the logs, `service.token`, `night.json`, `night_runs.jsonl`, the locks and `handoff/`.
- `lab/`: experiments and evidence, never read by the memory itself.
- `cache/`: built from the rest and built again at will (the transcript index).

The logs in `system/`:

- `pushes.jsonl`
- `searches.jsonl`, `used.jsonl`
- `wakes.jsonl`
- `turns.jsonl`
- `wrapups.jsonl`
- `hook_calls.jsonl`
- `thinker_calls.jsonl`
- `still_true.jsonl`
- `stretch_facts.jsonl`
- `passage_hits.jsonl`
- `transcript_index.jsonl`
- `push_labels.jsonl`

More: [spaces-split.md](spaces-split.md). Code: `memory_layer/data_root.py`.

### Backups

Backups live outside the data root.

```bash
scripts/snapshot_stores.py <data root> <dest>
```

This copies every store safely: SQLite's backup API, then `integrity_check`.

A file-level copy of the rest must leave out the raw `store.db`, `-wal` and `-shm` files.

## What happens on its own

### Every session starts with the rules and the wake note

The session gets two things, in this order:

1. The rules note (`how-we-work.md` by default).
2. The wake note: what memory holds about the folder the session opens in.

The wake note shows:

- the folder's last session;
- what that session handed on, only for the first session opened in the folder since;
- the project's open threads;
- dated threads from any project that are due within a week;
- in the home project, last night's run as well.

Another project's news comes when asked for. The wake note is a snapshot as of the last wrap-up or ingest.

Settings: `wake.rules_note`, `wake.home_project`. More: [wake-and-rules.md](wake-and-rules.md).

### Every session is saved

- After each reply and when a session ends, the session's new lines go to the memory service.
- The lines are converted, and secrets redacted, on the client's machine first.
- The service keeps one copy per session.
- If the service is down nothing is lost: the client's own file waits, and the next reply or session start
  sends the rest.
- Clearing or deleting a session in the client loses nothing.
- A `claude -p` run started with `MEMORY_LAYER_OFF=1` is left out: every hook does nothing for it.

More: [service.md](service.md), "Transcripts".

### Memories are pushed

- Every message the user sends is searched and logged.
- Up to 3 memories that match it well are handed to the assistant with the message.
- Skipped: short messages (under 4 words), slash commands, greetings and wrap-up requests.
- A memory pushed into a session isn't pushed into it again for 30 minutes.
- In feedback mode (off by default) the assistant names each push in a line, so the user can judge it.

Settings: `push.max`, `feedback.mode`. More: [search-and-push.md](search-and-push.md).

### The assistant checks memory

The assistant checks memory when a topic might have history (`recall`), and saves things worth keeping
(`remember`).

### A moment for every stretch of work

- The worker runs every 10 minutes.
- It writes a first-person moment for each stretch of a session that wasn't wrapped up.
- It does so once the stretch has been quiet for the stretch gap (30 minutes), or the session ended.
- The same call writes the facts worth keeping, under the rule for what belongs in memory.
- The facts are saved at once, logged and undoable.

Setting: `capture.stretch_gap`. More: [stretches.md](stretches.md), [changes.md](changes.md).

### Memories fade

Memories fade when unused and come back when used. None is deleted.

The kind of fact sets the starting pace:

| Kind of fact | Starting half-life |
|---|---|
| Lessons and corrections (fade slowest) | 90 days |
| Decisions and plain facts | 15 days |
| Plans and done news | 5 days |

- What keeps coming up stays strong.
- Once it stops coming up, even the most-used memory goes quiet in about 7 months. Meaningful ones take a
  few years.
- If something should last no matter what, say "remember this as meaningful".
- A project's plans live in the project's own docs, so a plan fading fast in memory loses nothing.

More: [design.md](design.md) §3.

## Asking

### "Where did we leave off?" / "What did we do today?"

The assistant lists the newest sessions by date instead of searching (`moments` with no query).

Narrow it to today or yesterday, or to a project: "the latest sessions in <project>".

### "What's still open?" / "What's left for <project>?"

The assistant lists open threads, each with a short id (`threads`).

- Say "that's done" (or "drop that") and the assistant closes it.
- A thread nobody mentions for about five weeks goes quiet. It drops off the list without being marked done.
- "Show quiet threads too" brings those back.
- A project's own open work stays in its start-here note, not in threads.

### "What do you remember about X?"

The assistant searches warm memories (`recall`).

If something should be known and isn't found ("we talked about this before"), it searches cold memories
too (`recall` with `jog`).

### "Review memory"

The assistant goes over what memory changed on its own in the last 7 days (`review`):

- facts kept from stretches;
- lessons linked;
- merges;
- stale facts sorted;
- settings changed.

Each can be undone. Nothing waits for an answer.

## The habits

### 1. Say "wrap up" at the end of sessions worth keeping (optional)

On "wrap up" the assistant writes (`wrap_up`, the `memory-wrap-up` skill):

- its own first-person memory of the conversation (a moment);
- the lasting facts;
- open threads;
- a hand-over for the next session in that folder.

The reply says "Filed under <folder>. Written by <model>."

**It's optional.** A session that just stops still gets its moment:

- The worker writes it within about 40 minutes (the stretch gap, then the next worker run).
- The next session in the same folder gets that moment's open items as "Left open last time" (at most 4)
  as its hand-over.

Good to know:

- **In a project folder**, the project's start-here note is updated first. Wrap-up never replaces it.
- **Facts go into memory only when something personal or cross-project came up.** A coding project's facts
  belong in the project: how to work on the code in `AGENTS.md`, status and decisions in its notes in the
  store.
- **A wrap-up covers everything since the last wrap-up.** Moments the worker already wrote for that part
  are kept, superseded by the wrap-up's moment and linked to it. Turns after it start a new stretch.
- **Wrap up before the context fills.** Wrap-up needs some room.
- **Wrap-up is also when the assistant can keep something for itself** (`claude_keeps`). It's often empty,
  and that's fine.

### 2. When a memory is wrong, say so

Memories are visible when the assistant uses them:

- the `recall` and `moments` tool calls can be expanded;
- pushes are in the message's context.

Say "that's wrong, it's Y" (or "that changed"). The assistant replaces the fact (`remember` with
`replaces`):

- The old fact goes cold and stays linked to the correction.
- The replace is logged, so `review` can undo it.

If a moment is wrong, ask for it to be fixed.

### 3. When the detail is missing, the transcript has it

A moment keeps the gist. The session's transcript keeps every word.

- Every `recall` ends with two short, dated passages from other sessions' transcripts. Details the
  summaries dropped come up on their own.
- Ask "what exactly did we say about X" or "look it up in the transcript", and the assistant calls
  `passages`.
- With a moment's or fact's id, `passages` gives the best-matching places in that session, with the turns
  either side.
- With no id, it searches every session.
- It searches what was said, not tool output.

**The index behind this** is the service's, in `cache/transcript_index.db`:

- It is built at the service's first start. That takes about 8 minutes for a few hundred sessions, and
  recall works meanwhile.
- It is then kept current as sessions arrive. A session's newest turn is found once the next one starts or
  the session ends.
- To rebuild it: stop the service, delete the file and start the service again.
- To turn the passages off: `recall.transcript_passages = 0` in `settings.toml`.

### 4. Notes are in the store

These live in the store, with every revision:

- each project's `start-here.md`, `ideas.md` and `history.md`;
- the wiki;
- the rules note.

Outside sources are in `library/`, the rest in `personal/`.

- The assistant reads notes with `notes_read` and changes them with `notes_edit`. There are no file copies.
- `notes_history` shows who changed what and why, and restores any revision.
- A project's git-ignored `notes/` link points at its files folder, `personal/files/<project>/`. That
  folder is for fixtures, tools and design files.
- A Markdown note written there by mistake is taken into the store by the worker within 10 minutes, and
  the file is deleted.

More: [one-store.md](one-store.md); which note goes where: [notes.md](notes.md). Code:
`memory_layer/note_files.py`.

### 5. Settings

`settings.toml` in the data root holds what can be changed:

- the user's name;
- the models;
- the push cut-offs and how many;
- feedback mode;
- the stretch gap;
- fading.

Edit it by hand, or ask the assistant to change one setting (the `settings` tool, logged and undoable).

A few can only be set by hand:

- the `claude` program's path;
- the embeddings address and model;
- the service's host and port.

More: [settings.md](settings.md). The commented template is `templates/settings.toml`.

## The night

The night run starts at 03:00 from the systemd user timer `memory-night`.

```bash
python -m memory_layer.night
```

The steps, in order:

| # | Step | What it does |
|---|---|---|
| 1 | Ollama | Checks that Ollama answers. If it doesn't, ingest is skipped and the night is recorded as stopped. The later steps still run. |
| 2 | Ingest | A catch-up for any stretch the worker didn't get to. Moments and facts are made as the worker makes them ([stretches.md](stretches.md)). |
| 3 | The finder | Merges a resumed session's two moments, found by their shared message ids. At most 5 a night. No model call. |
| 4 | Repeats | If lessons were saved since the last check, one model call reads the new ones against all live lessons. It links those that are one mistake made again. Each link opens a thread for a stronger fix, or joins the open one for the same lessons. |
| 5 | Still-true | Reads old facts that hold how something stood against newer memories. Stale ones are rewritten as dated history or retired. A fact memory can't settle gets a second look with read-only tools in the folders you name (`still_true.tool_dirs`), at most 10 a night ([sorting.md](sorting.md)). |
| 6 | The morning line | Writes `system/night.json` and a line in `system/night_runs.jsonl`. |

Every change is applied at once, logged and undoable with `review(undo=[id])` ([changes.md](changes.md)).

**The morning line** is shown in the home project's wake note as "**Last night (...):** ..." for 36 hours.
It counts:

- the new moments;
- the changes applied since the night before, the worker's included;
- the model calls and tokens used.

Code: `memory_layer/night.py`, `finder.py`, `repeats.py`, `still_true.py`. The units are in
`scripts/night/`, installed by `install-units.sh`.

### Once a night

- A run that finished today isn't repeated. `--force` runs anyway.
- `system/night.lock` keeps a hand run and the timer from overlapping.
- The timer doesn't catch up at boot, so it never competes for the GPU.
- A missed night is caught up the next night: ingest and the finder pick up everything not yet done, and
  strength is calculated from dates.

### One ingest at a time

`system/ingest.lock` allows one ingest at a time.

- The worker skips its run if one is going.
- The night's ingest waits for a worker's to finish.

### When a step fails

- A step that fails is named in the morning line, and the later steps still run.
- If the model or Ollama can't answer, ingest stops cleanly. The next run picks up the rest.
- A session can also fail on its own (its summary, its facts, reading its file) while the model does
  answer. It is counted as failed and tried again 20 hours later (`INGEST_RETRY_HOURS`).
- After 3 failed tries (`INGEST_MAX_TRIES`) it is given up until its file changes.
- The night line counts both.

### Ingest by hand

```bash
~/.local/share/memory-layer/venv/bin/python -m memory_layer.ingest
```

It needs the `claude` command signed in and Ollama running.

| Option | What it does |
|---|---|
| `--dry-run` | Lists what would be processed. |
| `--only <session id prefix>` | Takes one session. |
| `--thinker local` | Uses the local model for one run. |

It prints one line per stretch:

| Line | Meaning |
|---|---|
| `NEW` | A session's first moment. |
| `NEXT` | A later stretch. |
| `TAIL` | A later stretch too small for a moment of its own. |
| `WAIT` | The session changed within the stretch gap. Run from inside a session, that session always shows it. |
| `FAIL` | The session failed on its own (see "When a step fails"). |
| `GAVE UP` | The session was given up after 3 failed tries (see "When a step fails"). |
| `STOP` | The model or Ollama couldn't be reached. Nothing is lost. |

## Where memory works

- **Works:** Claude Code sessions on a machine with the plugin, in any project. That is the CLI, the
  desktop app's Code tab, or another front end that runs Claude Code sessions.
- **Doesn't:** the phone app, claude.ai in a browser, voice, the desktop app's chat tab, and any other
  assistant ([clients.md](clients.md)).
- **Memory stays local:** the service listens on `127.0.0.1` and is never exposed to the internet as a
  remote connector.

## After changing the code

### Restart the service

The tools, the push and the wake note run in the memory service ([service.md](service.md)). A code change
takes effect when the service restarts:

```bash
systemctl --user restart memory-service
```

`bash scripts/night/install-units.sh` restarts it too, and also installs the units.

Hooks, the worker and the night run start fresh each time.

Logs:

```bash
journalctl --user -u memory-service
journalctl --user -u memory-worker
journalctl --user -u memory-night
```

### If the service is stopped

- The client shows memory-layer's tools as failed.
- The push hook does the push itself: slower, same result.
- The wake hook builds the note itself.

`via` in `system/pushes.jsonl` says which path ran: `service`, `fallback` or `hook`. Many `fallback` lines
mean the service is down or refusing the token.

### If the token is lost

The client reaches the service through the plugin ([plugin.md](plugin.md)). The plugin's `token` setting
holds the service's token.

If `system/service.token` is ever lost (a restore without it), the service makes a new one. Every call is
then refused until the plugin has the new token. To give it the token, do one of these:

- Run `bash scripts/install_plugin.sh` again. It fills the setting in from the token file.
- Run `/plugin configure memory-layer@memory-layer`.

### Run the tests

Run all the tests after changing the server, store, parser, ingest, hooks, skills or the night run. Use the
venv's Python:

```bash
scripts/run_tests.py
```

A commit to `memory_layer/`, `skills/` or the settings template needs a `Replay:` line in its message.
`scripts/check_replay.py` checks it; a fresh clone installs the check with `--install`.

## What it costs

Embeddings are local and free. The writing is not.

- The worker and the night run call the model through `claude -p`, on the plan the `claude` command is
  signed in to.
- The worker's calls: a moment and its facts for each stretch that went quiet.
- The night run's calls: repeats and the still-true pass, and when a fact is due, its second look: one call
  with tools, measured at about 85,000 tokens read (mostly cache) and 3,000 written for 5 facts.
- Nothing is called for a session that didn't change.

**How much.** On the one machine this runs on:

- An ordinary working day is about 10 calls, with 80,000 tokens read (cache reads and writes included)
  and 13,000 written.
- A quiet day is 3 calls.
- A long day is 26 calls. The heaviest days read 300,000 to 420,000 tokens.

**Where to see it.**

- The morning line in the wake note gives the calls and tokens since the night before.
- Every call is a line in `system/thinker_calls.jsonl`: time, model, purpose, tokens, seconds.

**When the sign-in ends** the calls fail, and each session waits for its next try. `claude auth status`
shows when that is.

**For free instead:** `thinker.backend = "local"` does the writing with a local model through Ollama
([settings.md](settings.md)).

## Updating and removing

### Updating

```bash
git pull
bash scripts/install.sh
```

Run `git pull` in the clone. The installer then:

- reinstalls the packages if `requirements.lock.txt` changed;
- rewrites the units;
- restarts the service;
- reinstalls the plugin;
- ends with the health check ([Checking an install](#checking-an-install)).

The data root is left as it is. A store gains its new columns when it is next opened, and nothing else has
to be run.

### Removing

```bash
systemctl --user disable --now memory-night.timer memory-worker.timer memory-service.service
rm ~/.config/systemd/user/memory-night.service ~/.config/systemd/user/memory-night.timer \
   ~/.config/systemd/user/memory-worker.service ~/.config/systemd/user/memory-worker.timer \
   ~/.config/systemd/user/memory-service.service
systemctl --user daemon-reload
claude plugin uninstall memory-layer@memory-layer
claude plugin marketplace remove memory-layer
rm -rf ~/.local/share/memory-layer/venv ~/.local/state/memory-layer
```

That leaves the clone and the data root.

The data root (`~/.local/share/memory-layer/data`) is the memory itself. Delete it only when the memory
should be gone: nothing else holds a copy unless you made a backup.

## Checking an install

```bash
bash scripts/install.sh --check
```

This runs only the health check and changes nothing. It spends one small model call.

It checks:

- the venv;
- the data root and its three stores;
- that the service answers and takes its token;
- one embedding, as the service makes them;
- that the service is active and both timers are enabled;
- that a unit finds `claude` (`thinker.claude_exe`, else systemd's PATH);
- the plugin;
- one tiny `claude -p` call.

A full install and a re-run end with the same check.

Its output is what a bug report needs ([CONTRIBUTING.md](../CONTRIBUTING.md)).

## Ollama

memory-layer needs Ollama for one thing: the embedding model.

| What | Value | Setting |
|---|---|---|
| The model | `qwen3-embedding:0.6b` | `embeddings.model` |
| The address | `http://127.0.0.1:11434` | `embeddings.ollama_url` |
| Kept loaded for | 24 hours | `embeddings.keep_alive` |

Every call asks Ollama to keep the model loaded for that long, so a message never waits for a reload.

On Linux Ollama usually runs as a system service:

```bash
systemctl status ollama
journalctl -u ollama
```

### Without Ollama

Nothing can be embedded:

- The push hook pushes nothing rather than hold a message up. It waits at most 5 seconds.
- `recall` and `remember` say Ollama is down.
- Ingest stops until the next run.

### Pin a version that works

Pin a version rather than letting Ollama update itself. A release can drop support for an older GPU.

```bash
curl -fsSL https://ollama.com/install.sh | OLLAMA_VERSION=<v> sh
```

After any Ollama change, check that `ollama list` shows `qwen3-embedding:0.6b` and that the tests pass.

### The local thinker

The local thinker (`thinker.backend = "local"`) needs a second model, `memory-qwen3-4b`. Build it from the
Modelfile:

```bash
ollama create memory-qwen3-4b -f ollama/memory-qwen3-4b.Modelfile
```

Only if wanted: by default every model call goes through `claude -p`.

### Changing the embedding model

Changing the embedding model means re-embedding every memory. There is no tool for that yet.

## Setup notes

**The data root** is the live memory.

- Keep it on an encrypted disk, readable by its user only.
- Never edit it by hand.
- `data_root.py` never creates a missing one. A missing data root means no memory, not a new empty one.
- Only naming it in `MEMORY_LAYER_DATA` makes one. `scripts/install.sh` does that once, when there is
  none. The tests do, each in a temp folder.

**The venv** is `~/.local/share/memory-layer/venv`.

- `scripts/install.sh` builds it from the system Python (3.12 or newer) and the lockfile's packages.
- The system `python3` runs the hooks on a machine with only the plugin.
- The system `python3` fails the store tests.

**The clone** can live anywhere.

- The units carry its path, written into them by `scripts/night/install-units.sh`.
- A clone that moved needs `bash scripts/install.sh` again. That also points the plugin at the new folder.

**`claude` on the units' PATH.**

- The worker and the night find `claude` on the service PATH.
- `thinker.claude_exe` in `settings.toml` names it when it isn't there.
- `~/.local/bin/claude`, where Claude Code's own installer puts it, is found without either.

**Line endings:** `.gitattributes` stores LF.

**The client's own memory.**

- With Claude Code's auto memory off (`autoMemoryEnabled: false`), memory-layer is the only memory.
- memory-layer never changes that setting itself.

**Project names.**

- Claude Code files a project under a folder named from its path, for example
  `-home-<user>-Work-my-project`.
- `moments project='my-project'` matches part of the name, so a project that moved is still found.

## Windows

Untested, and nothing installs it there: the units are systemd's.

The code has a few Windows paths left (the night starts the Ollama app if it isn't answering), but nothing
there is kept working.

## Where to look

| Part | Code | Tests |
|---|---|---|
| The night | `memory_layer/night.py`, `finder.py`, `repeats.py`, `still_true.py`; the morning line is `memory.night_line` | `scripts/night_test.py`, `finder_test.py`, `repeats_test.py`, `still_true_test.py` |
| The worker and ingest | `memory_layer/worker.py`, `ingest.py` | |
| The units | `scripts/night/` (`install-units.sh`, the service, the two timers) | |
| The data root | `memory_layer/data_root.py` | |
| Backups | `scripts/snapshot_stores.py` | |
| Every test | | `scripts/run_tests.py` |
