# The Claude Code plugin

The client is one Claude Code plugin: the repo itself. It carries the MCP entry, the five hooks and the
skills, and reads the service's address and token from its own settings, so a machine needs only a clone
of this repo and a reachable service.

## What is in it

- `.claude-plugin/plugin.json`: the plugin, its two settings and the MCP server `memory-layer` (HTTP,
  `${user_config.url}/mcp` with `Authorization: Bearer ${user_config.token}`). Inline here, not in a root
  `.mcp.json`, which Claude Code would also load as project config in this repo.
- `.claude-plugin/marketplace.json`: the repo as its own marketplace (`memory-layer@memory-layer`).
- `hooks/hooks.json`: SessionStart, UserPromptSubmit, PreToolUse (memory-layer's `wrap_up`, `remember`,
  `recall`), Stop, SessionEnd (`docs/service.md`, "The hooks"). Each runs `hooks/run <script>`, which uses
  the memory's venv where it is installed and the system `python3` elsewhere (the fast path is standard
  library only; checked with Python 3.14 and no data root).
- `skills/`: every skill, shown as `memory-layer:<name>`.

Tool names become `mcp__plugin_memory-layer_memory-layer__<tool>`; `convert.py` and `tool_call_hook.py`
also match the plain `mcp__memory-layer__<tool>`.

## Settings

- `url`: the service's address, without `/mcp`. Default `http://127.0.0.1:8730`. A QEMU guest with
  user networking reaches the host's loopback at `http://10.0.2.2:8730`, so the service needs no change.
- `token`: the service's `system/service.token`. Sensitive: Claude Code keeps it in its secure storage
  (on Linux, `~/.claude/.credentials.json`), never in settings.json.

Hooks get them as `CLAUDE_PLUGIN_OPTION_URL` and `CLAUDE_PLUGIN_OPTION_TOKEN` (the sensitive one too). A
setting that was never set is not in the environment even with a default, so the hooks fall back to the local `settings.toml` and token file
(`push_client.service_url`, `service_token`).

## Installing

`bash scripts/install_plugin.sh` (safe to run again): backs up `~/.claude/settings.json` and
`~/.claude.json` to `~/.claude/backups/memory-layer-<time>/`, removes any hand-made client entries (hooks
in `~/.claude/settings.json`, an MCP entry in `~/.claude.json`, skill links; both together would push every
message twice), adds this clone as a marketplace, installs
the plugin for the user, and fills in both settings where the machine has the data root. Anywhere else:
`/plugin configure memory-layer@memory-layer` in Claude Code. New sessions pick it up.

A plugin from a local folder runs from that folder (`CLAUDE_PLUGIN_ROOT` is the clone; Claude Code also
keeps a copy under `~/.claude/plugins/cache/`, unused for hooks): an edit to a hook applies to the next
call. A marketplace added from a git URL is cloned by Claude Code instead.

Switching back: restore the two files from the backup folder, relink the skills listed in its
`skill-links.txt`, and `claude plugin uninstall memory-layer@memory-layer`.

## A machine with only the plugin

No data root, so no local fallbacks (`data_root.missing()`):

- The PreToolUse hook's note goes to the service's `POST /note`, which writes it where `take_hook_note`
  looks (on the memory's machine the hook writes that file itself). If the service
  doesn't take it there is no note, and `wrap_up` falls back to its own transcript lookup.
- The push hook prints nothing when the service doesn't answer (on the memory's machine it pushes itself).
- The wake hook keeps the text of the last wake that worked in the plugin's data folder
  (`CLAUDE_PLUGIN_DATA/last-wake.md`) and shows it, marked old, when the service doesn't answer.
- The transcript hook keeps its cursors in `~/.local/state/memory-layer/turns/` as everywhere, and the
  SessionStart catch-up sends what the service missed.

Tested in `scripts/service_test.py` (section 6) with a home that has no data root.
