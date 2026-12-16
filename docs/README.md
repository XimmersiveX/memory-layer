# The docs

How memory-layer works now.

Each doc says:

- what a part does;
- how it works;
- the rules the code depends on;
- where in the code to look.

The code is the truth. A doc that disagrees with it is a bug.

## Reading order

| # | Read | For |
|---|---|---|
| 1 | [design.md](design.md) | The goal, the design rules with their reasons, strength and fading, where it is going, and how the pieces fit. Start here. |
| 2 | [daily-use.md](daily-use.md) | What happens on its own, what to ask, the night run, running and repairing it. |
| 3 | [service.md](service.md), then [stretches.md](stretches.md) | How a session reaches memory, and how it becomes moments and facts. |
| 4 | [search-and-push.md](search-and-push.md) and [wake-and-rules.md](wake-and-rules.md) | How memory gets back into a session. |
| 5 | [changes.md](changes.md) and [sorting.md](sorting.md) | What memory changes on its own, and how to take it back. |
| 6 | The rest | As needed. |

## Every doc

| Doc | What it covers |
|---|---|
| [install.md](install.md) | Installing: the requirements, what the installer checks and does, where things end up, the tests. |
| [design.md](design.md) | The goal, the design rules and why, strength and fading, the picture of all the parts. |
| [daily-use.md](daily-use.md) | Using and operating it: what runs on its own, what to ask, the night run, Ollama, after a code change. |
| [clients.md](clients.md) | The client boundary: what is general, what is specific to Claude Code, what another client would have to provide. |
| [plugin.md](plugin.md) | The Claude Code plugin: what is in it, its two settings, installing it, a machine with only the plugin. |
| [service.md](service.md) | The memory service and its routes, the hooks, which session made a call, the converted copy of each session. |
| [stretches.md](stretches.md) | Capture without session ends: a session is cut into stretches, each with its own dated moment and facts. |
| [changes.md](changes.md) | Changes memory makes on its own: applied at once, the change log, undo. |
| [search-and-push.md](search-and-push.md) | Embeddings, `recall` and `moments`, the push on each message, labels, the logs. |
| [wake-and-rules.md](wake-and-rules.md) | What every session starts with: the rules note and the wake note about its folder. |
| [sorting.md](sorting.md) | Keeping facts true: dated history instead of current state, and the night's still-true pass. |
| [settings.md](settings.md) | `settings.toml`: every key, the loader, the `settings` tool, feedback mode. |
| [spaces-split.md](spaces-split.md) | The data root: three spaces, one store each, and backups. |
| [one-store.md](one-store.md) | Notes in the store: kinds, revisions, the fields every item carries. |
| [notes.md](notes.md) | The notes layout: which note goes where (the rules, a project's start-here note, history, the wiki) and what reads it. |
| [dashboard.md](dashboard.md) | The dashboard at `/ui`: a look at the memory in a browser. |

The repo's own rules for working on the code are in [`AGENTS.md`](../AGENTS.md).
