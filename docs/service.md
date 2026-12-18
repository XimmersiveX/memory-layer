# The memory service, the hooks and the transcripts

How sessions reach memory: one long-running service, the client's hooks, and one converted copy of every
session.

- The service and its routes are general.
- The hooks and the converter are the Claude Code client ([plugin.md](plugin.md)).
- What another client would have to supply: [clients.md](clients.md).

## The service

One process serves every session. The systemd user unit `memory-service` runs it. To run it by hand:

```bash
python -m memory_layer.service
```

| Route | Does |
|---|---|
| `/mcp` | the MCP tools: `recall`, `moments`, `passages`, `remember`, `wrap_up`, `threads`, `review`, `settings`, `notes_read`, `notes_edit`, `notes_history` (`server.py`) |
| `POST /push` | the push for one message ([search-and-push.md](search-and-push.md)) |
| `POST /wake` | the rules and the wake note for a starting session ([wake-and-rules.md](wake-and-rules.md)) |
| `POST /start-here` | the start-here note of the folder's project for a starting session (same doc) |
| `POST /turns`, `/turns/status` | a session's new lines; which sessions the service is behind on (below, "Transcripts") |
| `POST /note` | a note saying which session is about to make a memory call (below) |
| `GET /health` | "ok" |
| `GET /ui` | the dashboard, with its own sign-in ([dashboard.md](dashboard.md)) |

Code: `memory_layer/service.py`. The unit is in `scripts/night/`, installed by `install-units.sh`.

### One token

- Every route but `/health` needs `Authorization: Bearer <token>`.
- The token is `system/service.token` in the data root.
- It is made on the first start and is readable by its owner only.

### Stateless MCP

The MCP route is stateless, with JSON replies. So a session left open for days can't outlive a server-side
session.

### The address

- The service listens on `127.0.0.1:8730` by default.
- Set the host and port by hand in `settings.toml`. The `settings` tool won't change them.

Settings: `service.host`, `service.port`.

### The client name

The unit sets `MEMORY_LAYER_CLIENT=code`. That files a wrap-up as a `code` session even when its session
wasn't found (below, "Which session made a call").

### Restarting and stopping

A code change applies on restart:

```bash
systemctl --user restart memory-service
```

- A stop doesn't wait for a client's open MCP stream: in-flight requests get 3 s.
- The unit's `TimeoutStopSec=10` covers that.
- Omarchy's default for user services is 2 s, which ended every stop in SIGKILL.

### The two timers

Two timers run beside the service.

| Timer | When | What it does |
|---|---|---|
| `memory-worker` | every 10 minutes | Takes a Markdown file left in a project's files folder into the store as a note. Then runs ingest: a moment and its facts for each closed stretch ([stretches.md](stretches.md)). |
| `memory-night` | at 03:00 | Catch-up ingest, the finder, repeats, the still-true pass and the morning line ([daily-use.md](daily-use.md)). |

Code: `memory_layer/worker.py`, `night.py`.

## The hooks

All the hooks are in the plugin (`hooks/hooks.json`). They are Claude Code hook events. Each script is a
thin client of the service.

| Event | Script | Does |
|---|---|---|
| SessionStart | `wake_client.py` | gets the rules and the wake note from `/wake`; starts the transcript catch-up in the background |
| SessionStart | `start_here_client.py` | gets the project's start-here note from `/start-here` |
| UserPromptSubmit | `push_client.py` | sends the message to `/push`; does the push itself if the service never took it |
| PreToolUse (`wrap_up`, `remember`, `recall`) | `tool_call_hook.py` | leaves a note saying which session makes the call |
| Stop, SessionEnd | `archive_transcript.py` | sends the session's new lines to `/turns` |

### A hook never breaks a session

Any error exits 0 with nothing printed.

### Which Python runs a hook

- The fast path uses the standard library only.
- `hooks/run` uses the memory's venv where it is installed.
- Elsewhere it uses the system `python3` (3.11 or newer).
- With no Python it does nothing.

### Where the service is

- A hook takes the address and token from the plugin's `url` and `token` settings.
- Without those, it reads this machine's `settings.toml` and `system/service.token`.
- With `MEMORY_LAYER_DATA` set, the plugin's settings are ignored. So a test never reaches the live service.

Code: `push_client.service_url`, `service_token`.

### Turning the hooks off

`MEMORY_LAYER_OFF=1` makes every hook do nothing. It is for `claude -p` runs that mustn't be remembered as
sessions.

### No data root of their own

A hook never creates a data root. What each hook does on a machine with only the plugin:
[plugin.md](plugin.md).

## Which session made a call

Claude Code sends no session id to an MCP server, only a tool-use id in each call's `_meta`. So
`tool_call_hook.py` writes a note before the call reaches the server. Claude Code waits for the hook, so
the note is there first.

### The note

The note is `system/handoff/<tool>-<tool_use_id>.json`. It holds:

- the tool's key: the wrap-up's title, the fact's text or the query;
- the session id;
- the project (the transcript's folder name);
- the cwd;
- the model of the newest assistant line;
- `agent_id` for a subagent's call;
- the time of the last compaction.

The hook writes the note where the data root is. Elsewhere it posts it to `/note`, which writes it the
same way.

### Taking the note

- The server takes the note named after the call's tool-use id.
- Failing that, it takes the newest note for that tool with the same key.
- It deletes the note it took.
- Notes older than a day are removed.

Code: `transcript.take_hook_note`.

### What the note gives

| Tool | What it does with the note |
|---|---|
| `wrap_up` | files its moment under that session, project and cwd |
| `remember` | records the session and the writing model |
| `recall` | marks memories already pushed into that session |

### Without a note

`wrap_up` and `remember` look for the call in Claude Code's live transcripts: `~/.claude/projects`, files
changed in the last 10 minutes.

`wrap_up` then:

1. retries for 5 s;
2. saves the moment;
3. keeps looking in the background for 2 minutes;
4. relabels the moment if the call turns up.

### A wrap-up's id and source

| Session | Id | Source |
|---|---|---|
| Found | the session's own id | `code` |
| Not found, server run with `MEMORY_LAYER_CLIENT=code` | `wrap-<time>` | `code` |
| Not found, otherwise | `chat-<time>` | `chat` |

### The logs

- Every hook call is a line in `system/hook_calls.jsonl`.
- Every wrap-up lookup is a line in `system/wrapups.jsonl` (`via`: `hook` or `transcript`).

## Transcripts

The service keeps one converted copy per session, uncompressed, in
`memory/transcripts/<session id>.jsonl`.

The moment is the memory, and the copy is the record of what was said:

- ingest reads it to write moments;
- `recall` adds a few of its passages after its own hits (from the index below);
- `passages` searches one session, or every session, on request.

The copy is keyed by session id, not by the client's folder name, which follows the machine's path.

Subagent side-chains are not kept. What they find comes back as a report in the main session.

### Converted on the client

`convert.py` turns Claude Code's lines into the service's format, so the service needs no knowledge of the
client's format.

The format is a `session` header (id, client, project), then `cwd`, `title`, `user` and `assistant`
records. Each record has `n`, its raw line number.

| Kept | Dropped |
|---|---|
| the dialogue | side-chains |
| tool calls (name and input) | compaction recaps |
| thinking | attachments |
| tool results, whole up to 16 KB, cut past that with the original length noted | bookkeeping records |

### Memory isn't fed back into memory

- A memory-layer tool's result is stored as a one-line marker with the ids it named, never its text.
- A `wrap_up` marker keeps `ok`, which tells ingest the wrap-up saved its moment.

### Secrets are redacted on the client

Secrets are redacted before anything is sent. Known formats only:

- prefixed API keys and tokens;
- private-key blocks;
- JWTs;
- passwords in URLs;
- bearer tokens.

Each becomes `[redacted: <kind>]`. The client's own file keeps the original.

### Safe resends

A send carries raw lines `from`..`to` and a short hash of line `from`-1.

| The service's copy is | The service |
|---|---|
| at `from`, with a matching hash | appends |
| past `from` | skips what it already has |
| anywhere else | answers 409 with where it is, so the client resends from there |

- Transcripts only grow.
- An `at` record {lines, hash} closes each send, in the same append as its records.
- SessionEnd adds `ended`. A session resumed later goes on after it.

### The client's cursors

The cursors record how far the service has acknowledged each session. They are in
`~/.local/state/memory-layer/turns/`, so a send reads only the new part of the file.

### Catch-up

- Stop sends only its own session.
- At SessionStart, `archive_transcript.py --catch-up` asks `/turns/status` about this machine's sessions
  changed in the last 30 days. It sends the ones the service is behind on.
- Only sessions the hook has seen are sent, so a `MEMORY_LAYER_OFF` run never is.
- `--catch-up --dry-run` lists what it would send.

### Service down

Nothing is lost. The client's own session file is the queue. The next Stop or catch-up sends the rest.

### The log

Every request is a line in `system/turns.jsonl`.

## The index

### Why

- A moment keeps the gist, and `passages` used to need the moment's id to reach its words.
- When `recall` missed the moment, "memory doesn't have it" was said about things a transcript held.
- A replay over every such claim in the archive found the transcripts held the answer, fully or in part,
  for about a third of them.
- A low recall score didn't mark those misses: recall found something related, not the answer.

### What

The index is `cache/transcript_index.db` in the data root.

- It holds every session's dialogue, in `passages.py`'s pieces: what was said, not tool calls or output.
- Each piece is embedded once and kept in an FTS5 table too.
- A search fuses the two rankings, by meaning and by words: reciprocal rank, the best 30 of each
  (`INDEX_CANDIDATES`).
- It keeps at most one piece per session.
- Both rankings are needed: meaning misses a rare name or number, words miss a paraphrase.

Code: `transcript_index.py`.

### In `recall`

- After recall's hits come a few passages: 2 by default, 0 for none.
- They come from every session but the one asking (known from the hook's note).
- Each is cut to 1,000 characters (`RECALL_PASSAGE_CHARS`) and marked with its date and who said it.
- They are older words: an old state that later changed comes up too, and newer memory wins over them.
- Not with `jog`, `library` or `kind`.
- With no index yet, or on any error, the passages are left out and recall answers as before.
- Each recall that added passages is a line in `system/passage_hits.jsonl`.

Setting: `recall.transcript_passages`, in `settings.toml`.

### In `passages`

With no id, `passages` gives the best places in every session, each with its neighbours. This session is
included: the tool gets no hook note.

### Finished turns only

- Indexed: every turn of a session but its last, and the last too once the session has ended.
- A reply often reaches the service in several sends. In a replay, a quarter of sends added to the turn
  before.
- So the newest turn waits for the next turn or the session's end, and each turn is indexed once, whole.
- The index only ever grows.

### Kept current by the service only

The service keeps the index current, on one thread:

- After each `/turns` append, that session's newly finished turns are indexed.
- At start, every session whose copy grew since is caught up.
- The first build embeds every session: about 8 minutes for 425 sessions, measured. Searches meanwhile see
  what is done.
- Another embedding model empties the index and builds it again.

Log: `system/transcript_index.jsonl` (catch-ups and errors).

### Readers

- Readers keep the vectors in memory and read only rows added since.
- A rebuilt index (a new id in its `meta` table) makes them start over.
- The cost is 4 KB per piece (1,024 floats): 72 MB for 17,695 pieces from 474 sessions.

### Rebuilding

The index can be rebuilt at will:

1. Stop the service.
2. Delete `cache/transcript_index.db`.
3. Start the service.

Backups may leave `cache/` out.

## Transport

- Plain HTTP on `127.0.0.1` unless the settings say otherwise.
- A secure link between machines is the deployer's: a VPN, an SSH tunnel, an HTTPS proxy.
- With an SSH tunnel from each client, clients keep `http://127.0.0.1`.

Two things need the service and the sessions on one disk, because they read Claude Code's live
transcripts:

- the lookup that finds a call's session when no hook note came;
- the push's check of the session's last compaction.

A machine with only the plugin sends its hook notes to `/note` and takes the address and token from the
plugin's settings.

## Where to look

| Part | Code |
|---|---|
| Routes, token | `memory_layer/service.py` |
| The tools, `_take_note`, `wrap_up`'s lookup | `memory_layer/server.py` |
| The copy, safe resends | `memory_layer/turns.py` |
| The format, redaction | `memory_layer/convert.py` |
| The hook, cursors, catch-up | `memory_layer/archive_transcript.py` |
| Reading a copy, hook notes, the transcript lookup | `memory_layer/transcript.py` |
| Passages | `memory_layer/passages.py` |
| The other hooks | `memory_layer/wake_client.py`, `start_here_client.py`, `push_client.py`, `tool_call_hook.py`; `hooks/hooks.json`, `hooks/run` |
| The units | `scripts/night/` |

Tests: `scripts/service_test.py`, `turns_test.py`, `transcript_test.py`, `session_test.py`.
