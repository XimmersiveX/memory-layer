# Using memory-layer day to day

How it runs: Claude Code sessions (the Desktop app's Code tab, T3 Code or the CLI) on Linux, with the
memory service and timers as systemd user units. Why things are this way: `docs/design.md`. How each part
works: the docs it links to.

**`data/` below means the data root:** `~/.local/share/memory-layer/data`, outside the repo (the code's
default; `MEMORY_LAYER_DATA` overrides). Inside it (`memory_layer/data_root.py`, `docs/spaces-split.md`):
`settings.toml` and `spaces.toml`; one folder per space (`memory/store.db` and `memory/transcripts/`,
`personal/store.db` for notes and `personal/files/`, `library/store.db` for sources); `system/` for the logs
(`pushes.jsonl`, `searches.jsonl`, `wakes.jsonl`, `turns.jsonl`...), `service.token`, `night.json` and
`handoff/`; `lab/` for experiments and evidence (the repo's git-ignored `lab` link points there).
**Backups** live outside the data root: `scripts/snapshot_stores.py <data root> <dest>` copies every store
safely (SQLite's backup API, then `integrity_check`); a file-level copy of the rest must leave out the raw
`store.db`, `-wal` and `-shm` files.

## What happens on its own

- **Every session starts with the rules and the wake note** (`docs/wake-and-rules.md`): first how-we-work,
  then what memory holds about the folder the session opens in: its last session, the hand-over the last
  wrap-up there left (only for the first session opened in that folder since), its open threads, and dated
  threads due within a week from any project; in memory-layer also last night's run.
  Another project's news comes when asked for. It's a snapshot as of the last wrap-up or ingest.
- **Every session is saved.** After each reply and when a session ends, the session's new lines go to the
  memory service, converted and with secrets redacted on this machine first; the service keeps one copy
  per session (`docs/service.md`, "Transcripts"). If the service is down nothing is lost: Claude Code's own
  file waits, and the next reply or session start sends the rest. Clearing or deleting a session loses
  nothing. A `claude -p` run started with `MEMORY_LAYER_OFF=1` is left out: every hook does nothing for it.
- **Memories are pushed** (`docs/search-and-push.md`): every message you send is searched and logged, and
  up to 3 memories that match it well (`push.max`) are handed to Claude with the message. Short messages,
  greetings and wrap-up requests are skipped. In feedback mode (`feedback.mode`, off by default) Claude
  names each push in a line so you can judge it.
- **Claude checks memory** when a topic might have history (`recall`), and saves things worth keeping
  (`remember`).
- **A moment for every stretch of work.** The day worker (every 10 minutes) writes a first-person moment
  for each stretch of a session that wasn't wrapped up, once it has been quiet 30 minutes or the session
  ended (`docs/stretches.md`). The same call writes the facts worth keeping, under the rule for what
  belongs in memory, and they are saved at once, logged and undoable (`docs/changes.md`).
- **Memories fade** when unused and come back when used. Nothing is deleted. The kind of fact sets the
  starting pace: lessons and corrections fade slowest (90 days), decisions and plain facts 15, plans and
  done news 5. What keeps coming up stays strong; once it stops, even the most-used memory goes quiet in
  about 7 months (meaningful ones in a few years). If something should last no matter what, say "remember
  this as meaningful". Project plans live in the project's docs, so a plan fading fast in memory loses
  nothing.

## Asking

- **"Where did we leave off?" / "What did we do today?"** Claude lists the newest sessions by date instead
  of searching. Narrow it to today or yesterday, or to a project ("the latest sessions in <project>").
- **"What's still open?" / "What's left for <project>?"** Lists open threads, each with a short id. Say
  "that's done" (or "drop that") and Claude closes it. A thread nobody mentions for about five weeks goes
  quiet and drops off the list without being marked done ("show quiet threads too" brings those back). A
  project's own open work stays in its hand-over, not in threads.
- **"What do you remember about X?"** A search of warm memories. If something should be known and isn't
  found ("we talked about this before"), Claude searches cold memories too (`recall` with `jog`).
- **"Review memory"** goes over what memory changed on its own lately: facts kept from stretches, lessons
  linked, merges, stale facts sorted (each undoable; nothing waits for you).

## The habits

### 1. Say "wrap up" at the end of sessions worth keeping (optional)

Claude writes its own first-person memory of the conversation (a moment), the lasting facts, open threads
and a hand-over for the next session in that folder. **It's optional:** a session that just stops gets its
moment from the day worker within about 40 minutes, and the next session in the same folder gets that
moment's open items as "Left open last time" (at most 4) instead of a hand-over. The reply says "Filed under
<folder>. Written by <model>."

- **In a project folder**, the project's own hand-over is updated first; wrap-up never replaces it. Facts
  go into memory only when something personal or cross-project came up. A coding project's facts belong in
  the project: how to work on the code in `AGENTS.md`, status and decisions in its notes in the store, so
  the repo holds only what could be published.
- **Wrap up before the context fills**, since wrap-up needs some room.
- **Wrap-up is also when Claude can keep something for itself** (`claude_keeps`). It's often empty, and
  that's fine.

### 2. When a memory is wrong, say so

You see memories when Claude uses them: the `recall` / `moments` tool calls can be expanded, and pushes are
in the message's context. Say "that's wrong, it's Y" (or "that changed"). Claude replaces the fact
(`remember` with `replaces`): the old one goes cold and stays linked to the correction. If a moment is
wrong, ask Claude to fix it.

### 3. When the detail is missing, the transcript has it

A moment keeps the gist; the session's transcript keeps every word. Ask "what exactly did we say about X"
or "look it up in the transcript", and Claude calls `passages` with the moment's or fact's id: the
best-matching places in that session, with the turns either side, in a second or two.

### 4. Notes are in the store

Each project's `start-here.md`, `ideas.md` and `history.md`, the wiki and `how-we-work.md` live in the store
with every revision: sources in `library/`, the rest in `personal/`. Claude reads them with `notes_read` and
changes them with `notes_edit`; there are no file copies. A project's git-ignored `notes/` link points at its
files folder, `personal/files/<project>/` (fixtures, tools, design; `memory_layer/note_files.py`); bulky output
made again at will (screenshots, recordings) goes in the project's git-ignored `scratch/`, outside the backups.
A Markdown note written there by mistake is taken into the store by the worker within 10 minutes and the
file deleted. `notes_history` shows who changed what and why, and restores any revision.

### 5. Settings

`data/settings.toml` holds what can be changed: your name, the night's models, the push cut-offs and how
many, feedback mode, fading and more. Edit it by hand, or ask Claude to change one (the `settings` tool,
logged and undoable). Two can only be set by hand: the night's program and the embeddings address.
`docs/settings.md`; the commented template is `templates/settings.toml`.

## The night

`python -m memory_layer.night` (`memory_layer/night.py`) runs at 03:00 from the systemd user timer
`memory-night` (`scripts/night/`, installed by `install-units.sh`). In order: check Ollama, ingest (a
catch-up for anything the day worker didn't get to, with the keep pass's facts saved), the finder (no
language model; it finds a resumed session's two moments and merges them), repeats (lessons learned again,
linked), still-true (`docs/sorting.md`: old facts that hold how something stood, read against
newer memories; stale ones sorted, undoable), then the morning line:
`system/night.json`, shown in the wake note as "**Last night (...):** ...", and a line in
`system/night_runs.jsonl`. Every change is applied at once, logged and undoable with `review(undo=[id])`
(`docs/changes.md`).

- **Once a night:** a run that finished today isn't repeated (`--force` runs anyway); `system/night.lock`
  keeps a hand run and the timer from overlapping. The timer doesn't catch up at boot, so it never competes
  for the GPU; a missed night is caught up the next night, since ingest and the finder pick up everything
  not yet done and strength is calculated from dates.
- **A step that fails** is named in the line, and the later steps still run. If Claude or Ollama can't
  answer, ingest stops cleanly and the next run picks up the rest. A session the thinker can't summarize
  (but others it can) is counted as failed, and after `INGEST_MAX_TRIES` nights given up, until its file
  changes; the night line counts both.

**Ingest by hand:** `~/.local/share/memory-layer/venv/bin/python -m memory_layer.ingest`, or say "run
ingest". It needs the `claude` command signed in and Ollama running, and prints one line per session.
`WAIT` means the session changed in the last 30 minutes (run from inside a session, that session always
shows it); `STOP` means Claude or Ollama couldn't be reached; nothing is lost either way. `--thinker local`
uses the local model for one run.

## Where memory works

- **Works:** Claude Code sessions on a machine with the plugin, in any project: the Desktop app's Code tab,
  T3 Code, the CLI.
- **Doesn't:** the phone app, claude.ai in a browser, voice, and Desktop's chat tab.
- **Memory stays local:** the service is never exposed to the internet as a remote connector.

## After changing the code

The tools and the push run in the memory service (`docs/service.md`), so a code change takes effect when it
restarts: `systemctl --user restart memory-service` (or `bash scripts/night/install-units.sh`, which also
installs the units). Logs: `journalctl --user -u memory-service`. Hooks run fresh on every call. If the
service is stopped, Claude Code shows memory-layer as failed and the push hook does the push itself (slower,
same result); `via` in `system/pushes.jsonl` says which path ran (`service`, `fallback`, `hook`), and many
`fallback` lines mean the service is down or refusing the token.

Claude Code reaches the service through the plugin (`docs/plugin.md`), whose `token` setting holds the
token. If `system/service.token` is ever lost (a restore without it), the service makes a new one and every
tool call is refused until the plugin has it: `bash scripts/install_plugin.sh` again (it fills the setting in
from the token file), or `/plugin configure memory-layer@memory-layer`.

Run all the tests after changing the server, store, parser, ingest, hooks, skills or the night run:
`scripts/run_tests.py` (`AGENTS.md`, "Run and test"). A commit to `memory_layer/`, `skills/` or the settings
template needs its `Replay:` line (`AGENTS.md`, working rules; `scripts/check_replay.py`, which a fresh
clone installs with `--install`).

## Ollama

Ollama runs as a system service (`systemctl status ollama`, logs `journalctl -u ollama`), started at boot.
It loads a model on the first request and unloads it after 5 idle minutes. Pin a version that works
(`curl -fsSL https://ollama.com/install.sh | OLLAMA_VERSION=<v> sh`) rather than letting it update itself:
a release can drop support for an older GPU.

After any Ollama change, check `ollama list` shows `qwen3-embedding:0.6b` (the only model memory-layer needs
while it thinks with `claude -p`; `memory-qwen3-4b`, the `local` thinker, is built from `ollama/` only if
wanted), and that the tests pass. The fallback if Ollama stops working on the GPU: an older release, or
`llama-server` on Vulkan (`docs/design.md`).

## Setup notes

- **The data root** is the live memory. Keep it on an encrypted disk, readable by your user only.
  `data_root.py` never creates a missing store, so a missing data root means no memory, not a new empty one.
- **The venv:** `~/.local/share/memory-layer/venv`, Python 3.12, the lockfile's packages minus `pywin32`.
- **Line endings:** `.gitattributes` stores LF.
- **Claude Code's own auto memory should be off** (`autoMemoryEnabled: false`), so memory-layer is the only
  memory. memory-layer never changes that setting itself.
- **Project names:** Claude Code files a project under a folder named from its path (e.g.
  `-home-<user>-Work-memory-layer`); `moments project='memory-layer'` matches part of the name, so a project
  that moved is still found.

## Windows

Untested. `scripts/night/register-windows.ps1` registers the night run as a scheduled task.
