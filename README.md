# memory-layer

Long-term memory for Claude Code, kept as Claude's own: what happened in past sessions, what was decided,
what is still open, and notes it keeps across projects. Everything stays on your machine except what a
session reads into its own conversation.

- **One store.** SQLite: moments (one per session), facts (one sentence each), threads (open questions),
  notes (hand-overs, ideas, a wiki). Search vectors from a local embedding model through Ollama.
- **It captures every session.** A Claude Code plugin's hooks send each session's turns to the memory
  service; a worker turns finished sessions into moments and facts.
- **It brings back what matters.** A session starts with the rules and a wake note about its folder; each
  message gets the few memories that match it pushed into context; Claude can `recall`, `remember` and
  `wrap_up` through MCP tools.
- **It forgets like a mind.** Memories fade with time and come back with use; nothing is deleted while it
  is built. A night run merges duplicates, closes finished threads and checks what may no longer be true;
  a judge decides each change, and every change can be undone.

How each part works: `docs/design.md` first, then the rest of `docs/`.

## Requirements

- Linux with systemd user units (Windows: untested).
- Python 3.12 (`requirements.lock.txt`), Ollama with an embedding model (`docs/daily-use.md`, "Ollama").
- Claude Code (the CLI or the desktop app). The night run calls `claude -p`.

## Install

```bash
python3.12 -m venv ~/.local/share/memory-layer/venv
~/.local/share/memory-layer/venv/bin/pip install -r requirements.lock.txt
bash scripts/night/install-units.sh     # the service, the worker and the night timer (systemd user units)
bash scripts/install_plugin.sh            # the Claude Code plugin: MCP tools, hooks, skills
```

The units expect this clone at `~/Work/memory-layer`. The data lives in `~/.local/share/memory-layer/data`
(`MEMORY_LAYER_DATA` to move it), never in the repo. Nothing creates a data root on its own, so a wrong
path can't start a second, empty memory unnoticed; a setup script that makes the first one is not written
yet.
Settings: `templates/settings.toml` copied to the data root as `settings.toml` (`docs/settings.md`).
Another machine needs only the plugin, pointed at the service (`docs/plugin.md`).

## Tests

```bash
~/.local/share/memory-layer/venv/bin/python scripts/run_tests.py
```

Each test uses its own throwaway data folder. Most need Ollama running.

## Status

A working system used every day by one person, not yet packaged for others: there is no first-run setup
yet (the data root, the settings questions), and paths assume the layout above. Expect to read the docs.
