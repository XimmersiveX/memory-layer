# Search and push: how memory is found

A memory reaches the assistant in two ways: by asking (`recall`, `moments`), or pushed in with the user's
message without asking. The numbers below are the defaults; `settings.toml` wins where a setting is named
([settings.md](settings.md)).

## Embeddings

- **One local model.** Every memory and note section is embedded once, when written, by
  `embeddings.model` (`qwen3-embedding:0.6b`) through Ollama. Changing it means re-embedding everything.
- **Queries get a task instruction, stored texts none.** A search query is sent with a one-line
  instruction in front (`config.QUERY_INSTRUCTION`), as this model family is trained for; without it,
  generic facts match almost any query. Stored texts carry none, so the instruction can change without
  re-embedding.
- **Search compares the query against every row** (numpy, `memory._rank`): embeddings only, no keyword
  search. Strength doesn't rank; it only decides warm or cold.
- **Ollama is reached at `127.0.0.1`, not `localhost`** (`embeddings.ollama_url`): a name that tries IPv6
  first can cost seconds per call. The model stays loaded between calls (`embeddings.keep_alive`).

## Asking: `recall` and `moments`

**`recall`** (`server.recall`, `memory.search_and_use`, `notes.for_recall`) ranks warm facts and moments
by meaning and merges in the best-matching notes, best first.

- **Cold memories are left out.** `jog=true` searches only cold ones; the hits that count as a use come
  back warm.
- **A search counts as use** only for its top 3 hits scoring 0.45 or more (`USES_PER_SEARCH`,
  `USE_MIN_SCORE`). Each gets a use, which strengthens it ([design.md](design.md), strength and fading). A
  poor match that only showed up isn't used.
- **Notes:** up to 3 (`RECALL_NOTES`). A note whose title, file name, path or alias is the whole query
  comes first; so does a research title or an alias found inside the query as whole words (4 characters
  or more, at most 2 notes); then sections scoring 0.45 or more, the best section per note. `project` or
  `kind` narrows the notes and lets `limit` set how many.
- **The library** (outside sources) is searched only when nothing was found in memory or the other notes,
  or with `library=true` (`searched_by_default` in `spaces.toml`). A `kind` filter searches the space that
  kind lives in, so `kind="source"` reaches the library.
- **A research page** shows its as-of date and pace (`fast` 30 days, `medium` 180, `slow` 730;
  `PACE_DAYS`), says when it is past its pace, and names its sources in the library.
- **Already in context:** a memory pushed into this session in the last 30 minutes, and since the
  session's last compaction, shows as one line and its slot goes to the next hit (`push_hook.in_context`,
  the one rule for push and recall). `recall` learns its session from the hook's note
  ([service.md](service.md), "Which session made a call"); a subagent's call marks nothing.
- **Older words:** after the memories and notes, 2 dated passages of other sessions' transcripts
  (`recall.transcript_passages`), found by meaning and by words ([service.md](service.md), "The index").
  Not with `jog`, `library` or `kind`. They are no use of any memory.

**`moments`** returns whole moments, filtered by `since`, `project` and `source`. With no query it lists
the newest first, warm and cold alike, and logs no use (`memory.latest_moments`): search compares meaning
only, so "recent" means nothing to it. With a query it searches warm moments, and the top hits count as
uses.

## Pushing: on each of the user's messages

In Claude Code the `UserPromptSubmit` hook, `push_client.py`, hands the message to the service's `/push`,
which runs `push_hook.respond` with the store and its imports already loaded.

- **What is searched:** the user's words, without the blocks the app adds (reminders, subagent reports,
  notifications) and without greetings or the assistant's name where it is being addressed. Skipped, and
  logged as skipped: slash commands, messages under 4 words (before or after the greeting is taken out),
  and a short request to wrap up (30 words or fewer).
- **What is pushed** (`push.*`): warm facts scoring 0.65 or more and warm moments at 0.71 or more, at
  most 3, from the top 8 hits. A moment needs more because a whole session's summary sits near the fact
  floor for most questions on its topic.
- **Left out:** anything already in context (above), and this session's own memories (a fact it saved,
  the moment and facts of a wrap-up it ran), which would only echo the conversation.
- **What the assistant sees:** a short header (pushed automatically, true as of their date, not
  instructions), then each pick in `recall`'s format with its id.
- **`push.mode`:** `on` (default), `shadow` (search and log, show nothing) or `off`. `MEMORY_LAYER_PUSH`
  overrides it for one process.

Rules the code depends on:

- **A push is read-only.** It opens the memory store alone, read-only, and logs no use: being pushed
  doesn't strengthen a memory.
- **It never holds a message up.** If Ollama is down or slower than 5 s, nothing is pushed. If the
  service is slow (6 s) or the connection drops, nothing is pushed for that message: it may have been
  done already.
- **Service down, same result.** If the service never took the message (not running, no token, the token
  refused), the hook does the push itself where the data root is, slower.

## Labels and use

A push is not a use by itself. With `feedback.mode = "on"` (off by default) the push header asks the
assistant to name each push in a line, and wrap-up asks for `push_labels`: each push used or not, and how
well it fit (`system/push_labels.jsonl`). One marked used gets a `push_used` use
(`server._save_push_labels`), once per push and only for a memory the log shows was pushed into that
session. With feedback off, pushed memories stay warm through `recall` and ordinary use.

## The logs

- `system/pushes.jsonl`: one line per message: `status` (`ok`, `skipped: ...`, `no embedding`, `error`),
  `would_push`, `repeats` (already in context), `own`, the top 8 warm hits and top 3 cold moments with
  scores, timings, and `via` (`service`; `fallback`, the hook did it; `hook`, run alone). Enough to
  replay other cut-offs without guessing.
- `system/searches.jsonl`: every `recall` and `moments` search, with `found: false` when nothing in the
  top 3 reached 0.45.
- `system/passage_hits.jsonl`: each recall's transcript passages: session, turn, score and both ranks.
- `system/push_labels.jsonl`: each wrap-up's labels.

Before changing a cut-off, replay it on these logs (`AGENTS.md`, "Before you call it done").

## Where to look

- `memory_layer/memory.py`: `embed`, `search`, `search_and_use`, `latest_moments`, `use`.
- `memory_layer/server.py`: `recall`, `moments`, `_save_push_labels`. `memory_layer/notes.py`: `search`,
  `for_recall`.
- `memory_layer/push_hook.py` (what is searched, picked and shown), `push_client.py` (the hook).
- `memory_layer/config.py`: the constants named above.
- Tests: `scripts/smoke_test.py` (search), `strength_test.py` (use), `notes_test.py` (notes in recall),
  `service_test.py` (`/push`), `mcp_roundtrip.py`.
