#!/usr/bin/env bash
# Install memory-layer's Claude Code plugin from this clone (docs/plugin.md), for the user (every project).
# Safe to run again. On a machine that had the client before the plugin (hooks in ~/.claude/settings.json,
# the `memory-layer` MCP entry in ~/.claude.json, skill links in ~/.claude/skills), it first backs those up
# and removes them: with both, every message would be pushed twice.
# The plugin's settings: on the machine with the memory (a data root with system/service.token) they are
# filled in from it; anywhere else run `/plugin configure memory-layer@memory-layer` in Claude Code.
# Takes effect in sessions started afterwards.
set -euo pipefail
repo="$(cd "$(dirname "$0")/.." && pwd)"
data="${MEMORY_LAYER_DATA:-$HOME/.local/share/memory-layer/data}"
py="$(command -v python3)"

# 1. The client from before the plugin, backed up, then removed.
backup="$HOME/.claude/backups/memory-layer-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$backup"
for f in "$HOME/.claude/settings.json" "$HOME/.claude.json"; do [ -f "$f" ] && cp -p "$f" "$backup/"; done
"$py" -I - "$HOME/.claude/settings.json" <<'EOF'
import json, os, sys
path = sys.argv[1]
try:
    s = json.load(open(path, encoding="utf-8"))
except FileNotFoundError:
    sys.exit(0)
hooks, removed = s.get("hooks") or {}, 0
for event in list(hooks):
    kept = []
    for group in hooks[event]:
        inner = [h for h in group.get("hooks", []) if "memory_layer/" not in str(h.get("command", ""))]
        removed += len(group.get("hooks", [])) - len(inner)
        if inner:
            kept.append({**group, "hooks": inner})
    if kept:
        hooks[event] = kept
    else:
        del hooks[event]
if removed:
    if hooks:
        s["hooks"] = hooks
    else:
        s.pop("hooks", None)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)
    print(f"old client: {removed} memory-layer hook(s) removed from {path}")
EOF
if claude mcp get memory-layer >/dev/null 2>&1; then
  claude mcp remove memory-layer -s user >/dev/null && echo "old client: the memory-layer MCP entry removed"
fi
for link in "$HOME"/.claude/skills/*; do
  [ -L "$link" ] || continue
  case "$(readlink "$link")" in "$repo"/skills/*|*/memory-layer/skills/*)
    echo "$(basename "$link") -> $(readlink "$link")" >> "$backup/skill-links.txt"
    rm "$link"; echo "old client: skill link $(basename "$link") removed" ;;
  esac
done
echo "backups (to switch back): $backup"

# 2. This clone as a marketplace, and the plugin from it (it runs from this folder, not a copy). A
# marketplace of that name from another folder (a moved clone, a worktree) is replaced, or every hook
# would keep running from there.
was="$("$py" -I -c 'import json,sys
try: print(json.load(open(sys.argv[1]))["extraKnownMarketplaces"]["memory-layer"]["source"].get("path", ""))
except Exception: pass' "$HOME/.claude/settings.json")"
if [ -n "$was" ] && [ "$was" != "$repo" ]; then
  echo "marketplace memory-layer pointed at $was: replacing it with $repo"
  claude plugin marketplace remove memory-layer 2>&1 | tail -1
fi
[ "$was" = "$repo" ] || claude plugin marketplace add "$repo" 2>&1 | tail -1
claude plugin install memory-layer@memory-layer 2>&1 | tail -1

# 3. Its settings, where this machine has the memory.
if [ -f "$data/system/service.token" ]; then  # the address and token as the service has them (config.py)
  "$py" -I -c 'import json,sys; sys.path.insert(0, sys.argv[1])
from memory_layer.config import SERVICE_TOKEN_FILE, SERVICE_URL
print(json.dumps({"url": SERVICE_URL, "token": SERVICE_TOKEN_FILE.read_text().strip()}))' "$repo" \
    | claude plugin configure memory-layer@memory-layer --values-stdin | tail -1
elif [ -d "$data" ]; then  # the memory is here, but its service has never started: it makes the token
  echo "the service hasn't made its token yet ($data/system/service.token): start memory-service, then run this again" >&2
  exit 1
else
  echo "no data root here: in Claude Code run /plugin configure memory-layer@memory-layer (address and token)"
fi
echo "memory-layer plugin installed; new sessions use it."
