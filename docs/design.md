# Memory Layer: Design

The design as it stands, with the reasons.

- Each part has its own doc: section 5.
- The index of every doc: [README.md](README.md).

## 1. Goal

One local, private, long-term memory for one person's sessions with their AI coding assistant.

- Something decided in one session is known in the next, in any project.
- Nothing is lost when a session is closed, cleared or deleted.
- Everything is stored on the user's machine. No cloud memory service.

### The layer between

A coding assistant already knows each project through its repo and docs. memory-layer holds what those
don't:

- the person the assistant works with;
- preferences and decisions across projects;
- conversations that aren't about a project;
- what the assistant itself keeps.

Project facts stay in project docs. Moments are the index across projects.

What matters is the kind of conversation: building leaves its facts in docs, thinking leaves them nowhere
unless memory catches them.

### One client today

- The client is Claude Code, through the plugin in this repo, on Linux with systemd user units.
- The store, the service and the worker are built to be general.
- Where this doc says "the assistant" or "the model", today that is Claude.

More: [clients.md](clients.md) says what is general and what isn't.

## 2. Design rules

Each rule below is followed by its reason.

### Store

- One SQLite file per space, in WAL mode.
- `memory/store.db`: moments, facts, links, uses, threads, the review list, the change log.
- `personal/store.db`: notes.
- `library/store.db`: outside sources.
- The three are attached on one connection and searched together.

Why:

- Fading means updating small numbers on many rows, which SQLite is built for.
- WAL is safe with several processes (the service, the hooks, the worker).
- The split is by owner and trust, so restoring memory never rolls back notes.

More: [spaces-split.md](spaces-split.md).

### Two kinds of memory

- **Moments:** what happened in a stretch of a session (title, summary, decisions, open items).
- **Facts:** one sentence, with `who` and `status`.

Why: the same strength, fading and links serve both.

### Who and status

Both are fields on every fact.

- `who`: `user`, `claude` (the assistant) or `both`. The user's own name is read as `user`.
- `status`: decided / done / suggested / planned / to_check / open / stated / lesson.

Why: a fact without who said it and how settled it is gets misread later.

Setting: `user.name`.

### What facts are for

- Facts hold what has no other home: things about the person, preferences and decisions across projects,
  conversations outside a project, what the assistant keeps.
- A project's facts stay in its own docs and notes.

Why: two copies drift apart.

### Who writes

- The assistant's model writes everything stored as text.
- Facts are written through `remember`, `wrap_up` and the worker (a stretch's facts). The night's
  still-true pass rewrites or retires stale ones.
- Moments are written through `wrap_up` or the worker.
- Text is stored exactly as written.
- The small local model, when switched on, writes moments only, never facts.

Why: a small model mixes up who said what.

Code: `memory_layer/summarize.py`.

### Who writes a summary

- The model that had the session writes its summary. That is the model that wrote most of its replies,
  read from the transcript.
- Every memory records which model wrote it and how that is known (`model`, `model_from`).

Why: the one who was in the conversation tells it, not a stranger reading the transcript.

### Summary style

- Conversation style: first person, both sides, the assistant's own mistakes, about 150 words.
- `thinker.summary_style = "standard"` switches to a plain third-person summary.

Why: a moment is a memory, not minutes.

### Model calls

- Model calls go through `claude -p`.
- Each call is isolated: no tools, no MCP servers, no settings (so no hooks), no session saved, its own
  system prompt, an empty working folder.
- One call has read-only tools: still-true's second look (below, and [sorting.md](sorting.md)). It reads
  files in the folders the user named and runs a short list of read-only commands; anything else is denied,
  never asked. The data root, `~/.claude`, `~/.ssh` and secrets are denied to the file tools and to any
  command naming them; git never gets `-c`, `--output` or `--exec-path`.
- A local model through Ollama stays as a switch (`thinker.backend = "local"`).

Why: an isolated call can't feed back into memory or be remembered as a session.

Code: `memory_layer/thinker.py`.

### One read, one call

- One model call per read of the same input.
- A call asks for everything it needs from that read at once. The stretch's moment and its facts come from
  one call (`summarize(..., facts=True)`).
- Checks done by code afterwards (quotes against the transcript, duplicates) stay apart.
- No second call judges the first. The rule for what to keep is in the prompt of the call that writes.
- Still-true's second look is not a second judge: it reads a fact the first call answered `check` (memory
  couldn't tell) against the machine, which the first call never saw.
- Outcomes check that rule: what gets undone, which pushes get used, which lessons repeat.

Why:

- Two calls on one transcript cost twice and can disagree.
- A second reader only catches what the first was never told.

More: [changes.md](changes.md).

### Embeddings

- Embeddings are local: `qwen3-embedding:0.6b` through Ollama.
- A one-line task instruction goes in front of search queries, and none in front of stored text.

Why:

- Embedding means sending the text somewhere, so it stays on the machine.
- The instruction keeps generic facts from matching every query.

More: [search-and-push.md](search-and-push.md).

### Search

- A query is compared against every memory, in numpy.
- Warm memories are ranked by match alone. Strength only decides warm or cold.
- Embeddings only, no keyword search.

Why:

- It takes milliseconds at this scale.
- Keyword hits merged in by rank lost more good pushes than they found.

### Layered recall

- `recall` returns one line per memory, then two short passages of past sessions' words.
- `moments` returns the full moment.
- `passages` returns the exact words from the session's transcript.

Why: it keeps memory from flooding the context.

### Finding by date

`moments` with no query lists newest first (`since`, `source`, `project`).

Why: search compares meaning only; "recent" means nothing to it.

### Corrections

- A correction is `remember` with `replaces=<id>`.
- The old fact goes cold at once and stays, linked to its correction.
- It is logged and undoable.

Why: most facts are decisions or readings that change.

More: [sorting.md](sorting.md).

### Near-duplicates

- A new fact at least 0.92 like a live fact (warm or cold) strengthens that fact instead of adding a copy.
- The exception: their `who` or `status` conflict.
- A cold one comes back warm with its history.

Why: no model call is needed to keep duplicates out.

### The assistant's own memories

- `wrap_up` has `claude_keeps`.
- `remember` takes `who='claude'` and `meaningful`.

Why: the memory is the assistant's own, not only a record of the person. Honest and sparing; often
nothing.

### Open threads

- There is a `threads` table.
- A wrap-up's open items become threads.
- A thread is closed as `done` or `dropped`.
- Threads fade when nobody mentions them.

Why: "What's still open?" is a lookup, not a guess.

### The wake note

Every session starts with the rules note and a wake note about its folder:

- its last session;
- the hand-over, if it is the first session there since;
- its threads;
- what is due.

In a project, its start-here note follows, from a hook of its own.

Why: memory is in front of the assistant without a tool call.

More: [wake-and-rules.md](wake-and-rules.md).

### Capture

- Hooks send every session's new lines to the service.
- The service keeps one converted copy per session.
- A hook tells `wrap_up`, `remember` and `recall` which session called them.
- The worker makes a moment for each stretch nobody wrapped up.

Why: nothing is lost even if the assistant saves nothing.

More: [service.md](service.md), [stretches.md](stretches.md).

### Automatic recall

- Every message the user sends is searched.
- Up to 3 memories are pushed with it.
- Facts are pushed at a score of 0.65 or more.
- Moments are pushed at a score of 0.71 or more.

Why: a wrong moment costs more than a wrong fact, so its bar is higher.

Settings: `push.max`, `push.min_score`, `push.min_score_moment`. More:
[search-and-push.md](search-and-push.md).

### Curator safety

- What memory changes on its own is applied at once, logged and undoable.
- Nothing waits for the user.
- A fact a stretch saved goes cold on undo, never deleted.
- Settings don't tune themselves.

Why: a queue of proposals nobody reads protects nothing; a log with an undo does.

More: [changes.md](changes.md), [settings.md](settings.md).

### Fading

Memories fade and go cold; none is deleted (section 3).

Why: what is kept is the record the summaries and the night run are checked against. Real deletion would
be a later, deliberate step (section 4, "Memory under a budget").

### One mind, kept whole

- There is one living data root, the only one any session reads or writes.
- Nothing creates one on its own.
- Copies are frozen backups nothing points at.
- A restore replaces, never merges.
- The backup command copies every store through SQLite's backup API and checks it:

```bash
scripts/snapshot_stores.py <data root> <dest>
```

Why: the memory holds private things, other people's included. It must survive a dead drive without ever
becoming two memories.

Code: `memory_layer/data_root.py`.

### Transcripts

- One converted copy per session id, kept by the service.
- Secrets are redacted before it leaves the client.
- `recall` adds 2 dated passages from other sessions after its hits.
- Those passages are found by meaning and by words, through an index the service keeps.
- `passages` reads one session or all on request.

Why:

- The moment is the memory, the transcript the record.
- With the transcript reachable only through a moment, about a third of "memory doesn't have it" claims
  were wrong (replay).
- Unlike memories ("Search" above), here keyword search earns its place: names and numbers in long talk
  that meaning misses.

More: [service.md](service.md), "The index".

### Ollama

- Ollama runs the embedding model.
- One shared copy is kept loaded between messages.

Why: loading a model inside each hook would be far too slow.

Setting: `embeddings.keep_alive`.

### Code

- Python 3.12 or newer, with pinned packages (`requirements.lock.txt`).
- Hooks are standard library only on their fast path.
- Hooks never break a session.

Why: a hook runs on every message in every project.

### One store

- Notes live in the store, with rules per kind.
- Every change is kept as a revision, with who and why.

Why:

- Notes are part of the memory and go stale like it.
- A machine with only the plugin reaches them through the service.

More: [one-store.md](one-store.md).

### The client's own memory

memory-layer never changes a client's own memory setting.

Why: that is the user's choice.

### Privacy

Never commit memory data, transcripts, SQLite files or local config.

Why: they hold personal details.

## 3. Strength and fading

A use adds a little strength rather than resetting it. So how *often* something comes up is what counts.

### Strength

- Strength runs from 0 to 100%.
- It is worked out from dates when needed, never by a nightly job:

```
strength now = strength at last use × 0.5^(days since / half-life)
```

### Starting half-life

By kind of fact, when no tier is given:

| Kind of fact | Starting half-life |
|---|---|
| Lessons and corrections | 90 days |
| Decided, stated, planned, open, to_check, suggested and done | 30 days |

Plans and done news once started at 5 days and decisions at 15. A replay of the uses log (six weeks) found
those were the facts that came up again most often, and most "done" facts are lasting records of a setup,
not news. A plan that goes stale is mostly replaced within days, and a replaced fact is cold at once.

By tier:

| Tier | Starting half-life |
|---|---|
| Detail | 15 days |
| Normal | 30 days |
| Key | 90 days |

- The worker's moments start at normal. A stretch of one or two turns starts at detail.
- Wrap-up moments start at key.
- **Meaningful** memories start at 365 days or more.

### A use

- A use moves strength 25% of the way back to 100%.
- The first use on a calendar day also stretches the half-life ×1.5.
- The stretch has a cap: 90 days, or 730 for meaningful memories.
- Coming up again on another day is what makes a memory last, not eight recalls in one sitting.
- What keeps coming up stays strong. Once it stops, even the most-used memory goes cold in about 7 months.

### What counts as a use

- Being drawn on in a session that a search or a push showed it to: the session names it in `wrap_up`'s
  `used` (`recall_used`, `push_used`).
- Opening it by its id (`moments` with an id).
- A new fact restating it (a near-duplicate).
- A jog that finds it.

Notes are not under this rule yet: a note `recall` shows still counts as a use of it (`note_uses`).

Being found alone is not a use, nor is a push: on a replay of our own sessions only about a quarter to
two fifths of what recall found was then drawn on. The session that had the memory in front of it is the
one that knows; nearly every recall falls in a stretch that is then wrapped up, which the worker never
reads again, so the naming is wrap-up's.

### Cold and superseded

- Cold is below 20%.
- Cold memories are left out of search.
- `recall` with `jog=true` searches only them. A jogged memory that matches comes back warm.
- Superseded memories are cold at once and stay linked to what replaced them.

### Threads and notes

- Threads fade the same way, from a 15-day half-life.
- A thread nobody mentions drops off the list in about five weeks, without being marked done.
- Notes fade by kind, more slowly. A rule never fades.

More: [one-store.md](one-store.md).

### Weak spot

- "Showed up in a search" is a weak signal of use.
- The `uses` table keeps each use's score and query. That is the data for refining it.

Settings: the `fading` settings ([settings.md](settings.md)). Code: the numbers are in
`memory_layer/config.py`; the code is `memory.strength`, `memory.use` and `memory.starting_half_life`.

## 4. Where it is going

The idea the worker and the night run come from, and two principles for later, mostly not built.

### The curator ("dream state")

Memory should work like a mind, not a log:

- **The assistant keeps memories too.** It chooses what to hold onto from a conversation, sparingly.
- **Not everything can be kept.** Use, links and being marked meaningful make a memory stronger. Time
  weakens it.
- **The worker and the night run are the dream state.**
  - The worker turns each stretch into a moment and its facts.
  - The night merges a resumed session's two moments, links lessons learned again and sorts facts that
    went stale.
- **Fading means quieter, not gone.**

More: [daily-use.md](daily-use.md), "The night"; [changes.md](changes.md).

### Three layers: core, anchored core, lived memory (principle)

1. **Core:** what the model is from training: its values and how it thinks. It doesn't fade, and
   memory-layer never tries to change it.
2. **Anchored core:** a small set of things very hard to change: safety facts, allergies, deep
   commitments.
   - They don't fade and aren't strengthened or weakened by use or repetition.
   - They change only rarely, deliberately, with explicit confirmation.
   - A change is checked against the core, not against recent experience: hearing "the stove is safe to
     touch" fifty times must not wear down a safety rule.
3. **Lived memory:** everything else (moments and facts, meaningful ones and the assistant's own
   included). It fades slowly and is strengthened by use.

Only lived memory is built. On a desktop the anchored core would be nearly empty; it matters for a device
like a robot.

### Memory under a budget (principle)

Nothing here is built.

"Never delete" belongs to this stage, not to the design. What is kept now (transcripts, superseded facts)
is the record that moments, facts and the night run are checked against.

For a device with little storage, forgetting is part of how memory works. Principles to design toward:

- **Strength is the forgetting order.** Under a budget, the weakest cold memories are really removed.
- **Forget from the big end first:** raw transcripts once their moment exists, then old moments once their
  facts and lessons are pulled out, then weak cold facts.
- **Consolidation is the curator's real job.** Many similar moments become one general fact or lesson.
- **Importance beats recency.** A *never forget* class (safety, people, identity) is exempt.
  "Meaningful" is the start of it.
- **The curator runs during idle time.**

## 5. How the pieces fit

```
 a session in the client (Claude Code with the plugin)
    │  recall / moments / passages / remember / wrap_up / threads / notes_* / review / settings
    ├─────────────── MCP over HTTP ─────────────┐
    ├─ SessionStart: wake_client ── /wake ──────┤
    │                start_here_client ── /start-here   memory service (service.py, a systemd user unit)
    ├─ UserPromptSubmit: push_client ── /push ──┤      ├── memory/store.db    moments, facts, threads, uses,
    ├─ PreToolUse: tool_call_hook ── a note ────┤      │                      the change log
    └─ Stop/SessionEnd: archive_transcript ─────┘      ├── personal/store.db  notes
                         └── /turns ───────────────────├── library/store.db   outside sources
                                                       └── memory/transcripts/<session id>.jsonl
                                                           and the index over them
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
| Search and the push | [search-and-push.md](search-and-push.md) | `memory.py`, `push_hook.py`, `passages.py`, `transcript_index.py` |
| The rules and the wake note | [wake-and-rules.md](wake-and-rules.md) | `wake_hook.py`, `memory.session_wake_text` |
| Changes applied at once, undo | [changes.md](changes.md) | `memory.apply_now`, `memory.undo_change` |
| The night run | [daily-use.md](daily-use.md), [sorting.md](sorting.md) | `night.py`, `finder.py`, `repeats.py`, `still_true.py` |
| The model calls | section 2, "Model calls" | `thinker.py` |
| The data root | [spaces-split.md](spaces-split.md) | `data_root.py` |
| Settings | [settings.md](settings.md) | `settings.py`, `config.py`, `templates/settings.toml` |
| Notes | [one-store.md](one-store.md) | `notes.py`, `note_files.py`, `notes_import.py` |
| The dashboard | [dashboard.md](dashboard.md) | `dashboard.py`, `dashboard_http.py`, `dashboard_ui/` |

## 6. Risks

### Ollama updates itself

- A release can stop working on an older GPU.
- Without Ollama nothing can be embedded: no search, no push, no new memories until it is back.

More: [daily-use.md](daily-use.md), "Ollama".

### Privacy

- The stores stay local.
- Memories recalled into a conversation are sent to the model's provider like any other message.
- The worker and the night run send session text to the model to be summarized.

### The writing depends on the model being reachable

- The writing needs `claude -p`, signed in.
- When the model isn't reachable, ingest stops cleanly and the next run catches up.
- Nothing is lost, because the session copies are already with the service.

### One client

- The capture path follows Claude Code's hook events and transcript format.
- A change there breaks capture until `convert.py` or the hooks follow.

More: [clients.md](clients.md).

## 7. Related work

Each big idea here has been tried somewhere. Each row matches the project's own README or paper as last
read; their claims weren't tested.

| Project | What it shares with memory-layer | Taken from it, or not |
|---|---|---|
| **MemoryBank** (arXiv 2305.10250) | An Ebbinghaus forgetting curve; recall strengthens a memory; raw logs plus summaries | The basis of the fading model |
| **FadeMem** (arXiv 2601.18642) | Decay over a two-layer memory, slowed by relevance and use | Background for tuning |
| **Letta (MemGPT)** sleep-time compute, now "dreaming" in Letta Code | The agent periodically rewrites its own memory in the background | The curator |
| **Zep / Graphiti** | Contradicted facts get an end date instead of being deleted | The same idea as superseding |
| **LongtermMemory-MCP** | Local SQLite (WAL) shared by several sessions, decay by importance, pinned memories | A check on decay and multi-process code |
| **mcp-memory-service** | Local MCP memory with scheduled consolidation and controlled forgetting | |
| **Xanima** (formerly Sharpwave), memagent, Mnemo (cogmemory), Engram | Small decay-and-consolidation memories: Xanima an MCP server, memagent a library with an MCP server, Mnemo and Engram Python libraries; Xanima uses FSRS | FSRS not used: it needs a recall grade memory-layer doesn't have |
| **Hindsight** (Vectorize.io) | Hooks capture coding-agent sessions; background consolidation; pages read at session start | Keyword plus embedding search: dropped for memories (section 2, Search), kept for transcript passages (section 2, Transcripts) |
| **claude-mem** | Session capture for Claude Code | Moments, and layered recall |
| **Basic Memory**, obsidian-memory-mcp | Memories as linked Markdown files | Here notes live in the store instead ([one-store.md](one-store.md)) |

**Not seen elsewhere:**

- who said it and how settled it is (`who`, `status`) as core fields;
- a small local model never writing facts;
- the assistant's own kept memories;
- the rule for what to keep living in the call that writes;
- the aim to remember well, not more.
