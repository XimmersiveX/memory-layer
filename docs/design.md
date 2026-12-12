# Memory Layer: Design

The design as it stands, with the reasons. Each part has its own doc (section 4; the index is
[README.md](README.md)).

## 1. Goal

One local, private, long-term memory for one person's sessions with their AI coding assistant.

- Something decided in one session is known in the next, in any project.
- Nothing is lost when a session is closed, cleared or deleted.
- Everything is stored on the user's machine. No cloud memory service.

**The layer between.** A coding assistant already knows each project through its repo and docs.
memory-layer holds what those don't: the person the assistant works with, preferences and decisions across
projects, conversations that aren't about a project, and what the assistant itself keeps. Project facts
stay in project docs; moments are the index across projects. What matters is the kind of conversation:
building leaves its facts in docs, thinking leaves them nowhere unless memory catches them.

**One client today.** The client is Claude Code, through the plugin in this repo, on Linux with systemd
user units. The store, the service and the worker are built to be general; what is and isn't is in
[clients.md](clients.md). Where this doc says "the assistant" or "the model", today that is Claude.

## 2. Design rules

| Area | Rule | Why |
|---|---|---|
| Store | **One SQLite file per space**, in WAL mode ([spaces-split.md](spaces-split.md)): `memory/store.db` (moments, facts, links, uses, threads, the review list, the change log), `personal/store.db` (notes) and `library/store.db` (outside sources), attached on one connection and searched together. | Fading means updating small numbers on many rows, which SQLite is built for. WAL is safe with several processes (the service, the hooks, the worker). Split by owner and trust, so restoring memory never rolls back notes. |
| Two kinds of memory | **Moments** (what happened in a stretch of a session: title, summary, decisions, open items) and **facts** (one sentence, with `who` and `status`). | The same strength, fading and links serve both. |
| Who and status | **Fields on every fact.** `who`: `user`, `claude` (the assistant) or `both`; the user's own name (`user.name`) is read as `user`. `status`: decided / done / suggested / planned / to_check / open / stated / lesson. | A fact without who said it and how settled it is gets misread later. |
| What facts are for | **What has no other home:** things about the person, preferences and decisions across projects, conversations outside a project, what the assistant keeps. **A project's facts stay in its own docs and notes.** | Two copies drift apart. |
| Who writes | **The assistant's model writes everything stored as text**: facts through `remember` and `wrap_up`, moments through `wrap_up` or the worker. Text is stored exactly as written. The small local model, when switched on, writes moments only, never facts (`summarize.py`). | A small model mixes up who said what. |
| Who writes a summary | **The model that had the session** (the one that wrote most of its replies, read from the transcript), and every memory records which model wrote it and how that is known (`model`, `model_from`). | The one who was in the conversation tells it, not a stranger reading the transcript. |
| Summary style | **Conversation style:** first person, both sides, the assistant's own mistakes, about 150 words. `thinker.summary_style = "standard"` switches to a plain third-person summary. | A moment is a memory, not minutes. |
| Model calls | **Through `claude -p`**, isolated: no tools, no MCP servers, no settings (so no hooks), no session saved, its own system prompt, an empty working folder (`thinker.py`). A local model through Ollama stays as a switch (`thinker.backend = "local"`). | An isolated call can't feed back into memory or be remembered as a session. |
| One read, one call | **One model call per read of the same input.** A call asks for everything it needs from that read at once: the stretch's moment and its facts come from one call (`summarize(..., facts=True)`). Checks done by code afterwards (quotes against the transcript, duplicates) stay apart. **No second call judges the first:** the rule for what to keep is in the prompt of the call that writes, and outcomes check it (what gets undone, which pushes get used, which lessons repeat). | Two calls on one transcript cost twice and can disagree; a second reader only catches what the first was never told ([changes.md](changes.md)). |
| Embeddings | **Local:** `qwen3-embedding:0.6b` through Ollama, with a one-line task instruction in front of search queries and none in front of stored text. | Embedding means sending the text somewhere, so it stays on the machine. The instruction keeps generic facts from matching every query ([search-and-push.md](search-and-push.md)). |
| Search | **Compared against every memory** in numpy. Warm memories are ranked by match alone; strength only decides warm or cold. **Embeddings only, no keyword search.** | Milliseconds at this scale. Keyword hits merged in by rank lost more good pushes than they found. |
| Layered recall | **`recall` returns one line per memory, then two short passages of past sessions' words; `moments` returns the full moment; `passages` returns the exact words** from the session's transcript. | Keeps memory from flooding the context. |
| Finding by date | **`moments` with no query lists newest first** (`since`, `source`, `project`). | Search compares meaning only; "recent" means nothing to it. |
| Corrections | **`remember` with `replaces=<id>`:** the old fact goes cold at once and stays, linked to its correction; logged and undoable ([sorting.md](sorting.md)). | Most facts are decisions or readings that change. |
| Near-duplicates | **A new fact at least 0.92 like a live fact (warm or cold) strengthens that fact** instead of adding a copy, unless their `who` or `status` conflict; a cold one comes back warm with its history. | No model call needed to keep duplicates out. |
| The assistant's own memories | **`wrap_up` has `claude_keeps`; `remember` takes `who='claude'` and `meaningful`.** | The memory is the assistant's own, not only a record of the person. Honest and sparing; often nothing. |
| Open threads | **A `threads` table:** a wrap-up's open items become threads, closed as `done` or `dropped`, fading when nobody mentions them. | "What's still open?" is a lookup, not a guess. |
| The wake note | **Every session starts with the rules note and a wake note about its folder:** its last session, the hand-over if it is the first session there since, its threads, what is due ([wake-and-rules.md](wake-and-rules.md)). | Memory in front of the assistant without a tool call. |
| Capture | **Hooks send every session's new lines** to the service, which keeps one converted copy per session; a hook tells `wrap_up`, `remember` and `recall` which session called them; the worker makes a moment for each stretch nobody wrapped up ([service.md](service.md), [stretches.md](stretches.md)). | Nothing is lost even if the assistant saves nothing. |
| Automatic recall | **Every message the user sends is searched,** and up to `push.max` (3) memories are pushed with it: facts scoring `push.min_score` (0.65) or more, moments `push.min_score_moment` (0.71) or more ([search-and-push.md](search-and-push.md)). | A wrong moment costs more than a wrong fact, so its bar is higher. |
| Curator safety | **What memory changes on its own is applied at once, logged and undoable; nothing waits for the user** ([changes.md](changes.md)). A fact a stretch saved goes cold on undo, never deleted. Settings don't tune themselves ([settings.md](settings.md)). | A queue of proposals nobody reads protects nothing; a log with an undo does. |
| Fading | **Memories fade and go cold; none is deleted** (section 3). | What is kept is the record the summaries and the night run are checked against; real deletion would be a later, deliberate step. |
| One mind, kept whole | **One living data root,** the only one any session reads or writes. Nothing creates one on its own (`data_root.py`). Copies are frozen backups nothing points at; a restore replaces, never merges. `scripts/snapshot_stores.py <data root> <dest>` copies every store through SQLite's backup API and checks it. | The memory holds private things, other people's included, and must survive a dead drive without ever becoming two memories. |
| Transcripts | **One converted copy per session id,** kept by the service, secrets redacted before it leaves the client. **`recall` adds 2 dated passages from other sessions** after its hits, found by meaning and by words (an index the service keeps); `passages` reads one session or all on request ([service.md](service.md), "The index"). | The moment is the memory, the transcript the record. With the transcript reachable only through a moment, about a third of "memory doesn't have it" claims were wrong (replay). Unlike memories (row "Search"), here keyword search earns its place: names and numbers in long talk that meaning misses. |
| Ollama | **Runs the embedding model,** one shared copy kept loaded between messages (`embeddings.keep_alive`). | Loading a model inside each hook would be far too slow. |
| Code | **Python 3.12 or newer**, pinned packages (`requirements.lock.txt`). Hooks are standard library only on their fast path and never break a session. | A hook runs on every message in every project. |
| One store | **Notes live in the store,** with rules per kind and every change kept as a revision with who and why ([one-store.md](one-store.md)). | Notes are part of the memory and go stale like it; a machine with only the plugin reaches them through the service. |
| The client's own memory | **memory-layer never changes a client's own memory setting.** | That is the user's choice. |
| Privacy | **Never commit memory data, transcripts, SQLite files or local config.** | They hold personal details. |

## 3. Strength and fading

A use adds a little strength rather than resetting it, so how *often* something comes up is what counts.
The numbers are in `config.py` and the `fading` settings ([settings.md](settings.md)); the code is
`memory.strength`, `memory.use` and `memory.starting_half_life`.

- **Strength** runs from 0 to 100% and is worked out from dates when needed, never by a nightly job:
  strength now = strength at last use × 0.5^(days since / half-life).
- **Starting half-life** by kind of fact, when no tier is given: lessons and corrections 90 days; decided
  and stated 15; planned, open, to_check, suggested and done 5. By tier: detail 15, normal 30, key 90.
  The worker's moments start at normal (a stretch of one or two turns at detail); wrap-up moments at key.
  **Meaningful** memories start at 365 days or more.
- **A use** moves strength 25% of the way back to 100%. The first use on a calendar day also stretches the
  half-life ×1.5, up to a cap of 90 days (730 for meaningful): coming up again on another day is what
  makes a memory last, not eight recalls in one sitting. What keeps coming up stays strong; once it stops,
  even the most-used memory goes cold in about 7 months.
- **What counts as a use:** being in the top 3 of a `recall` or `moments` search with a score of 0.45 or
  more; a new fact restating it (a near-duplicate); a push labelled as used in feedback mode. A push
  alone is not a use.
- **Cold** is below 20%. Cold memories are left out of search; `recall` with `jog=true` searches only
  them, and a jogged memory that matches comes back warm.
- **Superseded** memories are cold at once and stay linked to what replaced them.
- **Threads** fade the same way from a 15-day half-life: one nobody mentions drops off the list in about
  five weeks, without being marked done. **Notes** fade by kind, more slowly; a rule never fades
  ([one-store.md](one-store.md)).
- **Weak spot:** "showed up in a search" is a weak signal of use. The `uses` table keeps each use's score
  and query, which is the data for refining it.

### The curator ("dream state")

Memory should work like a mind, not a log:

- **The assistant keeps memories too.** It chooses what to hold onto from a conversation, sparingly.
- **Not everything can be kept.** Use, links and being marked meaningful make a memory stronger; time
  weakens it.
- **The worker and the night run are the dream state.** The worker turns each stretch into a moment and
  its facts; the night merges a resumed session's two moments, links lessons learned again and sorts facts
  that went stale ([daily-use.md](daily-use.md), "The night"; [changes.md](changes.md)).
- **Fading means quieter, not gone.**

### Three layers: core, anchored core, lived memory (principle)

1. **Core:** what the model is from training: its values and how it thinks. It doesn't fade, and
   memory-layer never tries to change it.
2. **Anchored core:** a small set of things very hard to change: safety facts, allergies, deep
   commitments. They don't fade and aren't strengthened or weakened by use or repetition. They change
   only rarely, deliberately, with explicit confirmation, checked against the core, not against recent
   experience: hearing "the stove is safe to touch" fifty times must not wear down a safety rule.
3. **Lived memory:** everything else (moments and facts, meaningful ones and the assistant's own
   included). It fades slowly and is strengthened by use.

Only lived memory is built. On a desktop the anchored core would be nearly empty; it matters for a device
like a robot.

### Memory under a budget (principle)

Nothing here is built. "Never delete" belongs to this stage, not to the design: what is kept now
(transcripts, superseded facts) is the record that moments, facts and the night run are checked against.
For a device with little storage, forgetting is part of how memory works. Principles to design toward:

- **Strength is the forgetting order.** Under a budget, the weakest cold memories are really removed.
- **Forget from the big end first:** raw transcripts once their moment exists, then old moments once their
  facts and lessons are pulled out, then weak cold facts.
- **Consolidation is the curator's real job.** Many similar moments become one general fact or lesson.
- **Importance beats recency.** A *never forget* class (safety, people, identity) is exempt.
  "Meaningful" is the start of it.
- **The curator runs during idle time.**

## 4. How the pieces fit

```
 a session in the client (Claude Code with the plugin)
    │  recall / moments / passages / remember / wrap_up / threads / notes_* / review / settings
    ├─────────────── MCP over HTTP ─────────────┐
    ├─ SessionStart: wake_client ── /wake ──────┤   memory service (service.py, a systemd user unit)
    ├─ UserPromptSubmit: push_client ── /push ──┤      ├── memory/store.db    moments, facts, threads, uses,
    ├─ PreToolUse: tool_call_hook ── a note ────┤      │                      the change log
    └─ Stop/SessionEnd: archive_transcript ─────┘      ├── personal/store.db  notes
                         └── /turns ───────────────────├── library/store.db   outside sources
                                                       └── memory/transcripts/<session id>.jsonl
                                                           embeddings: Ollama, qwen3-embedding:0.6b
 memory-worker timer, every 10 minutes (worker.py, ingest.py): for each stretch nobody wrapped up, one
    model call writes its moment and the facts worth keeping, saved at once
 memory-night timer, 03:00 (night.py): catch-up ingest, the finder, repeats, the still-true pass, the
    morning line
 every change made without the user: applied at once, logged, undoable (memory.apply_now)
```

Each part:

| Part | Doc | Code |
|---|---|---|
| The client: MCP entry, hooks, skills | [plugin.md](plugin.md), [clients.md](clients.md) | `.claude-plugin/`, `hooks/`, `skills/` |
| The service, the hooks, the session copies | [service.md](service.md) | `service.py`, `server.py`, `turns.py`, `convert.py`, the four hook scripts |
| Capture: stretches into moments and facts | [stretches.md](stretches.md) | `transcript.py`, `ingest.py`, `summarize.py`, `stretch_facts.py`, `worker.py` |
| Search and the push | [search-and-push.md](search-and-push.md) | `memory.py`, `push_hook.py`, `passages.py` |
| The rules and the wake note | [wake-and-rules.md](wake-and-rules.md) | `wake_hook.py`, `memory.session_wake_text` |
| Changes applied at once, undo | [changes.md](changes.md) | `memory.apply_now`, `memory.undo_change` |
| The night run | [daily-use.md](daily-use.md), [sorting.md](sorting.md) | `night.py`, `finder.py`, `repeats.py`, `still_true.py` |
| The model calls | section 2, "Model calls" | `thinker.py` |
| The data root | [spaces-split.md](spaces-split.md) | `data_root.py` |
| Settings | [settings.md](settings.md) | `settings.py`, `config.py`, `templates/settings.toml` |
| Notes | [one-store.md](one-store.md) | `notes.py`, `note_files.py`, `notes_import.py` |
| The dashboard | [dashboard.md](dashboard.md) | `dashboard.py`, `dashboard_http.py`, `dashboard_ui/` |

## 5. Risks

- **Ollama updates itself** and a release can stop working on an older GPU ([daily-use.md](daily-use.md),
  "Ollama"). Without it nothing can be embedded: no search, no push, no new memories until it is back.
- **Privacy:** the stores stay local, but memories recalled into a conversation are sent to the model's
  provider like any other message, and the worker and the night run send session text to the model to
  be summarized.
- **The writing depends on the model being reachable** (`claude -p`, signed in). When it isn't, ingest
  stops cleanly and the next run catches up; nothing is lost, because the session copies are already
  with the service.
- **One client.** The capture path follows Claude Code's hook events and transcript format; a change
  there breaks capture until `convert.py` or the hooks follow ([clients.md](clients.md)).

## 6. Related work

Each big idea here has been tried somewhere. Most projects below are described only in their own READMEs,
so their claims weren't verified.

| Project | What it shares with memory-layer | Taken from it, or not |
|---|---|---|
| **MemoryBank** (arXiv 2305.10250) | An Ebbinghaus forgetting curve; recall strengthens a memory; raw logs plus summaries | The basis of the fading model |
| **FadeMem** | Decay with short- and long-term layers | Background for tuning |
| **Letta (MemGPT) sleep-time agents** | A background agent reworks memory while the main one is idle | The curator |
| **Zep / Graphiti** | Contradicted facts get an end date instead of being deleted | The same idea as superseding |
| **LongtermMemory-MCP** | Local SQLite (WAL) shared by several sessions, decay by importance, pinned memories | A check on decay and multi-process code |
| **mcp-memory-service** | Local MCP memory with decay and consolidation | |
| **Sharpwave**, memagent, cogmemory, Engram | Small decay-and-consolidation servers; Sharpwave uses FSRS | FSRS not used: it needs a recall grade memory-layer doesn't have |
| **Hindsight** (Vectorize.io) | Hooks capture coding-agent sessions; background consolidation; pages read at session start | Keyword plus embedding search was tried and dropped (section 2, Search) |
| **claude-mem** | Session capture for Claude Code | Moments, and layered recall |
| **Basic Memory**, obsidian-memory-mcp | Memories as linked Markdown files | Here notes live in the store instead ([one-store.md](one-store.md)) |

**Not seen elsewhere:** who said it and how settled it is (`who`, `status`) as core fields; a small local
model never writing facts; the assistant's own kept memories; the rule for what to keep living in the
call that writes; and the aim to remember well, not more.
