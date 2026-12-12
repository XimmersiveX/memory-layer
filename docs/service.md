# The memory service, the hooks and the transcripts

How sessions reach memory: one long-running service, the client's hooks, and one converted copy of every
session. The service and its routes are general. The hooks and the converter are the Claude Code client
([plugin.md](plugin.md)); what another client would have to supply is in [clients.md](clients.md).

## The service

`memory_layer/service.py`, run by the systemd user unit `memory-service` (`scripts/night/`, installed by
`install-units.sh`), or by hand with `python -m memory_layer.service`. One process serves every session:

| Route | Does |
|---|---|
| `/mcp` | the MCP tools: `recall`, `moments`, `passages`, `remember`, `wrap_up`, `threads`, `review`, `settings`, `notes_read`, `notes_edit`, `notes_history` (`server.py`) |
| `POST /push` | the push for one message ([search-and-push.md](search-and-push.md)) |
| `POST /wake` | the rules and the wake note for a starting session ([wake-and-rules.md](wake-and-rules.md)) |
| `POST /turns`, `/turns/status` | a session's new lines; which sessions the service is behind on (below, "Transcripts") |
| `POST /note` | a note saying which session is about to make a memory call (below) |
| `GET /health` | "ok" |
| `GET /ui` | the dashboard, with its own sign-in ([dashboard.md](dashboard.md)) |

- **One token.** Every route but `/health` needs `Authorization: Bearer <token>`. The token is
  `system/service.token` in the data root, made on the first start, readable by its owner only.
- **Stateless MCP with JSON replies,** so a session left open for days can't outlive a server-side session.
- **It listens on `service.host`:`service.port`,** `127.0.0.1:8730` by default, set by hand in
  `settings.toml` (the `settings` tool won't change them).
- **The unit sets `MEMORY_LAYER_CLIENT=code`,** which files a wrap-up as a `code` session even when its
  session wasn't found (below).
- **A code change applies on restart:** `systemctl --user restart memory-service`. A stop doesn't wait
  for a client's open MCP stream: in-flight requests get 3 s. The unit's `TimeoutStopSec=10` covers that
  (Omarchy's default for user services is 2 s, which ended every stop in SIGKILL).

Two timers run beside it. `memory-worker`, every 10 minutes (`memory_layer/worker.py`): it takes a Markdown
file left in a project's files folder into the store as a note, then runs ingest, a moment and its facts
for each closed stretch ([stretches.md](stretches.md)). `memory-night`, at 03:00 (`night.py`): catch-up
ingest, the finder, repeats, the still-true pass and the morning line ([daily-use.md](daily-use.md)).

## The hooks

All in the plugin (`hooks/hooks.json`). They are Claude Code hook events; each script is a thin client of
the service.

| Event | Script | Does |
|---|---|---|
| SessionStart | `wake_client.py` | gets the rules and the wake note from `/wake`; starts the transcript catch-up in the background |
| UserPromptSubmit | `push_client.py` | sends the message to `/push`; does the push itself if the service never took it |
| PreToolUse (`wrap_up`, `remember`, `recall`) | `tool_call_hook.py` | leaves a note saying which session makes the call |
| Stop, SessionEnd | `archive_transcript.py` | sends the session's new lines to `/turns` |

- **A hook never breaks a session.** Any error exits 0 with nothing printed.
- **Standard library only on the fast path.** `hooks/run` uses the memory's venv where it is installed
  and the system `python3` (3.11 or newer) elsewhere; with no Python it does nothing.
- **Where the service is:** the plugin's `url` and `token` settings, else this machine's `settings.toml`
  and `system/service.token` (`push_client.service_url`, `service_token`). With `MEMORY_LAYER_DATA` set
  the plugin's settings are ignored, so a test never reaches the live service.
- **`MEMORY_LAYER_OFF=1` makes every hook do nothing,** for `claude -p` runs that mustn't be remembered
  as sessions.
- **A hook never creates a data root.** What each does on a machine with only the plugin:
  [plugin.md](plugin.md).

## Which session made a call

Claude Code sends no session id to an MCP server, only a tool-use id in each call's `_meta`. So
`tool_call_hook.py` writes a note before the call reaches the server; Claude Code waits for the hook, so
the note is there first.

- **The note:** `system/handoff/<tool>-<tool_use_id>.json` with the tool's key (the wrap-up's title, the
  fact's text or the query), the session id, the project (the transcript's folder name), the cwd, the model
  of the newest assistant line, `agent_id` for a subagent's call, and the time of the last compaction. The
  hook writes it where the data root is; elsewhere it posts it to `/note`, which writes it the same way.
- **Taking it:** the server takes the note named after the call's tool-use id, else the newest note for
  that tool with the same key, and deletes it (`transcript.take_hook_note`). Notes older than a day are
  removed.
- **What it gives:** `wrap_up` files its moment under that session, project and cwd; `remember` records
  the session and the writing model; `recall` marks memories already pushed into that session.
- **Without a note,** `wrap_up` and `remember` look for the call in Claude Code's live transcripts
  (`~/.claude/projects`, files changed in the last 10 minutes). `wrap_up` retries for 5 s, saves the
  moment, keeps looking in the background for 2 minutes and relabels the moment if the call turns up.
- **A wrap-up's id and source.** Found: the session's own id, source `code`. Not found: `wrap-<time>` and
  `code` when the server runs with `MEMORY_LAYER_CLIENT=code`, else `chat-<time>` and `chat`.
- **The logs:** every hook call is a line in `system/hook_calls.jsonl`; every wrap-up lookup a line in
  `system/wrapups.jsonl` (`via`: `hook` or `transcript`).

## Transcripts

**One converted copy per session,** uncompressed, in `memory/transcripts/<session id>.jsonl`. The moment
is the memory and the copy is the record of what was said: ingest reads it to write moments, `recall` adds
a few of its passages after its own hits (from the index below), and `passages` searches one session, or
every session, on request. It is keyed by session id, not by the client's folder name, which follows the
machine's path. Subagent side-chains are not kept: what they find comes back as a report in the main
session.

- **Converted on the client.** `convert.py` turns Claude Code's lines into the service's format: a
  `session` header (id, client, project), then `cwd`, `title`, `user` and `assistant` records, each with
  `n`, its raw line number. Kept: the dialogue, tool calls (name and input), thinking, and tool results
  whole up to 16 KB, cut past that with the original length noted. Dropped: side-chains, compaction
  recaps, attachments and bookkeeping records. The service needs no knowledge of the client's format.
- **Memory isn't fed back into memory.** A memory-layer tool's result is stored as a one-line marker with
  the ids it named, never its text. A `wrap_up` marker keeps `ok`, which tells ingest the wrap-up saved
  its moment.
- **Secrets are redacted on the client,** before anything is sent. Known formats only: prefixed API keys
  and tokens, private-key blocks, JWTs, passwords in URLs, bearer tokens. Each becomes
  `[redacted: <kind>]`; the client's own file keeps the original.
- **Safe resends.** A send carries raw lines `from`..`to` and a short hash of line `from`-1. The service
  appends when its copy is at `from` with a matching hash, skips what it already has when it is past
  `from`, and otherwise answers 409 with where it is, so the client resends from there. Transcripts only
  grow. An `at` record {lines, hash} closes each send, in the same append as its records; SessionEnd adds
  `ended`, and a session resumed later goes on after it.
- **The client's cursors** (how far the service has acknowledged each session) are in
  `~/.local/state/memory-layer/turns/`, so a send reads only the new part of the file.
- **Catch-up.** Stop sends only its own session. At SessionStart, `archive_transcript.py --catch-up` asks
  `/turns/status` about this machine's sessions changed in the last 30 days and sends the ones the service
  is behind on. Only sessions the hook has seen are sent, so a `MEMORY_LAYER_OFF` run never is.
  `--catch-up --dry-run` lists what it would send.
- **Service down:** nothing is lost. The client's own session file is the queue; the next Stop or
  catch-up sends the rest.
- **The log:** every request is a line in `system/turns.jsonl`.

## The index

**Why:** a moment keeps the gist, and `passages` used to need the moment's id to reach its words. When
`recall` missed the moment, "memory doesn't have it" was said about things a transcript held. A replay
over every such claim in the archive found the transcripts held the answer, fully or in part, for about a
third of them. A low recall score didn't mark those misses: recall found something related, not the answer.

**What:** `cache/transcript_index.db` in the data root (`transcript_index.py`). Every session's dialogue, in
`passages.py`'s pieces (what was said, not tool calls or output), each piece embedded once and kept in an
FTS5 table too. A search fuses the two rankings, by meaning and by words (reciprocal rank, the best 30 of
each, `INDEX_CANDIDATES`), and keeps at most one piece per session: meaning misses a rare name or number,
words miss a paraphrase.

- **In `recall`:** after its hits come `recall.transcript_passages` passages (default 2, 0 for none;
  `settings.toml`), from every session but the one asking (from the hook's note), each cut to 1,000
  characters (`RECALL_PASSAGE_CHARS`) and marked with its date and who said it. They are older words: an
  old state that later changed comes up too, and newer memory wins over them. Not with `jog`, `library` or
  `kind`. No index yet, or any error: the passages are left out and recall answers as before. Each recall
  that added passages is a line in `system/passage_hits.jsonl`.
- **In `passages`:** with no id, the best places in every session (this one included: the tool gets no
  hook note), each with its neighbours.
- **Finished turns only:** every turn of a session but its last, and the last too once the session has
  ended. A reply often reaches the service in several sends (in a replay, a quarter of sends added to the
  turn before), so the newest turn waits for the next turn or the session's end, and each turn is indexed
  once, whole. The index only ever grows.
- **Kept current by the service only,** on one thread: after each `/turns` append that session's newly
  finished turns are indexed, and at start every session whose copy grew since is caught up. The first
  build embeds every session (about 9 minutes for 425 sessions, measured); searches meanwhile see what is
  done. Another embedding model empties the index and builds it again. Log:
  `system/transcript_index.jsonl` (catch-ups and errors).
- **Readers keep the vectors in memory** and read only rows added since; a rebuilt index (a new id in its
  `meta` table) makes them start over. About 4 KB per piece: 68 MB for 16,546 pieces after five weeks.
- **Rebuilt at will:** stop the service, delete `cache/transcript_index.db`, start it. Backups may leave
  `cache/` out.

## Transport

Plain HTTP on `127.0.0.1` unless the settings say otherwise. A secure link between machines is the
deployer's (a VPN, an SSH tunnel, an HTTPS proxy); with an SSH tunnel from each client, clients keep
`http://127.0.0.1`.

Two things need the service and the sessions on one disk, because they read Claude Code's live
transcripts: the lookup that finds a call's session when no hook note came, and the push's check of the
session's last compaction. A machine with only the plugin sends its hook notes to `/note` and takes the
address and token from the plugin's settings.

## Where to look

- `memory_layer/service.py` (routes, token), `server.py` (the tools, `_take_note`, `wrap_up`'s lookup).
- `memory_layer/turns.py` (the copy, safe resends), `convert.py` (the format, redaction),
  `archive_transcript.py` (the hook, cursors, catch-up), `transcript.py` (reading a copy, hook notes, the
  transcript lookup), `passages.py`.
- `memory_layer/wake_client.py`, `push_client.py`, `tool_call_hook.py`; `hooks/hooks.json`, `hooks/run`.
- The units: `scripts/night/`.
- Tests: `scripts/service_test.py`, `turns_test.py`, `transcript_test.py`, `session_test.py`.
