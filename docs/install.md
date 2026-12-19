# Installing

What `scripts/install.sh` checks and does, what it leaves alone, and where things end up.

The short version is in the [README](../README.md#quick-start).

## Requirements

| What | Detail |
|---|---|
| Linux | With systemd user units. Windows is untested. |
| Python | 3.12 or newer with `venv` and `ensurepip` (tested on 3.12, 3.13 and 3.14). The packages are pinned in `requirements.lock.txt`, resolved from what the code imports (`requirements.in`, which says how to refresh it). |
| [Ollama](https://ollama.com) | With the embedding model `qwen3-embedding:0.6b` ([daily-use.md](daily-use.md#ollama)). |
| Claude Code | Signed in, with `claude` on the PATH. |
| curl | For the installer. |

Claude Code has two jobs here:

- It is the client.
- The worker and the night run write through `claude -p`, so they use your Claude plan.

What that costs: on the one machine this runs on, an ordinary working day is about 10 model calls and
80,000 tokens read. Each morning's wake note gives the count ([daily-use.md](daily-use.md#what-it-costs)).

## What the installer does

```bash
git clone https://github.com/XimmersiveX/memory-layer.git       # into any folder
cd memory-layer
bash scripts/install.sh                  # --name NAME to skip the name question
```

### It checks first

The installer changes nothing until every requirement is met:

- Linux;
- a systemd user session;
- Python 3.12 or newer with `venv` and `ensurepip`;
- `curl`;
- `claude` on the PATH and signed in;
- Ollama answering.

It lists everything missing at once, each with its fix. It installs neither Ollama nor Claude Code.

### Then it installs

1. **The venv.** Built in `~/.local/share/memory-layer/venv` from the system Python and the lockfile.
2. **The embedding model.** Pulls `qwen3-embedding:0.6b` if Ollama doesn't have it.
3. **The data root.** If there is none, the installer:
   - creates `~/.local/share/memory-layer/data`;
   - copies the settings template into it;
   - asks how the prompts should name you;
   - adds a short starter rules note (yours to change).

   An existing data root is never touched.
4. **The units.** Installs the service, the worker and the night timer as systemd user units, with the
   clone's path in them.
5. **The plugin.** Installs the Claude Code plugin (`scripts/install_plugin.sh`): the MCP tools, the
   hooks, the skills.
6. **The health check.** The install ends with it.

### Running it again

It is safe to run again. A second run:

- reinstalls the packages if the lockfile changed;
- rewrites the units and restarts the service;
- reinstalls the plugin;
- leaves the data root as it is;
- ends with the same check.

To run only the check, and change nothing:

```bash
bash scripts/install.sh --check
```

More: [daily-use.md](daily-use.md#checking-an-install).

## Where things end up

### The data root

- It is `~/.local/share/memory-layer/data`, never in the repo.
- It is the live memory: keep it on an encrypted disk and never edit it by hand.
- With no data root the store refuses to open and the hooks do nothing. A wrong path can't begin a second,
  empty memory unnoticed.

### Settings

Settings are in the data root's `settings.toml`:

- your name as the prompts use it;
- the models;
- the push cut-offs;
- fading.

More: [settings.md](settings.md).

### The plugin

- New sessions pick the plugin up.
- Another machine needs only the plugin, pointed at the service.

More: [plugin.md](plugin.md).

### What to read next

- Running it, the night, Ollama, what to do after a code change: [daily-use.md](daily-use.md).
- Updating it and taking it off a machine: [daily-use.md](daily-use.md#updating-and-removing).

## Tests

```bash
~/.local/share/memory-layer/venv/bin/python scripts/run_tests.py      # -v for each test's full output
```

- Each test uses its own throwaway data folder. The live memory is never touched.
- Most need Ollama running.
