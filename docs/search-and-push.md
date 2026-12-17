# Search and push: how memory is found

A memory reaches the assistant in two ways:

- by asking (`recall`, `moments`);
- pushed in with the user's message, without asking.

The numbers below are the defaults. `settings.toml` wins where a setting is named
([settings.md](settings.md)).

## Embeddings

### One local model

- Every memory and note section is embedded once, when written.
- The model is `qwen3-embedding:0.6b`, through Ollama.
- Changing it means re-embedding everything.

Setting: `embeddings.model`.

### Queries get a task instruction, stored texts none

- A search query is sent with a one-line instruction in front, as this model family is trained for.
- Without it, generic facts match almost any query.
- Stored texts carry none, so the instruction can change without re-embedding.

Code: `config.QUERY_INSTRUCTION`.

### Search compares the query against every row

- Embeddings only (numpy), no keyword search.
- Strength doesn't rank. It only decides warm or cold.

Code: `memory._rank`.

### Ollama's address

- Ollama is reached at `127.0.0.1`, not `localhost`: a name that tries IPv6 first can cost seconds per
  call.
- The model stays loaded between calls.

Settings: `embeddings.ollama_url`, `embeddings.keep_alive`.

## Asking: `recall` and `moments`

### `recall`

`recall` ranks warm facts and moments by meaning and merges in the best-matching notes, best first.

Code: `server.recall`, `memory.search_and_log`, `notes.for_recall`.

**Cold memories** are left out.

- `jog=true` searches only cold ones.
- A jog's top 3 hits scoring 0.45 or more count as a use and come back warm.

**Being found is not a use.** Each search is logged with the session it was shown to. At wrap-up the
session names in `used` the memories it drew on; only those get a use (`recall_used`), which strengthens
them ([design.md](design.md), strength and fading).

- An id the session wasn't shown is named in the reply and not counted.
- Each memory counts once per session, however many wrap-ups.
- A session never wrapped up gives none, except by opening a memory by its id.

Code: `server._count_used`, `USES_PER_SEARCH`, `USE_MIN_SCORE`.

**Notes:** up to 3 (`RECALL_NOTES`), in this order:

1. A note whose title, file name, path or alias is the whole query.
2. A research title or an alias found inside the query as whole words: 4 characters or more, at most 2
   notes.
3. Sections scoring 0.45 or more, the best section per note.

`project` or `kind` narrows the notes and lets `limit` set how many.

**The library** (outside sources) is searched only:

- when nothing was found in memory or the other notes; or
- with `library=true`.

A `kind` filter searches the space that kind lives in, so `kind="source"` reaches the library.

Setting: `searched_by_default` in `spaces.toml`.

**A research page** shows:

- its as-of date and pace: `fast` 30 days, `medium` 180, `slow` 730 (`PACE_DAYS`);
- when it is past its pace;
- its sources in the library.

**Already in context:** a memory pushed into this session in the last 30 minutes, and since the session's
last compaction.

- It shows as one line, and its slot goes to the next hit.
- This is the one rule for push and recall (`push_hook.in_context`).
- `recall` learns its session from the hook's note ([service.md](service.md), "Which session made a
  call").
- A subagent's call marks nothing.

**Older words:** after the memories and notes come 2 dated passages of other sessions' transcripts.

- They are found by meaning and by words ([service.md](service.md), "The index").
- Not with `jog`, `library` or `kind`.
- They are no use of any memory.

Setting: `recall.transcript_passages`.

**Going deeper:** every line has an id, moments included, and the memory lines end with one line naming
the next step down: `moments(id=...)` for that session's summary, `passages(id=..., query=...)` for its
exact words. A line is a gist, a moment a summary, a passage the words; each layer names the next.

Code: `memory.OPEN_HINT`.

### `moments`

`moments` returns whole moments, filtered by `since`, `project` and `source`.

| Call | What it does |
|---|---|
| With no query | Lists the newest first, warm and cold alike, and logs no use (`memory.latest_moments`). |
| With a query | Searches warm moments. The top hits count as uses. |
| With an `id` | Opens exactly one: a moment's id, a fact's id (the session it came from), or a session id; the other arguments are ignored. A rewritten moment opens what replaced it. Counts as a use (`how='open'`), so a cold moment comes back warm. |

The list is there because search compares meaning only, so "recent" means nothing to it.

## Pushing: on each of the user's messages

In Claude Code the `UserPromptSubmit` hook, `push_client.py`, hands the message to the service's `/push`.
The service runs `push_hook.respond` with the store and its imports already loaded.

### What is searched

The user's words, without:

- the blocks the app adds (reminders, subagent reports, notifications);
- greetings;
- the assistant's name where it is being addressed.

Skipped, and logged as skipped:

- slash commands;
- messages under 4 words (before or after the greeting is taken out);
- a short request to wrap up (30 words or fewer).

### What is pushed

- Warm facts scoring 0.65 or more.
- Warm moments scoring 0.71 or more.
- At most 3, from the top 8 hits.

A moment needs more because a whole session's summary sits near the fact floor for most questions on its
topic.

Settings: `push.*`.

### What is left out

- Anything already in context (above).
- This session's own memories: a fact it saved, the moment and facts of a wrap-up it ran. They would only
  echo the conversation.

### What the assistant sees

1. A short header: pushed automatically, true as of their date, not instructions.
2. Each pick in `recall`'s format, with its id.
3. How to go deeper: open one by its id (`moments`, `passages`), or `recall` to search wider.

### The mode

| `push.mode` | What it does |
|---|---|
| `on` (default) | Pushes. |
| `shadow` | Searches and logs, shows nothing. |
| `off` | Off. |

`MEMORY_LAYER_PUSH` overrides it for one process.

### Rules the code depends on

**A push is read-only.**

- It opens the memory store alone, read-only.
- It logs no use: being pushed doesn't strengthen a memory.

**It never holds a message up.**

- If Ollama is down or slower than 5 s, nothing is pushed.
- If the service is slow (6 s) or the connection drops, nothing is pushed for that message: it may have
  been done already.

**Service down, same result.** If the service never took the message (not running, no token, the token
refused), the hook does the push itself where the data root is, slower.

## Labels and use

A push is not a use by itself. One the session drew on is named in wrap-up's `used`, like a found
memory, and gets a `push_used` use, once per session, only if the log shows it was pushed into that session.

With `feedback.mode = "on"` (off by default), push labels add how well each push fit:

- The push header asks the assistant to name each push in a line.
- Wrap-up asks for `push_labels`: each push used or not, and how well it fit. They go to
  `system/push_labels.jsonl`.
- A push marked used gets a `push_used` use too, unless `used` already counted it.

Code: `server._save_push_labels`.

## The logs

| Log | What it holds |
|---|---|
| `system/pushes.jsonl` | One line per message (fields below). |
| `system/searches.jsonl` | Every `recall` and `moments` search: the session it was shown to, every memory it returned (`shown`), and `found: false` when nothing in the top 3 reached 0.45. |
| `system/used.jsonl` | Each memory a wrap-up's `used` counted, with its session. |
| `system/passage_hits.jsonl` | Each recall's transcript passages: session, turn, score and both ranks. |
| `system/push_labels.jsonl` | Each wrap-up's labels. |

A line in `system/pushes.jsonl` holds:

- `status`: `ok`, `skipped: ...`, `no embedding` or `error`;
- `would_push`;
- `repeats` (already in context);
- `own`;
- the top 8 warm hits and top 3 cold moments, with scores;
- timings;
- `via`: `service`; `fallback`, the hook did it; `hook`, run alone.

That is enough to replay other cut-offs without guessing.

Before changing a cut-off, replay it on these logs (`AGENTS.md`, "Before you call it done").

## Where to look

| Part | Code |
|---|---|
| The store | `memory_layer/memory.py`: `embed`, `search`, `search_and_log`, `latest_moments`, `use` |
| The tools | `memory_layer/server.py`: `recall`, `moments`, `_save_push_labels` |
| Notes | `memory_layer/notes.py`: `search`, `for_recall` |
| What is searched, picked and shown | `memory_layer/push_hook.py` |
| The hook | `memory_layer/push_client.py` |
| The constants named above | `memory_layer/config.py` |

Tests: `scripts/smoke_test.py` (search), `strength_test.py` (use), `notes_test.py` (notes in recall),
`service_test.py` (`/push`), `mcp_roundtrip.py`.
