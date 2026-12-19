# memory-layer

Claude's long-term memory for Claude Code: one SQLite store of moments, facts, threads and notes, local
embeddings through Ollama, an MCP service, a plugin whose hooks capture every session, a worker that turns
each stretch into a moment and its facts, and a night run; every change is applied at once, logged and
undoable. How it works: `docs/design.md` first.

## Run and test

- Python 3.12 or newer, packages pinned (`requirements.lock.txt`, resolved from `requirements.in`), in `~/.local/share/memory-layer/venv`.
  The system `python3` fails the store tests on imports; use the venv. Install: `scripts/install.sh`.
- All tests: `scripts/run_tests.py` (`-v` for full output), after changing the server, store, parser,
  ingest, hooks, skills or the night run. Operating it (service, worker, night, Ollama): `docs/daily-use.md`.

## Ways to hurt yourself here

- The data root is the live memory (`~/.local/share/memory-layer/data`, `docs/spaces-split.md`). Never edit
  it by hand. Every test points `MEMORY_LAYER_DATA` at a temp folder; a new test must too. Nothing creates
  a data root on its own (`memory_layer/data_root.py`), so a wrong path can't start an empty second memory.
- The hooks run on every message and tool call in every project, and a plugin installed from a folder runs
  from that folder: a saved change to a hook, `data_root.py` or `memory.py` runs in every session at once.
  Build risky changes in a git worktree. A hook must never break a session: errors exit 0 quietly.
- A `claude -p` test run needs `MEMORY_LAYER_OFF=1`, or it is remembered as a session.
- Server changes apply after `systemctl --user restart memory-service`.
- Never commit memory data, transcripts, SQLite files or local config.

## Design rules the code depends on (reasons in `docs/design.md`)

- Memories fade and come back with use; none is deleted while it is built. Superseded facts stay, linked to
  what replaced them. One living data root; a restore replaces, never merges.
- Embeddings stay local. The night's thinking goes through `claude -p`; one model call per read of the
  same input (still-true's second look reads the machine, not the same input). A session's summary is written by the model that had the session; every memory records its
  writer.
- What memory changes on its own is applied at once, logged and undoable; the rule for what to keep is in
  the call that writes it, not in a second call (`docs/changes.md`).
- The moment is the memory, the transcript the record: one converted copy per session id, kept by the
  service; recall adds a few dated passages from other sessions (`docs/service.md`, "The index").
- memory-layer never changes a client's own memory setting.

## Layout

- `memory_layer/`: `memory.py` the store; `server.py` the MCP tools, `service.py` them over HTTP (`/push`,
  `/wake`, `/start-here`, `/turns`, `/note`); `settings.py` the data root's `settings.toml`, `config.py` the rest;
  `thinker.py` the model calls; `convert.py` (client) and `turns.py` (service) each session's copy;
  `transcript.py`, `summarize.py`, `ingest.py`, `worker.py`, `stretch_facts.py`, `open_edits.py` stretches into
  moments, facts and start-here Open-list edits; `finder.py`, `repeats.py`, `still_true.py`, `night.py` the night run; `passages.py`,
  `transcript_index.py` exact words; `notes.py`, `notes_import.py`, `note_files.py` notes and files; `dashboard.py`,
  `dashboard_http.py`, `dashboard_ui/` the dashboard at `/ui`, `dashboard_write.py` its undo and decide.
  Hooks: `wake_client.py`, `start_here_client.py`, `push_client.py`, `tool_call_hook.py`, `archive_transcript.py`.
- The repo is the Claude Code plugin: `.claude-plugin/`, `hooks/`, `skills/` (`docs/plugin.md`,
  `scripts/install_plugin.sh`).
- `scripts/`: `install.sh` the installer (`--check` the health check), tests, `run_tests.py`, `night/`
  (systemd units), tools. `templates/`: the commented settings file, the starter rules note. `ollama/`: the local
  model's Modelfile. `docs/`: how each part works and why.

## Before you call it done

- Tests pass; `docs/` say how it works now.
- Before building a change meant to improve behaviour, replay it on real sessions or logs and give the
  numbers. A commit to `memory_layer/`, `skills/` or `templates/settings.toml` needs a line
  `Replay: <what, result>` or `Replay: none, <why>` (`scripts/check_replay.py`; a fresh clone installs it
  as the commit-msg hook with `--install`).
- This file holds what's true now, in short lines: replace, don't append, keep it under about 80 lines.
