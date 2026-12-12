# Clients

A client is the program a person talks to their assistant in. memory-layer has one today: Claude Code,
through the plugin in this repo ([plugin.md](plugin.md)). No other client works, and nothing for one is
built.

This doc draws the line as the code has it: what is general, what is specific to Claude Code, where
Claude Code reaches into the general parts, and what another client (Google's Antigravity, OpenAI's
tools, a local model's front end) would have to provide.

## The boundary in short

| Part | General | Specific to Claude Code |
|---|---|---|
| The store | all of it (`memory.py`, `notes.py`, `data_root.py`) | the value `claude` in a fact's `who`; a moment's `source` is `code` or `chat` |
| The service's HTTP API | `/mcp`, `/turns`, `/turns/status`, `/note`, `/health`, `/ui` | `/push` and `/wake` take a Claude Code hook's input and answer in its output shape |
| The MCP tools | all eleven, over HTTP or stdio | one request field, `claudecode/toolUseId`; wording in the descriptions |
| The session copy | the record format, the resend protocol (`turns.py`) | the converter that produces it (`convert.py`'s `Converter`) |
| Capture | the worker, ingest, stretches (`worker.py`, `ingest.py`, `transcript.from_records`) | the hooks that send the turns; the lookups in `~/.claude/projects` |
| The model calls | one function, `thinker.ask(system, user, schema)`, with a backend switch | the `claude` backend (`claude -p`); the prompts say "You are Claude" |
| The night run | its steps, lock, record, change log (`night.py`) | none of its own; it calls the model through `thinker.ask` |
| Search, the push, the wake note | the search, the picks, the note's text | how the text reaches the session (hook output) |
| Embeddings | Ollama, local | none |
| Client package | none | `.claude-plugin/`, `hooks/`, `skills/`, `scripts/install_plugin.sh` |

## What is general

**The store.** SQLite, three spaces ([spaces-split.md](spaces-split.md)). It knows sessions by an id and a
folder, and memories by who wrote them: `model` is any string, `model_from` says how it is known. Nothing
in it names a client.

**The service** (`service.py`, [service.md](service.md)): one local process, every route but `/health`
behind a bearer token.

- `/mcp`: the MCP tools over streamable HTTP, stateless, JSON replies.
- `POST /turns` and `/turns/status`: the session copy protocol, below.
- `POST /note`: which session is about to make a memory call, below.
- `POST /push`, `POST /wake`: general in what they do (search one message; build one session's start
  text), Claude Code's in the shape of their request and reply (see "Where Claude Code reaches in").
- `GET /ui`: the dashboard ([dashboard.md](dashboard.md)).

**The MCP tools** (`server.py`): `recall`, `moments`, `passages`, `remember`, `wrap_up`, `threads`,
`review`, `settings`, `notes_read`, `notes_edit`, `notes_history`. Any MCP client can call them: over HTTP
at `/mcp` with `Authorization: Bearer <token>`, or over stdio (`python -m memory_layer.server`). The
server's `instructions` (when to recall, what to remember, that notes are data) reach any client that
reads MCP instructions.

**The session copy.** The service keeps one file per session, `memory/transcripts/<session id>.jsonl`, in
memory-layer's own record format. It never sees a client's transcript format: the client converts and
redacts before it sends.

- Records: a `session` header `{id, client, project}`; then `cwd`, `title`, `user` and `assistant`
  records, each with `n` (its line number in the client's own file). A `user` record has `uuid`, `time`,
  `text` and `results` (tool results); an `assistant` record has `uuid`, `time`, `model`, `text`,
  `thinking` and `calls` (tool calls with `id`, `name`, `input`). An `at` mark `{lines, hash}` closes each
  send; `ended` marks a session end.
- A send: `{session, client, project, from, to, prev, last, records}` and `ended` at a session's end.
  `from..to` are line numbers in the client's file, `prev` and `last` short hashes of the lines before
  and at the end. The service appends, skips what it has, or answers 409 with where its copy is, and the
  client resends from there. A send without `from` asks where the copy is.
- `client` is a label kept in the header (`claude-code` today). No code branches on it.
- A session id is 8 to 128 characters of letters, digits, `_` and `-`.

**The note for a call** (`POST /note`). An MCP request doesn't say which session it comes from, so the
client says so just before the call: `{tool, key, session_id, project, cwd, model, tool_use_id}` where
`tool` is `wrap_up`, `remember` or `recall` and `key` is the call's title, text or query. The server
takes the note by tool-use id when the MCP request carries one, else the newest note with the same key
(`transcript.take_hook_note`).

**The worker and ingest** read only the copies. Stretches are cut by the records' times
([stretches.md](stretches.md)); the dialogue is what the user typed and the assistant's text;
`summarize.py` builds the prompts and calls `thinker.ask`; `stretch_facts.py` checks the facts against the
copy and the store.

**The night run** (`night.py`) is steps over the store: ingest again, the finder (two copies sharing
message `uuid`s are one conversation), repeats and still-true (each a `thinker.ask` call over memories).
It never touches a client.

**The model calls.** `thinker.ask(system, user, schema, backend=, model=)` returns a dict. Two backends:
`claude` and `local` (a model in Ollama, `thinker.local_model`). Another backend is another branch there.
Every call is logged with its model and tokens.

**Embeddings, settings, the change log, the dashboard** have no client in them.

## What is specific to Claude Code

**The plugin and its installer.** `.claude-plugin/plugin.json` (the manifest, `userConfig`, the MCP entry),
`.claude-plugin/marketplace.json`, `scripts/install_plugin.sh` (`claude plugin ...`, `claude mcp ...`,
`~/.claude/settings.json`).

**The hook events and their input and output.** `hooks/hooks.json` registers SessionStart,
UserPromptSubmit, PreToolUse, Stop and SessionEnd. The four scripts read Claude Code's JSON on stdin
(`session_id`, `transcript_path`, `cwd`, `prompt`, `tool_name`, `tool_input`, `tool_use_id`, `agent_id`,
`hook_event_name`, `reason`, `source`) and print its JSON
(`{"hookSpecificOutput": {"hookEventName": ..., "additionalContext": ...}}`). They read
`CLAUDE_PLUGIN_ROOT`, `CLAUDE_PLUGIN_DATA` and `CLAUDE_PLUGIN_OPTION_URL` / `_TOKEN`. Two limits in
`config.py` are Claude Code's: the wake text stays under 9,000 characters because a hook's context is cut
at 10,000, and the SessionEnd send gets 1.2 seconds because the hook gets about 1.5.

**The transcript format.** `convert.py`'s `Converter.feed` reads Claude Code's session file line by line:
`user` and `assistant` records with `message.content` blocks (`text`, `thinking`, `tool_use`,
`tool_result`), `isSidechain`, `isMeta`, `isCompactSummary`, `custom-title`, queued prompts as
attachments, harness blocks that start with a tag. Also Claude Code's: `transcript.find_tool_call` (finds
a `wrap_up` or `remember` call in the live files under `~/.claude/projects`), the tail reads in
`tool_call_hook.py` (the session's model and last compaction), the catch-up's scan of
`~/.claude/projects/*/*.jsonl`, and a project's name as Claude Code's folder name for it (the path with
dashes).

**`claude -p`.** `thinker._ask_claude` builds the command (`--output-format json`, `--model`, `--tools ""`,
`--strict-mcp-config`, `--setting-sources ""`, `--no-session-persistence`, `--system-prompt`,
`--json-schema`), cleans Claude Code's own variables out of the environment, and reads its reply
(`structured_output`, `usage`, `modelUsage`).

**Model ids.** `thinker.claude_model` (`sonnet`) and `thinker.still_true_model` (`opus`) are names
`claude --model` takes. A session's summary is written by the model its transcript names, passed to
`claude -p --model` as it stands.

**The skills.** `skills/*/SKILL.md`, in Claude Code's skill format, loaded by the plugin. The MCP
instructions name four of them.

**Words.** The summary, repeats and still-true prompts begin "You are Claude" or speak of Claude's
lessons; the dialogue handed to them labels turns "User:" and "Claude:"; the MCP instructions and the wake
note's header say "Claude's long-term memory"; the push drops app tags Claude Code adds to a message
(`push_hook.APP_TAGS`) and the word "Claude" where the assistant is being spoken to.

## Where Claude Code reaches in

The seams a second client would meet, in general code:

- **`/push` and `/wake` speak hook JSON.** The body is the hook's stdin as Claude Code sent it (`/push`
  uses `prompt`, `session_id`, `cwd`, `transcript_path`; `/wake` uses `cwd`, `session_id`, `source`), and
  the reply is what the hook prints, text wrapped in `hookSpecificOutput.additionalContext`.
- **The push reads one thing from the client's disk:** the session's last compaction, from the transcript
  at `transcript_path`, and only if that path is under `~/.claude/projects`. Without it, a memory pushed
  before a compaction isn't pushed again for 30 minutes.
- **The tool-use id** is read from `claudecode/toolUseId` in the MCP request's `_meta`
  (`server._tool_use_id`). Without it a note is matched by its key alone.
- **A wrap-up with no note** looks for its own call in `~/.claude/projects` (`config.CLAUDE_PROJECTS`). If
  that fails too, the moment is filed under `wrap-<time>` with no project and a warning.
- **A successful wrap-up is recognized in the copy** by a tool call whose name contains `memory-layer` and
  ends in `__wrap_up`, and a result record with `memory: "wrap_up"` and `ok: true`. Ingest starts reading
  after it. The converter also replaces memory-layer's own tool results with a one-line marker, so memory
  isn't fed back into memory.
- **The writer of a summary** is the session's own model id, handed to `claude -p --model`
  (`ingest.writer_for`). A session held by a model `claude` doesn't offer would fail its summary, be
  counted and given up after 3 tries; `--model` on a hand run of ingest overrides it.
- **Facts come only from the `claude` backend.** With `thinker.backend = "local"` a stretch gets its
  moment and no facts (`summarize.py`).
- **`who` is `user`, `claude` or `both`** (`memory.WHO`). Another assistant's own facts would be stored as
  `claude`.
- **`MEMORY_LAYER_CLIENT=code`** (set by the service's unit) marks a wrap-up whose session wasn't found as
  a Code session; a moment's `source` has only `code` and `chat`.
- **The rule for what belongs in memory** is read by the writing call from a skill file,
  `skills/memory-keep/SKILL.md`, the section "Does it belong in memory?" (`summarize.belongs_rule`), so
  sessions and the worker follow one rule. The file is Claude Code's format; the section is plain text.
- **`passages` by session id** accepts only ids made of hex digits and dashes (`passages.SESSION_ID`); by
  moment or fact id it takes any session.
- **`recall`'s passages leave out the session asking** only when the hook's note names it (Claude Code's
  PreToolUse hook); without one, a client's recall may get its own session's words back.
- **The finder** relies on a resumed session copying its earlier messages with the same `uuid`s.

## What another client would have to provide

1. **Capture of turns.** After each reply and at a session's end, send the new turns to `/turns` in the
   copy's format: a converter from its own transcript format (the counterpart of `convert.py`'s
   `Converter`), a stable session id, a count and hash of what was sent so a resend is safe, and
   redaction before sending (`convert.redact` is reusable). A catch-up for what was missed while the
   service was down.
2. **Context at session start.** Call `/wake` with the session's id and folder, and put the text into the
   new session's context.
3. **Context beside each message.** Call `/push` with the user's message before the model sees it, and
   put what comes back beside the message. It must be fast and must never hold a message up: the push
   gives up rather than wait.
4. **The MCP tools.** Connect to `/mcp` with the bearer token, or run the stdio server.
5. **Which session is calling.** Post a note to `/note` just before `wrap_up`, `remember` and `recall`,
   ideally with a tool-use id the MCP request also carries. Without it a wrap-up has no session and no
   project.
6. **A model for the writing.** The worker and the night need a model that returns JSON to a schema: a
   backend in `thinker.py`, and model names it accepts. The model that had the session should write its
   summary, so the backend should be able to run that model.
7. **The how-to for its assistant.** The MCP instructions come for free; the skills would need the
   client's own format, or to be folded into its instructions.
8. **A way to switch itself off** for test runs, as `MEMORY_LAYER_OFF=1` does for the hooks.

## Not built

- Any client other than Claude Code.
- A client-neutral request and reply for `/push` and `/wake`.
- A model backend other than `claude -p` and the local Ollama model.
- The client's name on a memory: the header of a session copy has it, moments and facts don't.
- A value of `who` for an assistant that isn't Claude.
- Prompts that name the assistant from a setting, the way they name the user.
- An installer for anything but the Claude Code plugin.

## Where to look

- General: `memory_layer/service.py` (the routes), `server.py` (the tools), `turns.py` (the copy and its
  protocol), `transcript.py` (`from_records`, `take_hook_note`), `ingest.py`, `summarize.py`,
  `thinker.py` (`ask`), `night.py`.
- Claude Code: `.claude-plugin/`, `hooks/`, `skills/`, `scripts/install_plugin.sh`;
  `memory_layer/convert.py` (`Converter`), `wake_client.py`, `push_client.py`, `tool_call_hook.py`,
  `archive_transcript.py`; `thinker._ask_claude`; `transcript.find_tool_call`;
  `config.CLAUDE_PROJECTS`.
- The seams: `server._tool_use_id`, `push_hook.respond` and `claude_transcript`, `wake_hook.respond`,
  `ingest.writer_for`, `summarize.belongs_rule`, `memory.WHO`.
