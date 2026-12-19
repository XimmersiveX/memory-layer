# memory-layer

**Long-term memory for Claude Code, kept on your own machine.**

[![tests](https://github.com/XimmersiveX/memory-layer/actions/workflows/tests.yml/badge.svg)](https://github.com/XimmersiveX/memory-layer/actions/workflows/tests.yml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Claude Code plugin](https://img.shields.io/badge/Claude%20Code-plugin-d97757.svg)](docs/plugin.md)

Every Claude Code session starts out knowing nothing of the last one. memory-layer remembers your sessions,
what was decided and what is still open, and your preferences across projects. It brings back the parts
that matter, as you work. It runs locally (SQLite, embeddings through Ollama) and does its writing on the
Claude plan you already have: no API key, no hosted service.

It treats memory as something that ages, not a pile of vectors: every memory is dated and says who said it,
fades when unused, keeps its old version when corrected, and every change memory makes on its own can be
undone. Each behaviour change is measured on real sessions before it ships.

## What it looks like

A session that opens in a project folder starts with a **wake note**: the last session there, what it left
for this one, and anything still open.

```markdown
# Memory wake note (2026-12-14 09:00)

**Last time here: "Search by ingredient, first cut"**
(2026-12-12 19:10, code, recipe-box)

Sam wanted recipes searchable by what's in the fridge. We added an ingredients
table and a LIKE search; it worked on the 40 test recipes but missed plurals
('tomatoes' vs 'tomato'). Sam chose SQLite FTS5 over pulling in a search server.

**What I left for this session:** Switch the ingredient search to FTS5 with the
porter tokenizer; the LIKE version is on branch search-v1.

**Open threads for this project:**
- Check FTS5 search speed on the full 2,000-recipe import by 2026-12-16.
  (id d0bc0578)
```

In that same session, a message that touches an old decision brings it along on its own, with no tool
call. Sam asked:

> Should recipe-box use Postgres or a search server like Meilisearch for the ingredient search?

and this went into Claude's context with it:

```markdown
- [moment] Search by ingredient, first cut (2026-12-12): Sam wanted recipes
  searchable by what's in the fridge.  (id 9a9f1b31, score 0.73)
- Lesson: recipe-box's test recipes use plural ingredient names, so a search
  test must include plurals.
  (claude, lesson, 2026-12-12, id 8fee8204, score 0.67)
- Sam wants recipe-box to stay a single SQLite file: no search server, no Docker.
  (user, decided, 2026-12-12, id ab907c8c, score 0.66)
```

Both are memory-layer's own output from a small made-up memory, with lines wrapped and the framing lines
around each left out. Nobody had to save anything: a session is captured as it goes and summarized once it goes quiet.

## Why memory-layer

- **Nothing to keep track of.** Every session is captured. A stretch of work that goes quiet becomes a
  short summary (a *moment*) and the few facts worth keeping, written by the model that had the session.
  Saying "wrap up" gives a richer close, and is optional.
- **It forgets on purpose.** A memory nobody uses grows weaker and drops out of search; using it brings it
  back. Old noise fades instead of piling up, and nothing is deleted: a corrected fact stays, linked to
  what replaced it.
- **Every memory says where it came from.** Each fact records who said it (you, Claude or both), how
  settled it is (decided, planned, open, a lesson...), its date, and the model that wrote it, so an old
  suggestion isn't later read as a decision.
- **Every change can be undone.** What memory changes on its own (facts saved, duplicates merged, stale
  facts sorted) is applied at once, logged, and can be taken back.
- **Measured before it's changed.** A change to how memory behaves is replayed on real sessions first, and
  the numbers decide. Two examples: a correction used to drop details it didn't mean to touch in 27 of 40
  cases; after the replayed fix, 6 ([docs/sorting.md](docs/sorting.md)). When memory came up empty, the
  session's own words held at least part of the answer in about a third of such misses, so recall now
  adds a few dated passages from them ([docs/service.md](docs/service.md)).
- **Safe to leave on.** The hooks never break a session: if the service is down they give up quietly and
  catch up later, and a session's copy is checked line by line so nothing is sent twice or skipped.
- **Nothing goes anywhere it hasn't already gone.** The stores, the transcripts and the search vectors
  stay on your machine. Its model calls send Claude only what your sessions already sent it, on your own
  sign-in: no other service, no API key.
- **Built for one person across all their projects:** you, your preferences, decisions that cross
  projects, and the conversations themselves. What a project's repo already says stays in the repo.

## Quick start

You need Linux with systemd, Python 3.12+, [Ollama](https://ollama.com) running, and Claude Code signed in.

```bash
git clone https://github.com/XimmersiveX/memory-layer.git
cd memory-layer
bash scripts/install.sh
```

The installer checks everything first and changes nothing until it all passes; it lists anything missing
with its fix. Then it builds its own venv, pulls the embedding model, creates your memory in
`~/.local/share/memory-layer/data`, starts the service, the worker and the nightly run as systemd user
units, and installs the Claude Code plugin. Open a new Claude Code session and it is there.

The worker and the night run use your Claude plan: on the machine this runs on, an ordinary working day is
about 10 model calls and 80,000 tokens read. Details, re-running and removing: [docs/install.md](docs/install.md).

## What Claude gets

- **A wake note** at the start of every session: the rules you set for every session, then what memory
  holds about the folder.
- **Memories with each message:** every message is searched against memory, and up to three that match it
  well come along with it.
- **Tools** to search (`recall`), read past sessions (`moments`), find the exact words of an old session
  (`passages`), save a fact (`remember`), list open threads (`threads`), close a session (`wrap_up`), keep
  notes (`notes_read`, `notes_edit`, `notes_history`), and look over or undo what memory changed (`review`).
- **Skills** that tell it when to use which.
- **A dashboard** in your browser at `/ui`, to look through memories, threads, notes and changes
  ([docs/dashboard.md](docs/dashboard.md)).

Day to day: [docs/daily-use.md](docs/daily-use.md).

## How it works

```
 a session in the client (Claude Code with the plugin)
   │  session start      hook ── POST /wake ──▶ the rules and the wake note
   │                     hook ── POST /start-here ▶ the project's start-here note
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

The design and its reasons: [docs/design.md](docs/design.md); how it compares with MemoryBank, Letta,
Zep, Hindsight, claude-mem and others: its [related work](docs/design.md#7-related-work). Every doc:
[docs/README.md](docs/README.md).

## Status

Version 0.1.0, in daily use on real work: every session captured, the worker and night run unattended,
tests in CI, and every behaviour change replayed on real sessions before it lands. It hasn't had other
people yet: reports from other setups help most ([Contributing](#contributing)). Know before you install:

- **What it keeps.** What's new is a local copy: each session's text, Claude's thinking, tool inputs and
  tool output (long output cut), kept after you delete the session in Claude Code, and shown to sessions
  in your other projects when it matches. Secrets in known formats (API keys, tokens, passwords in URLs)
  are redacted before the copy is made; a secret in an unknown format isn't
  ([docs/service.md](docs/service.md)).
- **Claude Code only.** The service side is general by design; the client side is a Claude Code plugin.
  What another client would need: [docs/clients.md](docs/clients.md).
- **Linux only in practice.** Installed on two machines of one distribution; the tests also run on Ubuntu
  in CI. Windows is untested.
- **Settings.** The push cut-offs and the stretch gap are settings, with defaults measured on real
  sessions ([docs/settings.md](docs/settings.md)).

## Contributing

Bug reports from other setups help most: [CONTRIBUTING.md](CONTRIBUTING.md).

## License

Apache-2.0: [LICENSE](LICENSE).
