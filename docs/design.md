# Memory Layer: Design

The design as it stands, with the reasons. Each part has its own doc (section 4).

## 1. Goal

One local, private memory for Claude Code sessions (Desktop's Code tab, T3 Code, the CLI), on Linux with
systemd user units (Windows is untested).

- Something decided in one session is known in the next, in any project.
- Nothing is lost when sessions are deleted to keep the list clean.
- Everything runs on the user's machine. No cloud memory service.

**The layer between.** Claude Code already remembers each project through its repo and docs. Memory-layer
holds what those don't: the person Claude works with, preferences and decisions across projects,
conversations that aren't about a project, and what Claude keeps. Project facts stay in project docs;
moments are the index across projects. What matters is the kind of conversation: building leaves its facts
in docs, thinking leaves them nowhere unless memory catches them.

## 2. Design rules

| Area | Rule | Why |
|---|---|---|
| Store | **One SQLite file per space** (WAL mode, `docs/spaces-split.md`): `memory/store.db` (moments, facts, links, uses, threads, the review list, the change log), `personal/store.db` (notes) and `library/store.db` (sources), attached on one connection and searched together | Fading means updating small numbers on many rows, which SQLite is built for. Safe with several processes (the service, the hooks, ingest). Split by owner and trust, so restoring memory never rolls back notes. A vector database with a per-process index went stale with several processes. |
| Two kinds of memory | **Moments** (what happened in a session: title, summary, decisions, open items) and **facts** (one sentence, with `who` and `status`) | Same strength, fading and links for both. The moments idea is borrowed from claude-mem. |
| Who and status | **Fields on every fact.** `who`: `user` (the person; their name from `user.name` is read as `user` too), `claude` or `both`. `status`: decided / done / suggested / planned / to_check / open / stated / lesson | Early extraction errors were all about who said it and how settled it was. |
| What facts are for | **What has no other home:** things about the person, cross-project preferences and decisions, conversations outside a project, what Claude keeps. **A project's facts stay in its own docs.** | Two copies drift apart. A wrap-up adds facts only for personal or cross-project things. |
| Who writes | **Claude writes everything stored as text**: facts through `remember` and `wrap_up`, moments through `wrap_up` or ingest. Text is stored exactly as written. | A small local model got who-said-what right 12 times in 26. |
| Who writes a summary | **The model that had the session**, and every memory records which model wrote it | The one who was in the conversation tells it, not a second model reading the transcript. |
| Summary style | **Conversation style:** first person, both sides, Claude's mistakes, about 150 words | `thinker.summary_style = "standard"` switches to a plain summary. |
| Night thinking | **Claude via `claude -p`** on the user's subscription, isolated: no tools, MCP servers, hooks or transcript (`thinker.py`). The local model (`memory-qwen3-4b`, `ollama/`) stays as a switch (`thinker.backend = "local"`). | About 25k tokens a day. The local model blurred moments that Claude then had to fix. |
| One read, one call | **One Claude call per read of the same input.** Anything that reads with `claude -p` asks for everything it needs from that read at once (the look back and the keep pass's facts: `summarize(..., facts=True)`). Checks done by code between calls (quotes against the transcript, duplicates) stay apart. **No second call judges the first:** the rule for what to keep goes in the call that writes, and outcomes check it (undone changes, used pushes, repeated lessons). | Two calls on one transcript cost twice and can disagree. On a replay, the writing call with the rule in its prompt kept 71% worth keeping against about 20% for write-then-judge; a second reader caught what the first was never told (`docs/changes.md`). |
| Embeddings | **Local: `qwen3-embedding:0.6b`** via Ollama, with a query instruction in front of searches | Embedding means sending the text, so it stays on the machine. Best embedding model under 1 GB. The instruction cut generic hits from 36 of 89 searches to 2 (`docs/search-and-push.md`). |
| Search | **Compared against every memory** (numpy); warm memories ranked by match, strength only decides warm or cold. **Embeddings only, no keyword search.** | Milliseconds at this scale; `sqlite-vec` if memory gets very large. Merging BM25 keyword hits by rank fusion lost 204 pushes and gained 16 in a replay of 817 messages. |
| Layered recall | **`recall` returns short lines; `moments` returns the full moment** | Keeps memory from flooding the context. Borrowed from claude-mem. |
| Finding by date | **`moments` with no query lists newest first** (`since` / `source` / `project`) | Search compares meaning only; "recent" means nothing to it. |
| Corrections | **`remember` with `replaces=<id>`**: the old fact goes cold, linked to its correction, not deleted; logged and undoable (`docs/sorting.md`) | Most facts are decisions or interpretations that change. |
| Near-duplicates | **A new fact at least 0.92 like a live fact (warm or cold) strengthens it** instead of adding a copy; a cold one comes back warm with its history | No language model needed during the day. |
| Claude's own memories | **`wrap_up` has `claude_keeps`; `remember` takes `who='claude'` and `meaningful`** | The memory is Claude's own, not only a record of the person. Honest and sparing; often nothing. |
| Open threads | **A `threads` table**: wrap-up's open items become threads, closed with `done` / `dropped`, fading when nobody mentions them | "Pick up where I left off" is a lookup, not a guess. |
| The wake note | **A SessionStart hook sends every session the rules (how-we-work) and a wake note about its folder**: its last session, the hand-over if it is the first session there since, its threads, what's due (`docs/wake-and-rules.md`) | Memory in front of Claude without a tool call. |
| Capture | **Hooks**: the Stop/SessionEnd hook sends every session's new lines to the service's `/turns`, which keeps one converted copy per session in `memory/transcripts/`; a PreToolUse hook tells `wrap_up`, `remember` and `recall` which session called them; the worker makes a moment for each stretch not wrapped up (`docs/service.md`, `docs/stretches.md`) | Nothing lost even if Claude saves nothing. |
| Automatic recall | **A hook searches on every message** and pushes up to `push.max` (3) memories: facts at 0.65+, moments at 0.71+ | Cut-offs set by replaying labelled pushes (`docs/search-and-push.md`). |
| Curator safety | **What memory changes on its own is applied at once, logged and undoable; nothing waits for the user** (`docs/changes.md`). A fact a keep pass saved goes cold on undo, never deleted. Settings don't tune themselves (`docs/settings.md`). | Unchecked small-model output was mostly noise; Claude's, with the rule in its prompt, is not. Nothing deleted, every change logged and undoable, the log read weekly. |
| Fading | **Memories fade and go cold; nothing is deleted** while the layer is being built (section 3) | Real deletion is a later, deliberate step. |
| One mind, kept whole | **One living data root**, the only one any session reads or writes. Copies are frozen backups nothing points at; a restore replaces, never merges; every copy off the machine is encrypted. `scripts/snapshot_stores.py <dest>` copies every store through SQLite's backup API and checks it. | The memory holds private things, other people's included, and must survive a dead drive without ever becoming two memories. |
| Ollama | **Runs only the embedding model,** one shared copy that stays loaded for the hooks and every session's server (`embeddings.keep_alive`) | Loading the model inside each process is too slow for a hook. **Fallback:** llama.cpp's `llama-server` (the engine inside Ollama) loading the same GGUF file; the change is `embed()` in `memory.py`. A model reported about 3 points better (Jina v5-text-small) is non-commercial and would mean re-embedding everything. |
| Code | **Python 3.12**, pinned packages (`requirements.lock.txt`) | |
| One store | **Memory, notes and data in one store of items with rules per kind, revisions with who and why, and scopes** (`docs/one-store.md`). Notes live only in the store. | Notes are part of the memory, go stale like it, and need a history of what was removed and why; a client with only the plugin reaches them through the service. |
| Privacy | **Never commit memory data, transcripts, SQLite files or local config.** | They hold personal details. |
| License | **MIT** | |

## 3. Strength and fading

A use adds a little strength rather than resetting it, so how *often* something comes up is what counts.
The numbers live in `config.py` and the `fading` settings.

- **Strength** runs from 0 to 100% and is worked out from dates when needed, never by a nightly job:
  today's strength = strength at last use × 0.5^(days since / half-life).
- **Starting half-life** by kind of fact (when no tier is given): lessons and corrections 90 days; decided
  and stated 15; planned, open, to_check, suggested and done 5. By tier: detail 15, normal 30, key 90.
  Ingest moments start at normal (one- or two-turn sessions at detail); wrap-up moments at key.
  **Meaningful** memories start at 365 days.
- **A use** (in the top 3 of a search, matching at least 0.45) moves strength 25% of the way back to 100%
  and stretches the half-life ×1.5, at most once a day, up to a cap of 90 days (730 for meaningful). What
  keeps coming up stays strong; once it stops, even the most-used memory goes cold in about 7 months.
- **Cold** is below 20%. Cold memories leave `recall`; `recall` with `jog=true` searches them, and a jogged
  memory that's used comes back warm.
- **Superseded** facts go cold at once and stay linked to what replaced them.
- **Weak spot:** "showed up in a search" is a weak signal of use. The uses log (scores and queries) is the
  data for refining it.

### The curator ("dream state")

Memory should work like a mind, not a log:

- **Claude keeps memories too.** Conversations that made Claude think more deeply are worth keeping, and
  Claude chooses what to hold onto.
- **Not everything can be kept.** Use, links and being marked meaningful make a memory stronger; time
  weakens it.
- **The night run is the dream state:** it reviews the day's sessions, links and merges, and lets weak
  memories fade (`docs/daily-use.md`, "The night"; `docs/changes.md`).
- **Fading means quieter, not gone.**

### Three layers: core, anchored core, lived memory (principle)

1. **Core:** what Claude is from training: its values and how it thinks. It doesn't fade, and memory-layer
   never tries to change it.
2. **Anchored core:** a small set of things very hard to change: safety facts, allergies, deep
   commitments. They don't fade and **aren't strengthened or weakened by use or repetition**. They change
   only rarely, deliberately, with explicit confirmation, **checked against the core, not against recent
   experience**: hearing "the stove is safe to touch" fifty times must not wear down a safety rule. The
   curator never changes this layer.
3. **Lived memory:** everything else (moments and facts, meaningful ones and Claude's own included). It
   fades slowly and is strengthened by use.

Not built: on a desktop the anchored core would be nearly empty. It matters for a device like a robot.

### Memory under a budget (principle)

The long-term picture is memory for a device with little storage. There, forgetting is part of how memory
works. Nothing here is built. "Never delete" is a setting for this stage, not a principle of the design:
what is kept now (transcripts, superseded facts) is the record that moments, facts and the curator are
checked against.

Principles to design toward:
- **Strength is the forgetting order.** Under a budget, the weakest cold memories are really removed.
- **Forget from the big end first:** raw transcripts once their moment exists, then old moments once their
  facts and lessons are pulled out, then weak cold facts.
- **Consolidation is the curator's real job.** Many similar moments become one general fact or lesson.
- **Importance beats recency.** A *never forget* class (safety, people, identity) is exempt. "Meaningful"
  is the start of it.
- **The curator runs during idle time.**
- **Embeddings can be stored at one byte per number** (about 4× smaller) with little loss.

## 4. How the pieces fit

```
 Code session (Desktop Code tab / T3 Code / CLI)
    │  recall / moments / remember / wrap_up / threads / notes_* / review / settings
    ├─────────────── MCP over HTTP ─────────────┐
    ├─ SessionStart: wake_client ── /wake ──────┤   memory service (service.py, systemd user unit)
    ├─ UserPromptSubmit: push_client ── /push ──┤      ├── memory/store.db    moments, facts, threads, uses
    ├─ PreToolUse: tool_call_hook ── handoff ───┤      ├── personal/store.db  notes
    └─ Stop/SessionEnd: archive_transcript ─────┘      ├── library/store.db   sources
                         └── /turns ──────────────────┴── memory/transcripts/<session id>.jsonl
                                                          embeddings: Ollama, qwen3-embedding
 memory-worker timer, every 10 min: for each stretch not wrapped up, one claude -p call writes its
    moment and the facts worth keeping, saved at once
 memory-night timer: catch-up ingest, the finder, repeats, the still-true pass, the morning line;
    every change applied at once, logged and undoable (docs/changes.md)
```

Each part: `docs/plugin.md` (the client), `docs/service.md` (the service, hooks and transcripts),
`docs/search-and-push.md`, `docs/stretches.md` (capture), `docs/wake-and-rules.md`, `docs/changes.md`,
`docs/sorting.md` and `docs/daily-use.md` (the night), `docs/spaces-split.md` (the data root),
`docs/settings.md`, `docs/dashboard.md`, `docs/one-store.md`.

## 5. Risks

- **Ollama updates itself** and can reset its model location (`docs/daily-use.md`).
- **Privacy:** the store stays local, but memories recalled into a conversation are sent to Anthropic like
  any other message.
- **The night thinker depends on the subscription** and Anthropic being reachable. If not, ingest stops
  cleanly and the next run catches up.

## 6. Related work

Each big idea here has been tried somewhere; no other project found combines them with the same
priorities. Most below are early and described only in their own READMEs, so their claims weren't verified.

| Project | What it shares with memory-layer | Worth borrowing |
|---|---|---|
| **MemoryBank** (arXiv 2305.10250) | Ebbinghaus forgetting curve; recall strengthens a memory; raw logs plus summaries | Confirms the fading model's basis |
| **FadeMem** | Ebbinghaus decay with short- and long-term layers | Background for tuning |
| **Letta (MemGPT) sleep-time agents** | A background agent reworks memory while the main one is idle: the curator | What to condense, when |
| **Zep / Graphiti** | Facts carry "true from / true until"; contradicted facts get an end date, not deleted (our supersede) | Two timelines per fact, if facts start changing often |
| **LongtermMemory-MCP** | Local SQLite (WAL) shared by Claude apps, decay by importance, pinned memories never decay | A sanity check for decay and multi-session code |
| **mcp-memory-service** | Local MCP memory with decay and consolidation | |
| **Sharpwave**, memagent, cogmemory, Engram | Small decay + consolidation servers; Sharpwave uses FSRS | Skip FSRS: it needs a recall grade we don't have |
| **Hindsight** (Vectorize.io) | Hooks capture coding-agent sessions; background consolidation into evidence-backed beliefs; pages read at start, like the wake note | Its keyword + embedding search was tried and dropped (section 2, Search) |
| **claude-mem** | Session capture for Claude Code | Moments and layered recall |
| **Basic Memory**, obsidian-memory-mcp | Memories as linked Markdown files | Here notes live in the store instead (`docs/one-store.md`) |

**Not seen elsewhere:** who said it and how settled it is (`who` / `status`) as core fields; a local model
never writing memory directly; the AI's own kept memories; and the aim to remember well, not more.
