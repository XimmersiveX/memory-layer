# Installing

What `scripts/install.sh` checks and does, what it leaves alone, and where things end up. The short
version is in the [README](../README.md#quick-start).

## Requirements

- Linux with systemd user units. Windows is untested.
- Python 3.12 or newer with `venv` (tested on 3.12, 3.13 and 3.14); the packages are pinned in
  `requirements.lock.txt`.
- [Ollama](https://ollama.com) with the embedding model `qwen3-embedding:0.6b`
  ([daily-use.md](daily-use.md#ollama)).
- Claude Code, signed in, with `claude` on the PATH. It is the client, and the worker and the night run
  write through `claude -p`, so they use your Claude plan: on the one machine this runs on, an ordinary
  working day is about 15 model calls and 120,000 tokens read. Each morning's wake note gives the count
  ([daily-use.md](daily-use.md#what-it-costs)).

## What the installer does

```bash
git clone https://github.com/XimmersiveX/memory-layer.git       # into any folder
cd memory-layer
bash scripts/install.sh                  # --name NAME to skip the name question
```

It checks first and changes nothing until every requirement is met: Linux, a systemd user session,
Python 3.12 or newer with `venv`, `claude` on the PATH and signed in, Ollama answering. It lists
everything missing at once, each with its fix. It installs neither Ollama nor Claude Code. Then it:

1. builds the venv in `~/.local/share/memory-layer/venv` from the system Python and the lockfile;
2. pulls the embedding model `qwen3-embedding:0.6b` if Ollama doesn't have it;
3. creates the data root `~/.local/share/memory-layer/data` if there is none, copies the settings
   template into it, asks how the prompts should name you, and adds a short starter rules note (yours to
   change); an existing data root is never touched;
4. installs the service, the worker and the night timer as systemd user units, with the clone's path in
   them;
5. installs the Claude Code plugin (`scripts/install_plugin.sh`): the MCP tools, the hooks, the skills;
6. ends with a health check.

It is safe to run again. A second run reinstalls the packages if the lockfile changed, rewrites the units
and restarts the service, reinstalls the plugin, leaves the data root as it is, and ends with the same
check. `bash scripts/install.sh --check` runs only the check and changes nothing
([daily-use.md](daily-use.md#checking-an-install)).

## Where things end up

- The data root is `~/.local/share/memory-layer/data`, never in the repo. It is the live memory: keep it
  on an encrypted disk and never edit it by hand. With no data root the store refuses to open and the
  hooks do nothing, so a wrong path can't begin a second, empty memory unnoticed.
- Settings are in the data root's `settings.toml`: your name as the prompts use it, the models, the push
  cut-offs, fading ([settings.md](settings.md)).
- New sessions pick the plugin up. Another machine needs only the plugin, pointed at the service
  ([plugin.md](plugin.md)).
- Running it, the night, Ollama, what to do after a code change: [daily-use.md](daily-use.md).
- Updating it and taking it off a machine: [daily-use.md](daily-use.md#updating-and-removing).

## Tests

```bash
~/.local/share/memory-layer/venv/bin/python scripts/run_tests.py      # -v for each test's full output
```

Each test uses its own throwaway data folder; the live memory is never touched. Most need Ollama running.
