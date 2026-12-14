# The Claude Code plugin

The client side of memory-layer is one Claude Code plugin, and the plugin is this repo. It carries the MCP
entry, the hooks and the skills, and reads the service's address and token from its own two settings. A
machine needs only a clone of this repo and a service it can reach. What a client is in general, and what
here is specific to Claude Code: [clients.md](clients.md).

## What is in it

- **`.claude-plugin/plugin.json`:** the plugin, its two settings, and the MCP server `memory-layer`: HTTP,
  at `${user_config.url}/mcp`, with `Authorization: Bearer ${user_config.token}`. The server is declared
  inline here, not in a root `.mcp.json`, which Claude Code would also load as project config when working
  in this repo.
- **`.claude-plugin/marketplace.json`:** the repo as its own marketplace, so the plugin installs as
  `memory-layer@memory-layer`.
- **`hooks/hooks.json`:** five hook registrations ([service.md](service.md), "The hooks"):

  | Event | Script | Does |
  |---|---|---|
  | SessionStart | `wake_client.py` | prints the rules and the wake note from `/wake`; starts the transcript catch-up |
  | UserPromptSubmit | `push_client.py` | sends the message to `/push`, prints what comes back |
  | PreToolUse, matched to memory-layer's `wrap_up`, `remember`, `recall` | `tool_call_hook.py` | leaves a note saying which session makes the call |
  | Stop, SessionEnd | `archive_transcript.py` | sends the session's new lines to `/turns` |

- **`hooks/run`:** runs one hook script. It uses the memory's venv where there is one
  (`~/.local/share/memory-layer/venv`, or `MEMORY_LAYER_PYTHON`), else the system `python3` if it is 3.11
  or newer, else it does nothing. Always with `python -I`.
- **`skills/`:** `memory-find`, `memory-keep`, `memory-wrap-up`, `memory-review` and `notes-lint`, shown in
  Claude Code as `memory-layer:<name>`. The MCP server's instructions tell a session which to load when.

The plugin's MCP server is named `memory`, so tool names become `mcp__plugin_memory-layer_memory__<tool>`
and the client shows `plugin:memory-layer:memory` (the plugin's name once, not twice). `convert.py`,
`transcript.py` and `tool_call_hook.py` match any tool name that contains `memory-layer` and ends in
`__<tool>`, so a plain `mcp__memory-layer__<tool>` entry and older sessions' `..._memory-layer__<tool>` are
recognized too; the hook matcher in `hooks/hooks.json` names both forms.

## Rules the hooks keep

- **A hook never breaks a session.** Any error exits 0 with nothing printed. With no Python, or one older
  than 3.11, the hook does nothing.
- **Standard library only on the fast path.** The store and numpy are imported only by the fallbacks on
  the machine that has the memory (the push and the wake built locally when the service doesn't answer).
- **They run from the clone.** A plugin installed from a local folder runs from that folder, so a saved
  change to a hook, `data_root.py` or anything it imports runs in every session's next hook call. Build
  risky changes in a git worktree.
- **`MEMORY_LAYER_OFF=1` turns every hook off,** for `claude -p` test runs that mustn't be woken, pushed
  to or remembered as sessions.

## Settings

- **`url`:** the service's address, without `/mcp`. Default `http://127.0.0.1:8730`. A QEMU guest with user
  networking reaches its host's loopback at `http://10.0.2.2:8730`, so the service needs no change for it.
- **`token`:** the service's token, the content of `system/service.token` in its data root. Marked
  sensitive in the manifest, so Claude Code keeps it with its credentials, not in `settings.json`.

Hooks get both as environment variables, `CLAUDE_PLUGIN_OPTION_URL` and `CLAUDE_PLUGIN_OPTION_TOKEN`. When
one isn't there, the hooks fall back to this machine's own: `MEMORY_LAYER_URL` or `service.host` and
`service.port` from `settings.toml`, and the token file (`push_client.service_url`, `service_token`). When
`MEMORY_LAYER_DATA` names a data root (a test, a scratch run), the plugin's settings are ignored, so the
run talks to its own service and never to the live one.

## Installing

`bash scripts/install_plugin.sh`, safe to run again; `scripts/install.sh` calls it after the units.
It needs the `claude` command. It:

1. backs up `~/.claude/settings.json` and `~/.claude.json` to `~/.claude/backups/memory-layer-<time>/`;
2. removes a hand-made memory-layer client if there is one (hooks in `~/.claude/settings.json` whose
   command names `memory_layer/`, an MCP entry called `memory-layer`, skill links into this repo's
   `skills/`, listed in the backup's `skill-links.txt`): with both installed, every message would be
   pushed twice;
3. adds this clone as the marketplace `memory-layer`, replacing one of that name that points at another
   folder (a moved clone, a worktree), and installs the plugin for the user, so for every project;
4. fills in both settings from the data root, where the machine has one with a `system/service.token`.
   A data root whose service has never started has no token yet: it stops and says to start the service
   first. With no data root: `/plugin configure memory-layer@memory-layer` in Claude Code.

Sessions started afterwards use it.

Removing it: `claude plugin uninstall memory-layer@memory-layer`. The two backed-up files and
`skill-links.txt` are what was there before.

## A machine with only the plugin

No data root, so no local fallbacks (`data_root.missing()`), and the hooks never create one:

- **The PreToolUse note** goes to the service's `POST /note`, which writes it where the server looks
  (`transcript.take_hook_note`); on the memory's machine the hook writes that file itself. If the service
  doesn't take it there is no note, and `wrap_up` falls back to looking for the call in Claude Code's own
  transcripts, which only works on the service's machine.
- **The push hook** prints nothing when the service doesn't answer; on the memory's machine it does the
  push itself.
- **The wake hook** keeps the text of the last wake that worked in the plugin's data folder
  (`CLAUDE_PLUGIN_DATA/last-wake.md`) and shows it, marked old, when the service doesn't answer. When the
  service refuses the token it says so first.
- **The transcript hook** keeps its cursors in `~/.local/state/memory-layer/turns/` (`XDG_STATE_HOME`), as
  on every machine, and the SessionStart catch-up sends what the service missed.

The link between machines is the deployer's: the service speaks plain HTTP and listens on `127.0.0.1`
unless `service.host` says otherwise ([service.md](service.md), "Transport").

Tested in `scripts/service_test.py` (part 6), with a home that has no data root.

## Where to look

- `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`, `hooks/hooks.json`, `hooks/run`,
  `skills/`.
- `memory_layer/wake_client.py`, `push_client.py` (`plugin_setting`, `service_url`, `service_token`,
  `ask_service`), `tool_call_hook.py`, `archive_transcript.py`.
- `memory_layer/data_root.py`: `missing()` (a machine with only the plugin), `off()`.
- `scripts/install_plugin.sh`.
- Tests: `scripts/service_test.py` (part 6), `scripts/skills_test.py`.
