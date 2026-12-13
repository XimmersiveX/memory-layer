#!/usr/bin/env bash
# Install memory-layer on this Linux machine from this clone, wherever it is: checks what it needs (and says
# all that is missing at once), the venv, the embedding model, the data root (only if there is none), the
# systemd user units, the Claude Code plugin, then a health check. Safe to run again: an existing data root
# is never touched, and the packages are installed again only when requirements.lock.txt changed.
# It installs neither Ollama nor Claude Code. `--check` runs only the health check and changes nothing.
set -euo pipefail
repo="$(cd "$(dirname "$0")/.." && pwd)"
base="$HOME/.local/share/memory-layer"
venv="$base/venv" data="$base/data" vpy="$base/venv/bin/python" token="$base/data/system/service.token"
ollama="${OLLAMA_HOST_URL:-http://127.0.0.1:11434}"  # for the first look; from step 3 on, as the settings have it
stamp="$venv/.memory-layer-lock.sha256"  # the lock's hash as last installed
repo_py() { (cd "$repo" && "$vpy" "$@"); }  # memory_layer is imported from the clone
venv_ok() { "$vpy" -c 'import mcp, numpy, uvicorn, starlette, ollama, pydantic, anyio' >/dev/null 2>&1; }  # the lock's top level

usage() { echo "usage: bash scripts/install.sh [--name NAME] [--check]
  --name NAME  how the prompts name you (user.name in settings.toml), for a new data root
  --check      only check the install; changes nothing"; }
name="" check_only=0
while [ $# -gt 0 ]; do
  case "$1" in
    --name) [ $# -ge 2 ] || { usage >&2; exit 2; }; name="$2"; shift 2 ;;
    --check) check_only=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
  esac
done
if [ -n "${MEMORY_LAYER_DATA:-}" ] && [ "$MEMORY_LAYER_DATA" != "$data" ]; then
  echo "MEMORY_LAYER_DATA is $MEMORY_LAYER_DATA, but the units and hooks use $data: unset it and run again" >&2
  exit 1
fi
unset MEMORY_LAYER_DATA

# claude as the worker runs it: without what a Claude Code session sets for its children (thinker._clean_env).
clean_claude() {
  local drop=() v
  for v in $(compgen -e); do
    case "$v" in CLAUDE_CODE_OAUTH_TOKEN) ;; CLAUDECODE|ANTHROPIC_BASE_URL|CLAUDE_CODE_*|CLAUDE_AGENT_SDK_*) drop+=(-u "$v") ;; esac
  done
  env "${drop[@]}" claude "$@"
}

# The health check: one line per item, exit 1 if any failed.
health() {
  set +e  # every item is checked; the failures are counted, not fatal
  local failed=0 out svc tries=1
  item() { if [ "$2" = 0 ]; then echo "ok    $1"; else echo "FAIL  $1: $3"; failed=1; fi; }
  venv_ok; item "venv packages" $? "bash scripts/install.sh"
  out="$(repo_py -c 'from memory_layer import data_root as d
print(" ".join(s for s in d.SPACES if not d.store(s).is_file()))' 2>&1)"
  [ -z "$out" ]; item "data root and its three stores ($data)" $? "missing: $out"
  systemctl --user is-active -q memory-service.service; svc=$?
  [ "$svc" = 0 ] && tries=20  # a unit that runs may have just (re)started: give it a few seconds; a stopped one, none
  repo_py - "$tries" <<'EOF' >/dev/null 2>&1
import sys, time, urllib.error, urllib.request
from memory_layer.config import SERVICE_TOKEN_FILE, SERVICE_URL
for _ in range(int(sys.argv[1])):
    try:
        with urllib.request.urlopen(SERVICE_URL + "/health", timeout=2) as r:
            if r.read() == b"ok":
                break
    except OSError:
        pass
    time.sleep(0.5)
else:
    sys.exit(1)
# ...and takes the data root's token: /note answers a wrong one with 401, and a body that is no object with 400
# before it keeps anything.
req = urllib.request.Request(SERVICE_URL + "/note", data=b"[]", headers={
    "Authorization": "Bearer " + SERVICE_TOKEN_FILE.read_text().strip(), "Content-Type": "application/json"})
try:
    urllib.request.urlopen(req, timeout=5).close()
except urllib.error.HTTPError as e:
    sys.exit(0 if e.code == 400 else 1)
sys.exit(1)
EOF
  item "the service answers and takes its token" $? "systemctl --user restart memory-service; journalctl --user -u memory-service; a refused token: bash scripts/install_plugin.sh"
  item "memory-service.service active" "$svc" "bash scripts/night/install-units.sh"
  out="$(repo_py -c 'from memory_layer import memory
from memory_layer.config import EMBED_MODEL
print(EMBED_MODEL); memory.embed("ok")' 2>/dev/null)"  # as the service embeds: its model, its address
  item "Ollama embeds with ${out:-the embedding model}" $? "start Ollama, then: ollama pull ${out:-the embedding model}"
  systemctl --user is-enabled -q memory-worker.timer memory-night.timer
  item "memory-worker.timer and memory-night.timer enabled" $? "bash scripts/night/install-units.sh"
  # As the worker's unit would find it: thinker.claude_exe in settings.toml, else `claude` on systemd's PATH.
  systemd-run --user --pipe --wait -q --working-directory="$repo" "$vpy" -c \
    'import sys; from memory_layer.config import CLAUDE_EXE; sys.exit(not CLAUDE_EXE)' >/dev/null 2>&1
  item "claude found from a systemd user unit (the worker and night need it)" $? \
    "set thinker.claude_exe in $data/settings.toml to $(command -v claude || echo "claude's full path")"
  claude plugin list 2>/dev/null | grep -q memory-layer
  item "the Claude Code plugin" $? "bash scripts/install_plugin.sh"
  # One small call the way the worker makes them (thinker._ask_claude): its claude, its flags, its cleaned
  # environment, an empty folder so no CLAUDE.md is read. Not through thinker.ask, which logs to the data root.
  out="$(MEMORY_LAYER_OFF=1 repo_py - <<'EOF' 2>&1
import json, subprocess, sys, tempfile
from memory_layer import thinker
from memory_layer.config import CLAUDE_EXE
if not CLAUDE_EXE:
    sys.exit("claude not found")
say = "Reply with the single word ok."
with tempfile.TemporaryDirectory() as tmp:
    p = subprocess.run([CLAUDE_EXE, "-p", "--output-format", "json", "--model", "haiku", "--tools", "",
                        "--strict-mcp-config", "--setting-sources", "", "--no-session-persistence",
                        "--system-prompt", say], input=say, capture_output=True, text=True, cwd=tmp,
                       env=thinker._clean_env(), timeout=120)
try:
    ok = json.loads(p.stdout).get("is_error") is False
except ValueError:
    ok = False
sys.exit(0 if ok else ((p.stdout + p.stderr).strip()[:200].replace("\n", " ") or f"exit {p.returncode}"))
EOF
)"
  item "a model call through claude -p" $? "${out:+$out }(signed out? run claude, then /login)"
  return $failed
}
[ "$check_only" = 1 ] && { health; exit $?; }

# 1. What it needs, all at once, changing nothing.
missing=()
need() { missing+=("$1"$'\n'"      fix: $2"); }
[ "$(uname -s)" = Linux ] || need "Linux (this is $(uname -s))" "the installer is for Linux with systemd"
systemctl --user show-environment >/dev/null 2>&1 || need "a systemd user session" "log in to a desktop or: loginctl enable-linger \$USER"
py=""
if [ ! -x "$vpy" ]; then
  for p in python3 python3.14 python3.13 python3.12; do
    if command -v "$p" >/dev/null && "$p" -c 'import sys, venv, ensurepip; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then
      py="$(command -v "$p")"; break
    fi
  done
  if [ -z "$py" ]; then
    fix="install python 3.12 or newer (on Debian/Ubuntu also python3-venv)"
    python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null &&
      fix="add venv to $(python3 --version) (Debian/Ubuntu: sudo apt install python3-venv)"
    need "Python 3.12 or newer with venv and ensurepip" "$fix"
  fi
fi
command -v curl >/dev/null || need "curl" "install curl"
if ! command -v claude >/dev/null; then
  need "Claude Code (claude)" "install it: https://docs.claude.com/en/docs/claude-code"
elif ! clean_claude auth status 2>/dev/null | grep -q '"loggedIn": *true'; then
  need "Claude Code signed in" "run claude and sign in (/login)"
fi
curl -fsS -m 5 "$ollama/api/version" >/dev/null 2>&1 || need "Ollama answering at $ollama" "install Ollama (https://ollama.com) and start it"
if [ ${#missing[@]} -gt 0 ]; then
  echo "memory-layer needs:" >&2
  printf '  - %s\n' "${missing[@]}" >&2
  echo "nothing was changed." >&2
  exit 1
fi

# 2. The venv and the pinned packages (pip only when the lock changed or a package is missing).
[ -x "$vpy" ] || { echo "venv: $venv"; "$py" -m venv "$venv"; }
lock_hash="$(sha256sum "$repo/requirements.lock.txt" | cut -d' ' -f1)"
if venv_ok && [ "$(cat "$stamp" 2>/dev/null)" = "$lock_hash" ]; then
  echo "venv: packages up to date"
else
  # No pip there: a venv made by another tool, or one whose Python was upgraded under it (its packages went
  # with the old version's folder). Give it pip; only if that fails, build the venv again.
  "$vpy" -m pip --version >/dev/null 2>&1 || "$vpy" -m ensurepip >/dev/null 2>&1 \
    || { echo "venv: built again (its Python changed)"; "$vpy" -m venv --clear "$venv"; }
  "$vpy" -m pip install -q -r "$repo/requirements.lock.txt"
  echo "$lock_hash" > "$stamp"
  echo "venv: packages installed"
fi

# 3. The embedding model, as the settings name it (the defaults on a new install).
read -r model ollama < <(repo_py -c 'from memory_layer.config import EMBED_MODEL, OLLAMA_URL
print(EMBED_MODEL, OLLAMA_URL)') || { echo "couldn't read the settings (memory_layer.config)" >&2; exit 1; }
if curl -fsS -m 10 "$ollama/api/tags" | "$vpy" -c 'import json, sys
sys.exit(sys.argv[1] not in [m["name"] for m in json.load(sys.stdin)["models"]])' "$model"; then
  echo "ollama: $model is there"
elif command -v ollama >/dev/null; then
  OLLAMA_HOST="$ollama" ollama pull "$model"
else
  echo "Ollama lacks $model and there is no ollama command here: run 'ollama pull $model' where it runs" >&2
  exit 1
fi

# 4. The data root: made once; one that exists is the memory, left alone.
if [ -d "$data" ]; then
  echo "data root: $data exists, left alone"
  [ -f "$data/settings.toml" ] || echo "  (it has no settings.toml: cp $repo/templates/settings.toml $data/)"
  [ -z "$name" ] || echo "  (--name not applied: change user.name in $data/settings.toml or with the settings tool)"
else
  MEMORY_LAYER_DATA="$data" repo_py -c 'from memory_layer import memory; memory.connect().close()'
  cp "$repo/templates/settings.toml" "$data/settings.toml"
  if [ -z "$name" ] && [ -t 0 ]; then read -r -p "How should the prompts name you? (Enter to skip) " name || name=""; fi
  if [ -n "$name" ]; then
    MEMORY_LAYER_DATA="$data" repo_py -c 'import sys; from memory_layer import settings
settings.write("user.name", sys.argv[1])' "$name"
  fi
  # The starter rules every session gets (templates/how-we-work.md): theirs to change with notes_edit.
  MEMORY_LAYER_DATA="$data" repo_py -c 'import sys; from memory_layer import memory, notes
from memory_layer.config import WAKE_RULES_NOTE
con = memory.connect()
notes.create(con, WAKE_RULES_NOTE, open(sys.argv[1], encoding="utf-8").read(), reason="the starter rules, from the installer")
con.close()' "$repo/templates/how-we-work.md"
  echo "data root: $data made${name:+, user.name set}, with the starter rules note"
fi

# 5. The units (they run this clone), then the plugin, once the service has made its token.
bash "$repo/scripts/night/install-units.sh"
for _ in $(seq 60); do [ -f "$token" ] && break; sleep 0.5; done
if [ ! -f "$token" ]; then  # without it the plugin would be installed with no address or token
  echo "the service made no token in 30 s, so it didn't start: journalctl --user -u memory-service, then run this again" >&2
  exit 1
fi
bash "$repo/scripts/install_plugin.sh"

# 6. The health check.
echo
if health; then echo "memory-layer is installed. New Claude Code sessions use it."; else exit 1; fi
