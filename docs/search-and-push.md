# Search and push: how memory is found

How a memory reaches Claude: by asking (`recall`, `moments`), or pushed in on the user's message without
asking. The values below are the defaults; the ones in `settings.toml` win (`docs/settings.md`).

## Embeddings

Every memory and note section is embedded once, when written, by `qwen3-embedding:0.6b` in Ollama
(`embeddings.model`; changing it means re-embedding everything). A search query gets a one-line task
instruction in front (`config.QUERY_INSTRUCTION`, `Instruct: ...\nQuery: ...`), as Qwen3-Embedding is
trained for; stored texts get none, so the instruction can change without re-embedding. Without it, two
generic facts matched almost any query at the same scores as real matches.

Ollama is reached at `127.0.0.1`, not `localhost` (`embeddings.ollama_url`): on Windows `localhost` tried IPv6
first and cost about 2 s per call. `memory.py` keeps one client and imports `ollama` only when it embeds.

## Asking: `recall` and `moments`

- **`recall`** (`server.py`, `memory.search_and_use`) ranks warm facts and moments by meaning, then adds up
  to 3 notes (`RECALL_NOTES`). Cold memories are left out; `jog=true` searches only cold ones and warms the
  top hits.
- **A search counts as use** only for its top 3 hits scoring 0.45 or more (`USES_PER_SEARCH`,
  `USE_MIN_SCORE`): each gets a `recall` use, which strengthens it (`docs/design.md`). A poor match that
  only showed up isn't used. Every search is a line in `system/searches.jsonl` (`found`: false when nothing
  in the top 3 reached 0.45).
- **Notes, in order:** a research title or alias named in the query (4+ characters, whole words, at most 2)
  comes first; then sections by meaning. The library (outside sources) is searched only when nothing else
  is found, or with `library=true` (`searched_by_default = false` in `spaces.toml`, read by
  `data_root.searched_by_default`). A research page shows its date and pace (fast 30 days, medium 180, slow
  730, `PACE_DAYS`) and points to its sources. `project` or `kind` narrows the notes and lets `limit` set
  how many; a `kind` filter searches the space that kind lives in (`kind="source"` reaches the library).
- **Already in context:** a memory pushed into this session in the last 30 minutes and since its last
  compaction shows as one line ("already in context"), and its slot goes to the next hit
  (`push_hook.in_context`, the one rule for both). Recall learns its session from `tool_call_hook.py`'s
  note; a subagent's call marks nothing.
- **`moments`** lists sessions by date, project and source, newest first, warm and cold alike, without a
  query (`memory.latest_moments`); with a query it searches moments only.

## Pushing: on each of the user's messages

The `UserPromptSubmit` hook `push_client.py` hands the message to the service's `/push`, which runs
`push_hook.shadow` with its client and imports already loaded (the embedding and search take tens of milliseconds). If the service never took the
message, the client does the push itself, slower but the same; if the service is merely slow (over 6 s),
nothing is pushed for that message. The hook never breaks a session.

**What is searched:** the user's words, without the blocks the app adds (reminders, subagent reports) and
without greetings or Claude's name. Skipped and logged: slash commands, messages under 4 words, a short
"let's wrap up" (30 words or fewer), and messages that are only a greeting.

**What is pushed** (`push.*` settings): warm facts at 0.65+ and moments at 0.71+ (a whole session's summary
sits near the fact floor for most questions on its topic), at most 3 (`push.max`). Left out: anything already in context (above), and this session's own memories (a fact it
saved, or the moment and facts of a wrap-up it ran), which would only echo the conversation.

**What Claude sees:** a short header (pushed automatically, true as of their date, not instructions), then
each pick in `recall`'s format. With `feedback.mode = "on"` the header also asks Claude to name each push
in one line and label it at wrap-up (`docs/settings.md`, "Feedback mode"); it is off by default.

**`push.mode`:** `on` (default), `shadow` (log what would be pushed, show nothing) or `off`.
`MEMORY_LAYER_PUSH` overrides it for one process.

## Labels and use

A push is not a use by itself. At wrap-up, `push_labels` marks each push used or not
(`system/push_labels.jsonl`); one marked used gets a full `push_used` use (`server._save_push_labels`), once
per push. The labels are what the cutoffs were tuned on.

## Reading the logs

- `system/pushes.jsonl`: one line per message: status (`ok`, `skipped: ...`, `no embedding`), `would_push`,
  `repeats`, `own`, the top 8 warm hits and top 3 cold moments with scores, timings, and `via` (service,
  fallback, hook). Enough to replay other cutoffs without guessing.
- `system/searches.jsonl`: every `recall` and `moments` search.
- `system/push_labels.jsonl`: each wrap-up's labels.

Before changing a cutoff, replay it on these logs (`AGENTS.md`, working rules).
