"""Installer test: scripts/install.sh and scripts/night/install-units.sh, run in a throwaway HOME.

`claude`, `systemctl`, `systemd-run` and `ollama` are stubs first on PATH that log their argv; Ollama's HTTP API
is the real one (the model must be there). The venv is a wrapper around this Python plus the stamp that says
the lock is installed, so pip never runs. Covered:
  1. Preflight: everything missing (systemd, Python, the sign-in, Ollama) said at once, nothing changed.
     MEMORY_LAYER_DATA pointing elsewhere stops it.
  2. A full run: the data root with its three stores and settings.toml with the name (a quote and a space),
     the units with this clone as WorkingDirectory, the plugin step; the health check fails on the service.
  3. A second run leaves the data root byte for byte and says so; an existing data root is never written.
  4. install-units.sh from a clone whose path has a space, `&`, `|` and `%`; run twice, the same units.
  5. --check: exit 1 naming the service when it isn't running; with the real service on a spare port, it
     passes, and a full run then ends installed. The model call goes through claude -p cleaned, with
     MEMORY_LAYER_OFF=1.
Touches nothing outside the temp folder. Needs Ollama; no Claude calls.
Run: ~/.local/share/memory-layer/venv/bin/python scripts/install_test.py
"""

import hashlib
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="memory-layer-install-test-"))
LOG = TMP / "stubs.log"
STUBS = TMP / "stubs"
OLD_PY = TMP / "old-python"  # python3, python3.12-14 that are "too old"


def spare_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


PORT = spare_port()
BASE_ENV = {k: v for k, v in os.environ.items() if not k.startswith(("MEMORY_LAYER_", "XDG_"))}
results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ""))
    results.append(ok)


def stub(folder: Path, name: str, body: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text("#!/bin/bash\n" + body)
    (folder / name).chmod(0o755)


LOGLINE = 'cat >/dev/null; printf "%q " "$(basename "$0")" "$@" >> "$STUB_LOG"; echo >> "$STUB_LOG"\n'
stub(STUBS, "claude", LOGLINE + """echo "  env OFF=${MEMORY_LAYER_OFF-} CLAUDECODE=${CLAUDECODE-unset}" >> "$STUB_LOG"
case "$1 $2" in
  "auth status") if [ -n "${STUB_SIGNED_OUT-}" ]; then echo '{"loggedIn": false}'; exit 1; fi
                 echo '{"loggedIn": true, "authMethod": "claude.ai"}' ;;
  "plugin list") echo "  memory-layer@memory-layer  enabled" ;;
  "mcp get") exit 1 ;;
  -p*) echo '{"type":"result","is_error":false,"result":"ok"}' ;;
esac
exit 0
""")
stub(STUBS, "systemctl", LOGLINE + """case "$*" in
  "--user show-environment") [ -z "${STUB_NO_SYSTEMD-}" ] || exit 1; echo "PATH=/usr/bin" ;;
  *"restart memory-service.service"*)  # the service makes its token on start
    d="$HOME/.local/share/memory-layer/data"
    [ -d "$d" ] && [ ! -f "$d/system/service.token" ] && mkdir -p "$d/system" && echo stub-token > "$d/system/service.token" ;;
  *is-active*|*is-enabled*) [ -n "${STUB_UNITS_UP-}" ] || exit 3 ;;
esac
exit 0
""")
stub(STUBS, "systemd-run", LOGLINE + "echo /usr/bin/claude\n")
stub(STUBS, "ollama", LOGLINE)
for p in ("python3", "python3.14", "python3.13", "python3.12"):
    stub(OLD_PY, p, "exit 1\n")


def new_home(name: str, venv: bool = True) -> Path:
    home = TMP / name
    home.mkdir()
    if venv:  # a wrapper, not a symlink (that would lose the venv), and the stamp that skips pip
        v = home / ".local/share/memory-layer/venv"
        (v / "bin").mkdir(parents=True)
        (v / "bin/python").write_text('#!/bin/sh\ncase "$*" in *"-m pip install"*) echo "pip blocked in the test" >&2; exit 1 ;; esac\n'
                                      f'exec "{sys.executable}" "$@"\n')  # this Python is the live venv's
        (v / "bin/python").chmod(0o755)
        (v / ".memory-layer-lock.sha256").write_text(
            hashlib.sha256((ROOT / "requirements.lock.txt").read_bytes()).hexdigest() + "\n")
    return home


def run(home: Path, *args: str, script: Path = ROOT / "scripts/install.sh", path_first: str = "", **extra):
    LOG.write_text("")
    env = dict(BASE_ENV)
    env.update(HOME=str(home), STUB_LOG=str(LOG), MEMORY_LAYER_PORT=str(PORT), CLAUDECODE="1",
               PATH=(path_first + ":" if path_first else "") + f"{STUBS}:{os.environ['PATH']}", **extra)
    r = subprocess.run(["bash", str(script), *args], env=env, stdin=subprocess.DEVNULL, capture_output=True,
                       text=True, timeout=300)
    return r.returncode, r.stdout + r.stderr, LOG.read_text()


def snapshot(folder: Path) -> dict:
    return {str(p.relative_to(folder)): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
            for p in sorted(folder.rglob("*")) if p.is_file()}


service = None
try:
    # 1. Preflight.
    home = new_home("preflight", venv=False)
    code, out, log = run(home, path_first=str(OLD_PY), STUB_SIGNED_OUT="1", STUB_NO_SYSTEMD="1",
                         OLLAMA_HOST_URL=f"http://127.0.0.1:{spare_port()}")
    wanted = ["a systemd user session", "Python 3.12 or newer", "Claude Code signed in", "Ollama answering"]
    check("preflight fails", code == 1, out)
    check("preflight names every missing thing at once, each with a fix",
          all(w in out for w in wanted) and out.count("fix:") == len(wanted), out)
    check("preflight changes nothing", sorted(os.listdir(home)) == [] and "nothing was changed" in out,
          str(list(home.rglob("*"))))
    code, out, _ = run(new_home("elsewhere"), MEMORY_LAYER_DATA=str(TMP / "other"))
    check("MEMORY_LAYER_DATA elsewhere stops it", code == 1 and "unset it" in out and not (TMP / "other").exists(), out)

    # 2. A full run.
    home = new_home("full")
    data = home / ".local/share/memory-layer/data"
    name = 'Ann "Bee" O\'Neil'
    code, out, log = run(home, "--name", name)
    stores = [data / s for s in ("memory/store.db", "personal/store.db", "library/store.db")]
    check("full run: pip skipped on a current venv", "packages up to date" in out, out)
    check("full run: the model is there, no pull", "is there" in out and "ollama pull" not in log, out)
    check("full run: the data root with its three stores", all(s.is_file() for s in stores), out)
    toml = tomllib.loads((data / "settings.toml").read_text()) if (data / "settings.toml").exists() else {}
    check("full run: settings.toml from the template with the name", toml.get("user", {}).get("name") == name
          and (data / "settings.toml").read_text().startswith((ROOT / "templates/settings.toml").read_text()[:40]),
          str(toml.get("user")))
    rules = subprocess.run([sys.executable, "-c", "from memory_layer import memory, notes; con = memory.connect(); "
                            "n = notes.get(con, 'how-we-work.md'); print(n['kind'], n['rev']); print(n['body'])"],
                           cwd=ROOT, env={**BASE_ENV, "MEMORY_LAYER_DATA": str(data)}, capture_output=True, text=True)
    check("full run: the starter rules note, a rule at rev 1, as the template has it",
          rules.stdout.startswith("rule 1\n") and (ROOT / "templates/how-we-work.md").read_text() in rules.stdout,
          rules.stdout[:200] + rules.stderr[-300:])
    units = home / ".config/systemd/user"
    for f in ("memory-service.service", "memory-worker.service", "memory-night.service"):
        text = (units / f).read_text() if (units / f).exists() else ""
        check(f"full run: {f} runs this clone", f"\nWorkingDirectory={ROOT}\n" in text, text[:300])
    check("full run: the timers copied", all((units / t).exists() for t in ("memory-worker.timer", "memory-night.timer")))
    check("full run: the units enabled and the service restarted",
          "restart memory-service.service" in log and "enable --now memory-night.timer" in log, log)
    check("full run: the plugin installed", "claude plugin install memory-layer@memory-layer" in log
          and "claude plugin configure" in log, log)
    check("full run: health check runs and fails on the service", code == 1 and
          "FAIL  the service answers" in out and "ok    data root" in out and "ok    venv packages" in out, out)

    # 3. Again: the data root untouched; an existing one never written.
    before = snapshot(data)
    code, out, log = run(home, "--name", "Someone Else")
    check("second run: the data root byte for byte", snapshot(data) == before)
    check("second run: says it left it alone, --name not applied", "exists, left alone" in out and
          "--name not applied" in out, out)
    home2 = new_home("existing")
    data2 = home2 / ".local/share/memory-layer/data"
    data2.mkdir(parents=True)
    (data2 / "settings.toml").write_text("# mine\n")
    run(home2, "--name", "X")
    made = sorted(str(p.relative_to(data2)) for p in data2.rglob("*") if p.parent.name != "system")
    check("an existing data root is never written (system/service.token is the stub service's)",
          made == ["settings.toml", "system"]
          and (data2 / "settings.toml").read_text() == "# mine\n", str(list(data2.rglob("*"))))

    # 4. A clone path systemd needs escaped.
    odd = TMP / "my clones & co|50%" / "memory-layer"
    shutil.copytree(ROOT / "scripts/night", odd / "scripts/night")
    home3 = new_home("odd")
    code, out, _ = run(home3, script=odd / "scripts/night/install-units.sh")
    first = {f.name: f.read_text() for f in (home3 / ".config/systemd/user").iterdir()}
    code2, _, _ = run(home3, script=odd / "scripts/night/install-units.sh")
    again = {f.name: f.read_text() for f in (home3 / ".config/systemd/user").iterdir()}
    want = f"WorkingDirectory={str(odd).replace('%', '%%')}"
    src = (ROOT / "scripts/night/memory-service.service").read_text()
    check("odd path: WorkingDirectory escaped (% doubled, the rest as is)", code == 0 and
          want in first.get("memory-service.service", "").splitlines(), out)
    check("odd path: only that line differs from the repo's unit", [
        a for a, b in zip(src.splitlines(), first.get("memory-service.service", "").splitlines()) if a != b] ==
        ["WorkingDirectory=%h/Work/memory-layer"])
    check("odd path: a second run writes the same units", code2 == 0 and first == again and len(first) == 5,
          str(sorted(first)))

    # 5. --check, without and with the service.
    code, out, log = run(home, "--check")
    check("--check without the service: exit 1, names the service", code == 1 and
          "FAIL  the service answers" in out and "FAIL  memory-service.service active" in out, out)
    service = subprocess.Popen([sys.executable, "-m", "memory_layer.service"], cwd=ROOT,
                               env={**BASE_ENV, "HOME": str(home), "MEMORY_LAYER_DATA": str(data),
                                    "MEMORY_LAYER_PORT": str(PORT), "PYTHONWARNINGS": "ignore"},
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    for _ in range(100):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=2) as r:
                if r.read() == b"ok":
                    break
        except OSError:
            time.sleep(0.1)
    code, out, log = run(home, "--check", STUB_UNITS_UP="1")
    check("--check with the service up: every item ok", code == 0 and "FAIL" not in out and out.count("ok    ") == 9, out)
    check("--check changes nothing in the data root's settings and stores",
          all(snapshot(data).get(k) == v for k, v in before.items() if k.endswith(("settings.toml", ".db"))))
    check("--check: claude -p with the thinker's flags, cleaned, MEMORY_LAYER_OFF=1",
          "--strict-mcp-config" in log and "--no-session-persistence" in log and "--tools ''" in log
          and "env OFF=1 CLAUDECODE=unset" in log, log)
    check("--check: claude looked for on the systemd user PATH", "systemd-run --user --pipe --wait" in log, log)
    code, out, _ = run(home, STUB_UNITS_UP="1")
    check("a full run with everything up ends installed", code == 0 and "memory-layer is installed" in out, out)
finally:
    if service:
        service.terminate()
        try:
            service.wait(10)
        except subprocess.TimeoutExpired:
            service.kill()
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
