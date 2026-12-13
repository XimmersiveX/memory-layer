# Using memory-layer day to day

What happens on its own, what to ask the assistant, and how to run and repair it. Today that means Claude
Code sessions with the plugin, on Linux, with the memory service and two timers as systemd user units.
Why things are this way: [design.md](design.md). How each part works: the docs linked below.

**The data root** is `~/.local/share/memory-layer/data`, outside the repo (`MEMORY_LAYER_DATA` overrides;
`memory_layer/data_root.py`, [spaces-split.md](spaces-split.md)). Inside it:

- `settings.toml` and `spaces.toml`;
- one folder per space: `memory/` (`store.db`, `transcripts/`), `personal/` (`store.db` for notes,
  `files/`), `library/` (`store.db` for outside sources);
- `system/`: the logs (`pushes.jsonl`, `searches.jsonl`, `wakes.jsonl`, `turns.jsonl`, `wrapups.jsonl`,
  `hook_calls.jsonl`, `thinker_calls.jsonl`, `still_true.jsonl`, `stretch_facts.jsonl`), `service.token`,
  `night.json`, `night_runs.jsonl`, the locks and `handoff/`;
- `lab/`: experiments and evidence, never read by the memory itself.

**Backups** live outside the data root. `scripts/snapshot_stores.py <data root> <dest>` copies every store
safely (SQLite's backup API, then `integrity_check`); a file-level copy of the rest must leave out the raw
`store.db`, `-wal` and `-shm` files.

## What happens on its own

- **Every session starts with the rules and the wake note** ([wake-and-rules.md](wake-and-rules.md)):
  first the rules note (`wake.rules_note`, `how-we-work.md` by default), then what memory holds about the
  folder the session opens in: its last session, what that session handed on (only for the first session
  opened in the folder since), the project's open threads, and dated threads from any project that are
  due within a week. In the home project (`wake.home_project`) it also shows last night's run. Another
  project's news comes when asked for. It is a snapshot as of the last wrap-up or ingest.
- **Every session is saved.** After each reply and when a session ends, the session's new lines go to the
  memory service, converted and with secrets redacted on the client's machine first; the service keeps
  one copy per session ([service.md](service.md), "Transcripts"). If the service is down nothing is lost:
  the client's own file waits, and the next reply or session start sends the rest. Clearing or deleting a
  session in the client loses nothing. A `claude -p` run started with `MEMORY_LAYER_OFF=1` is left out:
  every hook does nothing for it.
- **Memories are pushed** ([search-and-push.md](search-and-push.md)): every message the user sends is
  searched and logged, and up to 3 memories that match it well (`push.max`) are handed to the assistant
  with the message. Short messages (under 4 words), slash commands, greetings and wrap-up requests are
  skipped, and a memory pushed into a session isn't pushed into it again for 30 minutes. In feedback mode
  (`feedback.mode`, off by default) the assistant names each push in a line so the user can judge it.
- **The assistant checks memory** when a topic might have history (`recall`), and saves things worth
  keeping (`remember`).
- **A moment for every stretch of work.** The worker (every 10 minutes) writes a first-person moment for
  each stretch of a session that wasn't wrapped up, once it has been quiet for the stretch gap
  (`capture.stretch_gap`, 30 minutes) or the session ended ([stretches.md](stretches.md)). The same call
  writes the facts worth keeping, under the rule for what belongs in memory, and they are saved at once,
  logged and undoable ([changes.md](changes.md)).
- **Memories fade** when unused and come back when used ([design.md](design.md) §3). None is deleted. The
  kind of fact sets the starting pace: lessons and corrections fade slowest (a 90-day half-life),
  decisions and plain facts 15, plans and done news 5. What keeps coming up stays strong; once it stops,
  even the most-used memory goes quiet in about 7 months (meaningful ones in a few years). If something
  should last no matter what, say "remember this as meaningful". A project's plans live in the project's
  own docs, so a plan fading fast in memory loses nothing.

## Asking

- **"Where did we leave off?" / "What did we do today?"** The assistant lists the newest sessions by date
  instead of searching (`moments` with no query). Narrow it to today or yesterday, or to a project ("the
  latest sessions in <project>").
- **"What's still open?" / "What's left for <project>?"** Lists open threads, each with a short id
  (`threads`). Say "that's done" (or "drop that") and the assistant closes it. A thread nobody mentions
  for about five weeks goes quiet and drops off the list without being marked done ("show quiet threads
  too" brings those back). A project's own open work stays in its hand-over, not in threads.
- **"What do you remember about X?"** A search of warm memories (`recall`). If something should be known
  and isn't found ("we talked about this before"), the assistant searches cold memories too (`recall`
  with `jog`).
- **"Review memory"** goes over what memory changed on its own in the last 7 days: facts kept from
  stretches, lessons linked, merges, stale facts sorted, settings changed. Each can be undone; nothing
  waits for an answer (`review`).

## The habits

### 1. Say "wrap up" at the end of sessions worth keeping (optional)

The assistant writes its own first-person memory of the conversation (a moment), the lasting facts, open
threads and a hand-over for the next session in that folder (`wrap_up`, the `memory-wrap-up` skill).
**It's optional:** a session that just stops gets its moment from the worker within about 40 minutes
(the stretch gap, then the next worker run), and the next session in the same folder gets that moment's
open items as "Left open last time" (at most 4) instead of a hand-over. The reply says "Filed under
<folder>. Written by <model>."

- **In a project folder**, the project's own hand-over is updated first; wrap-up never replaces it. Facts
  go into memory only when something personal or cross-project came up. A coding project's facts belong
  in the project: how to work on the code in `AGENTS.md`, status and decisions in its notes in the store.
- **A wrap-up covers everything since the last wrap-up.** Moments the worker already wrote for that part
  are kept, superseded by the wrap-up's moment and linked to it. Turns after it start a new stretch.
- **Wrap up before the context fills**, since wrap-up needs some room.
- **Wrap-up is also when the assistant can keep something for itself** (`claude_keeps`). It's often
  empty, and that's fine.

### 2. When a memory is wrong, say so

Memories are visible when the assistant uses them: the `recall` and `moments` tool calls can be expanded,
and pushes are in the message's context. Say "that's wrong, it's Y" (or "that changed"). The assistant
replaces the fact (`remember` with `replaces`): the old one goes cold and stays linked to the correction,
and the replace is logged, so `review` can undo it. If a moment is wrong, ask for it to be fixed.

### 3. When the detail is missing, the transcript has it

A moment keeps the gist; the session's transcript keeps every word. Every `recall` ends with two short,
dated passages from other sessions' transcripts, so details the summaries dropped come up on their own.
Ask "what exactly did we say about X" or "look it up in the transcript", and the assistant calls
`passages` with the moment's or fact's id (the best-matching places in that session, with the turns
either side), or with no id to search every session. It searches what was said, not tool output.

The index behind this (`cache/transcript_index.db`) is the service's: built at its first start (about 9
minutes for a few hundred sessions; recall works meanwhile), then kept current as sessions arrive (a
session's newest turn is found once the next one starts or the session ends). To
rebuild it, stop the service, delete the file and start it again. `recall.transcript_passages = 0` in
`settings.toml` turns the passages off.

### 4. Notes are in the store

Each project's `start-here.md`, `ideas.md` and `history.md`, the wiki and the rules note live in the store
with every revision: outside sources in `library/`, the rest in `personal/`
([one-store.md](one-store.md); which note goes where: [notes.md](notes.md)). The assistant reads them with `notes_read` and changes them with
`notes_edit`; there are no file copies. A project's git-ignored `notes/` link points at its files folder,
`personal/files/<project>/` (fixtures, tools, design files; `memory_layer/note_files.py`). A Markdown
note written there by mistake is taken into the store by the worker within 10 minutes and the file
deleted. `notes_history` shows who changed what and why, and restores any revision.

### 5. Settings

`settings.toml` in the data root holds what can be changed: the user's name, the models, the push
cut-offs and how many, feedback mode, the stretch gap, fading. Edit it by hand, or ask the assistant to
change one (the `settings` tool, logged and undoable). A few can only be set by hand: the `claude`
program's path, the embeddings address and model, the service's host and port.
[settings.md](settings.md); the commented template is `templates/settings.toml`.

## The night

`python -m memory_layer.night` (`memory_layer/night.py`) runs at 03:00 from the systemd user timer
`memory-night` (`scripts/night/`, installed by `install-units.sh`). In order:

1. **Ollama:** checked. If it isn't answering, ingest is skipped and the night is recorded as stopped; the
   later steps still run.
2. **Ingest:** a catch-up for any stretch the worker didn't get to, moments and facts as the worker makes
   them ([stretches.md](stretches.md)).
3. **The finder** (`finder.py`, no model call): a resumed session's two moments, found by their shared
   message ids, are merged; at most 5 a night.
4. **Repeats** (`repeats.py`): if lessons were saved since the last check, one model call reads the new
   ones against all live lessons and links those that are one mistake made again; each link opens a
   thread for a stronger fix.
5. **Still-true** (`still_true.py`, [sorting.md](sorting.md)): old facts that hold how something stood,
   read against newer memories; stale ones are rewritten as dated history or retired.
6. **The morning line:** `system/night.json`, shown in the home project's wake note as "**Last night
   (...):** ..." for 36 hours, and a line in `system/night_runs.jsonl`. It counts the new moments, the
   changes applied since the night before (the worker's included), and the model calls and tokens used.

Every change is applied at once, logged and undoable with `review(undo=[id])` ([changes.md](changes.md)).

- **Once a night:** a run that finished today isn't repeated (`--force` runs anyway); `system/night.lock`
  keeps a hand run and the timer from overlapping. The timer doesn't catch up at boot, so it never
  competes for the GPU; a missed night is caught up the next night, since ingest and the finder pick up
  everything not yet done and strength is calculated from dates.
- **One ingest at a time** (`system/ingest.lock`): the worker skips its run if one is going; the night's
  waits for a worker's to finish.
- **A step that fails** is named in the line, and the later steps still run. If the model or Ollama can't
  answer, ingest stops cleanly and the next run picks up the rest. A session that fails on its own (its
  summary, its facts, reading its file) while the model does answer is counted as failed and tried again
  20 hours later (`INGEST_RETRY_HOURS`); after 3 failed tries (`INGEST_MAX_TRIES`) it is given up until
  its file changes. The night line counts both.

**Ingest by hand:** `~/.local/share/memory-layer/venv/bin/python -m memory_layer.ingest`. It needs the
`claude` command signed in and Ollama running, and prints one line per stretch: `NEW` (a session's first
moment), `NEXT` (a later stretch), `TAIL` (a later stretch too small for a moment of its own), `WAIT` (the
session changed within the stretch gap; run from inside a session, that session always shows it), `FAIL`
and `GAVE UP` (above), `STOP` (the model or Ollama couldn't be reached; nothing is lost). `--dry-run`
lists what would be processed, `--only <session id prefix>` takes one session, `--thinker local` uses the
local model for one run.

## Where memory works

- **Works:** Claude Code sessions on a machine with the plugin, in any project: the CLI, the desktop
  app's Code tab, or another front end that runs Claude Code sessions.
- **Doesn't:** the phone app, claude.ai in a browser, voice, the desktop app's chat tab, and any other
  assistant ([clients.md](clients.md)).
- **Memory stays local:** the service listens on `127.0.0.1` and is never exposed to the internet as a
  remote connector.

## After changing the code

The tools, the push and the wake note run in the memory service ([service.md](service.md)), so a code
change takes effect when it restarts: `systemctl --user restart memory-service` (or
`bash scripts/night/install-units.sh`, which also installs the units). Hooks, the worker and the night
run start fresh each time. Logs: `journalctl --user -u memory-service` (and `-u memory-worker`,
`-u memory-night`).

If the service is stopped, the client shows memory-layer's tools as failed, the push hook does the push
itself (slower, same result) and the wake hook builds the note itself. `via` in `system/pushes.jsonl` says
which path ran (`service`, `fallback`, `hook`); many `fallback` lines mean the service is down or
refusing the token.

The client reaches the service through the plugin ([plugin.md](plugin.md)), whose `token` setting holds
the service's token. If `system/service.token` is ever lost (a restore without it), the service makes a
new one and every call is refused until the plugin has it: run `bash scripts/install_plugin.sh` again (it
fills the setting in from the token file), or `/plugin configure memory-layer@memory-layer`.

Run all the tests after changing the server, store, parser, ingest, hooks, skills or the night run:
`scripts/run_tests.py` with the venv's Python. A commit to `memory_layer/`, `skills/` or the settings
template needs a `Replay:` line in its message (`scripts/check_replay.py`; a fresh clone installs the
check with `--install`).

## What it costs

Embeddings are local and free. The writing is not: the worker (a moment and its facts for each stretch
that went quiet) and the night run (repeats, the still-true pass) call the model through `claude -p`, on
the plan the `claude` command is signed in to. Nothing is called for a session that didn't change.

- On the one machine this runs on, an ordinary working day is about 15 calls and 120,000 tokens read
  (cache reads and writes included), 15,000 written; a quiet day 3 calls, a long one 26.
- The morning line in the wake note gives the calls and tokens since the night before. Every call is a
  line in `system/thinker_calls.jsonl`: time, model, purpose, tokens, seconds.
- When the sign-in ends the calls fail, and each session waits for its next try; `claude auth status`
  shows when that is.
- `thinker.backend = "local"` does the writing with a local model through Ollama instead, for free
  ([settings.md](settings.md)).

## Updating and removing

**Updating:** `git pull` in the clone, then `bash scripts/install.sh`. It reinstalls the packages if
`requirements.lock.txt` changed, rewrites the units, restarts the service, reinstalls the plugin and ends
with the health check ([Checking an install](#checking-an-install)). The data root is left as it is: a
store gains its new columns when it is next opened, and nothing else has to be run.

**Removing:**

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

That leaves the clone and the data root. The data root (`~/.local/share/memory-layer/data`) is the memory
itself: delete it only when the memory should be gone, since nothing else holds a copy unless you made a
backup.

## Checking an install

`bash scripts/install.sh --check` runs only the health check and changes nothing. It checks the venv, the
data root, that the service answers and has made its token, one embedding as the service makes them, that the service is active
and both timers are enabled, that a unit finds `claude` (`thinker.claude_exe`, else systemd's PATH), the
plugin, and one tiny `claude -p` call, so it spends one small model call. A full install and a re-run end with the same check. Its output is what a bug report needs
([CONTRIBUTING.md](../CONTRIBUTING.md)).

## Ollama

memory-layer needs Ollama for one thing, the embedding model `qwen3-embedding:0.6b` (`embeddings.model`),
reached at `http://127.0.0.1:11434` (`embeddings.ollama_url`). Every call asks Ollama to keep the model
loaded for 24 hours (`embeddings.keep_alive`), so a message never waits for a reload.

- **Without Ollama** nothing can be embedded: the push hook pushes nothing rather than hold a message up
  (it waits at most 5 seconds), `recall` and `remember` say Ollama is down, and ingest stops until the
  next run.
- **Pin a version that works** rather than letting Ollama update itself
  (`curl -fsSL https://ollama.com/install.sh | OLLAMA_VERSION=<v> sh`): a release can drop support for an
  older GPU. After any Ollama change, check that `ollama list` shows `qwen3-embedding:0.6b` and that the
  tests pass.
- **The local thinker** (`thinker.backend = "local"`) needs a second model, `memory-qwen3-4b`, built from
  `ollama/memory-qwen3-4b.Modelfile` (`ollama create memory-qwen3-4b -f ollama/memory-qwen3-4b.Modelfile`).
  Only if wanted: by default every model call goes through `claude -p`.
- **Changing the embedding model** means re-embedding every memory; there is no tool for that yet.

On Linux Ollama usually runs as a system service: `systemctl status ollama`, logs `journalctl -u ollama`.

## Setup notes

- **The data root** is the live memory. Keep it on an encrypted disk, readable by its user only, and
  never edit it by hand. `data_root.py` never creates a missing one, so a missing data root means no
  memory, not a new empty one; only naming it in `MEMORY_LAYER_DATA` makes one (`scripts/install.sh` does,
  once, when there is none; the tests do, each in a temp folder).
- **The venv:** `~/.local/share/memory-layer/venv`, built by `scripts/install.sh` from the system Python
  (3.12 or newer) and the lockfile's packages. The system `python3` runs the hooks on a machine with only
  the plugin, and fails the store tests.
- **The clone** can live anywhere. The units carry its path, written into them by
  `scripts/night/install-units.sh`; a clone that moved needs `bash scripts/install.sh` again, which also
  points the plugin at the new folder.
- **`claude` on the units' PATH:** the worker and the night find `claude` on the service PATH;
  `thinker.claude_exe` in `settings.toml` names it when it isn't there. `~/.local/bin/claude`, where
  Claude Code's own installer puts it, is found without either.
- **Line endings:** `.gitattributes` stores LF.
- **The client's own memory:** with Claude Code's auto memory off (`autoMemoryEnabled: false`),
  memory-layer is the only memory. memory-layer never changes that setting itself.
- **Project names:** Claude Code files a project under a folder named from its path (for example
  `-home-<user>-Work-my-project`); `moments project='my-project'` matches part of the name, so a project
  that moved is still found.

## Windows

Untested, and nothing installs it there: the units are systemd's. The code has a few Windows paths left
(the night starts the Ollama app if it isn't answering), but nothing there is kept working.

## Where to look

- The night: `memory_layer/night.py`, `finder.py`, `repeats.py`, `still_true.py`; the morning line is
  `memory.night_line`. Tests: `scripts/night_test.py`, `finder_test.py`, `repeats_test.py`,
  `still_true_test.py`.
- The worker and ingest: `memory_layer/worker.py`, `ingest.py`.
- The units: `scripts/night/` (`install-units.sh`, the service, the two timers).
- The data root: `memory_layer/data_root.py`; backups: `scripts/snapshot_stores.py`.
- Every test: `scripts/run_tests.py`.
