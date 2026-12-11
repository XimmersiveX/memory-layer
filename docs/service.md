# The memory service, the hooks and the transcripts

How sessions reach memory: one long-running service, five small hooks, and one converted copy of every
session. The client (MCP entry, hooks, skills) is the Claude Code plugin: `docs/plugin.md`. Why it is
shaped this way: `docs/design.md`.

## The service

`memory_layer/service.py`, run by the systemd user unit `memory-service` (`scripts/night/`, installed by
`install-units.sh`). One process for every Claude Code session:

- `/mcp`: the MCP tools (the same `server.server` object `server.py` serves over stdio). Stateless, JSON
  replies, so a session left open for days can't outlive a server-side session.
- `POST /push`: the push for one message (`docs/search-and-push.md`).
- `POST /wake`: the wake note for a starting session (`docs/wake-and-rules.md`).
- `POST /turns` and `/turns/status`: a session's new lines, and which sessions it is behind on.
- `POST /note`: the PreToolUse hook's note for a memory call (below, "Which session made a call").
- `GET /health`: "ok".
- `GET /ui`: the dashboard, a read-only look at the memory with its own sign-in (`docs/dashboard.md`).

Every route but `/health` needs the bearer token in `system/service.token`, made on the first start (`/ui` takes a cookie from its sign-in page too). It
listens on `127.0.0.1:8730` (`service.host`, `service.port`; set in `settings.toml` by hand). The unit sets
`MEMORY_LAYER_CLIENT=code`, which marks wrap-ups as Code sessions (below). After a code change:
`systemctl --user restart memory-service`. By hand: `python -m memory_layer.service`.

Two timers run beside it: `memory-worker` (ingest every 10 minutes) and `memory-night` (the night run:
`docs/daily-use.md`, "The night", and `docs/changes.md`).

## The hooks

All in the plugin (`hooks/hooks.json`, `docs/plugin.md`),
run by `hooks/run` with the venv's `python -I` where the memory is installed and `python3` elsewhere, standard
library only on their fast path, and none ever breaks a session: an error exits 0 with nothing printed.

| Event | Script | Does |
|---|---|---|
| SessionStart | `wake_client.py` | gets the rules and the wake note from `/wake`; starts the transcript catch-up |
| UserPromptSubmit | `push_client.py` | sends the message to `/push`; does the push itself if the service never took it |
| PreToolUse (`wrap_up`, `remember`, `recall`) | `tool_call_hook.py` | leaves a note saying which session made the call |
| Stop, SessionEnd | `archive_transcript.py` | sends the session's new lines to `/turns` |

`MEMORY_LAYER_OFF=1` makes every hook do nothing, for `claude -p` test runs that mustn't be remembered as
sessions.

## Which session made a call

Claude Code sends no session id to an MCP server, so `tool_call_hook.py` writes a
note before the call reaches the server (from a machine with only the plugin it sends it to `/note`,
which writes it the same way): `system/handoff/<tool>-<tool_use_id>.json` with the title, text
or query, session id, project (the transcript's folder), cwd, the model of the newest assistant line,
`agent_id` for a subagent's call, and the last compaction. Claude Code waits for the hook, so the note is
there first. The server takes the note matching tool and key (`transcript.take_hook_note`), uses it and
deletes it; notes older than a day are removed. Every hook call is a line in `system/hook_calls.jsonl`
with the fields Claude Code sent.

**A wrap-up's source.** With a note, the moment is filed under that session (`via: hook`). Without one,
the server looks for the call in the live transcripts for up to 5 s, then keeps looking in the background
for 2 minutes and relabels the moment if it turns up (`via: transcript`). Every lookup is a line in
`system/wrapups.jsonl`. A moment is `code` when its session was found or when `MEMORY_LAYER_CLIENT=code`;
`chat` survives only on older wrap-ups from Desktop's chat tab, which memory-layer no longer serves.

## Transcripts

**One converted copy per session**, kept uncompressed and never recalled by default (`AGENTS.md`, standing
decisions): `memory/transcripts/<session id>.jsonl`, keyed by session id, not by Claude Code's folder name
(which follows the machine's path). No subagent transcripts: what they find comes back as a report in the
main one.

- **Converted at the edge.** `convert.py` (on the client) turns Claude Code's lines into one format:
  a `session` header (id, client, project, cwd), then `cwd`, `title`, `user` and `assistant` records,
  each with `n`, its raw line number. Kept: the dialogue, tool calls (name and input), thinking, tool
  results whole up to 16 KB and cut past that with the original length noted. memory-layer's own tool
  results are stored as a one-line marker with the ids, so memory isn't fed back into memory. About a
  tenth of the raw size. `transcript.load` reads this format.
- **Secrets redacted on the client**, before anything is sent: known formats only (prefixed API keys,
  private-key blocks, passwords in URLs, bearer tokens), each replaced by `[redacted: <kind>]`. Claude
  Code's own file keeps the original.
- **Safe resends.** A send carries lines N..M and a short hash of line N-1. The service appends when it is
  at N with a matching hash, skips what it already has when it is past N, and otherwise refuses and says
  where it is, so the client resends from there. Transcripts only grow. An `at` {lines, hash} mark closes
  each send; SessionEnd adds `ended`. Each request is a line in `system/turns.jsonl`. The client's
  cursors are in `~/.local/state/memory-layer/turns/`.
- **Catch-up.** Stop sends only its own session. At SessionStart, `archive_transcript.py --catch-up` sends
  the service this machine's sessions changed in the last 30 days (ids and line counts); the service names
  the ones it is behind on, and those are sent. Only sessions the hook has seen are sent, so a
  `MEMORY_LAYER_OFF` run never is. `--catch-up --dry-run` lists what it would send.
- **Service down:** nothing is lost. Claude Code's own file is the queue; the next Stop or catch-up sends
  the rest.

## Transport

Plain HTTP on `127.0.0.1` unless a setting says otherwise. The secure link between machines is the
deployer's (Tailscale, WireGuard, an SSH tunnel, an HTTPS proxy); with an SSH tunnel from each client,
clients keep `http://127.0.0.1`.

What still needs the service and the sessions on one disk: the fallback that finds a call's session in
Claude Code's live transcripts (`~/.claude/projects`, above) when no hook note came. A machine with only the plugin sends
its hook notes to `/note` and gets the token from the plugin's settings (`docs/plugin.md`, "A machine with
only the plugin").
