# memory-layer

One person's long-term memory of working with their AI coding assistant, kept on their own machine.

An assistant starts every session knowing nothing of the last one. memory-layer keeps what the sessions
leave behind: what happened, what was decided, what is still open, and the notes that span projects. It
gives the next session the part that matters. It holds what a project's own repo and docs don't: the
person, their preferences, decisions that cross projects, and the conversations themselves.

Today it works with Claude Code only ([Clients](#clients)).

## What it does for you

- **A session starts with a wake note.** The rules you set for every session, then what memory holds
  about the folder the session opens in: the last session there, what it handed on, open threads, and
  anything dated that is due.
- **Each message brings its memories.** Every message you send is searched against memory, and up to
  three memories that match it well are put into the assistant's context with the message. No tool call.
- **The assistant can look and save.** Tools to search (`recall`, which also brings a few dated passages
  of past sessions' own words), read past sessions (`moments`), find the exact words in a transcript
  (`passages`), save a fact (`remember`), list open threads (`threads`),
  close a session (`wrap_up`), and read and edit notes (`notes_read`, `notes_edit`, `notes_history`).
- **Nothing to keep track of.** Every session is captured as it goes. A stretch of work that goes quiet
  gets a short first-person summary (a moment) and the few facts worth keeping, written by the model
  that had the session. Saying "wrap up" gives a richer close, and is optional.
- **Memories fade and come back.** A memory nobody uses grows weaker and drops out of search; using it
  brings it back. Nothing is deleted. A corrected fact stays, linked to what replaced it.
- **Every change can be undone.** What memory changes on its own (facts saved from a stretch, duplicates
  merged, repeated lessons linked, stale facts sorted) is applied at once, logged, and can be taken back
  with `review`.
- **It stays local.** The stores, the transcripts and the search vectors are on your machine. What
  leaves it goes to the model you already work with: memories recalled into a conversation, and the
  session text the worker and the night run hand to the model to summarize.

Day to day: [docs/daily-use.md](docs/daily-use.md).

## How it works

```
 a session in the client (Claude Code with the plugin)
   │  session start      hook ── POST /wake ──▶ the rules and the wake note
   │  each message       hook ── POST /push ──▶ up to 3 matching memories
   │  tool calls         MCP ─── /mcp ────────▶ recall, remember, moments, wrap_up, notes, ...
   │  after each reply   hook ── POST /turns ─▶ one converted copy of the session, secrets redacted
   ▼
 the memory service: one local process (127.0.0.1:8730, a bearer token)
   │  SQLite stores: memories (moments, facts, threads), notes, sources
   │  search vectors: a local embedding model through Ollama
   ▼
 the worker, every 10 minutes: each stretch that went quiet ─▶ one model call ─▶ a moment and its facts
 the night run, 03:00: catch-up, merge a resumed session's two moments, link lessons learned again,
                       sort facts that went stale
 every change made without you: applied at once, logged, undoable
```

The design and its reasons: [docs/design.md](docs/design.md). Every doc: [docs/README.md](docs/README.md).

## Requirements

- Linux with systemd user units. Windows is untested.
- Python 3.12 or newer with `venv` (tested on 3.12, 3.13 and 3.14); the packages are pinned in
  `requirements.lock.txt`.
- [Ollama](https://ollama.com) with the embedding model `qwen3-embedding:0.6b`
  ([docs/daily-use.md](docs/daily-use.md#ollama)).
- Claude Code, signed in, with `claude` on the PATH. It is the client, and the worker and the night run
  write through `claude -p`, so they use your Claude plan: on the one machine this runs on, an ordinary
  working day is about 15 model calls and 120,000 tokens read. Each morning's wake note gives the count
  ([docs/daily-use.md](docs/daily-use.md#what-it-costs)).

## Install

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
([docs/daily-use.md](docs/daily-use.md#checking-an-install)).

- The data root is `~/.local/share/memory-layer/data`, never in the repo. It is the live memory: keep it
  on an encrypted disk and never edit it by hand. With no data root the store refuses to open and the
  hooks do nothing, so a wrong path can't begin a second, empty memory unnoticed.
- Settings are in the data root's `settings.toml`: your name as the prompts use it, the models, the push
  cut-offs, fading ([docs/settings.md](docs/settings.md)).
- New sessions pick the plugin up. Another machine needs only the plugin, pointed at the service
  ([docs/plugin.md](docs/plugin.md)).
- Running it, the night, Ollama, what to do after a code change: [docs/daily-use.md](docs/daily-use.md).
- Updating it and taking it off a machine:
  [docs/daily-use.md](docs/daily-use.md#updating-and-removing).

## Tests

```bash
~/.local/share/memory-layer/venv/bin/python scripts/run_tests.py      # -v for each test's full output
```

Each test uses its own throwaway data folder; the live memory is never touched. Most need Ollama running.

## Clients

A client is what a person talks to the assistant in. memory-layer needs four things from it: the session's
turns, a way to put text into a starting session, a way to put text beside each message, and MCP tools.

- **Claude Code works today**, through the plugin in this repo, and is the only client that does.
- **The service side is general by design.** The store, the HTTP routes, the MCP tools, the worker and the
  night run know a session only as memory-layer's own record format. What is specific to Claude Code is
  the plugin, the hooks' input and output, the transcript converter, and the `claude -p` call that does
  the writing.
- **Other clients could be added later:** Google's Antigravity, OpenAI's tools, a local model's front end.
  None of them works yet, and nothing for them is built.

What is general, what is Claude-specific, and what a new client would have to provide:
[docs/clients.md](docs/clients.md).

## Status

A working system, used every day by one person. It has been installed on two machines, both the same
Linux distribution; its tests also run on Ubuntu. It is not packaged for others:

- tuned on one person's sessions: the cut-offs are settings, with those numbers as defaults;
- Linux only in practice;
- the data root and the venv are always under `~/.local/share/memory-layer`.

Expect to read the docs.

## Contributing

Bug reports from other setups help most: [CONTRIBUTING.md](CONTRIBUTING.md).

## License

Apache-2.0: [LICENSE](LICENSE).
