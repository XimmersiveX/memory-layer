"""Service test: the memory service over HTTP (memory_layer/service.py, docs/service.md).

  1. The service starts on a spare port with a throwaway store; /health answers without a token.
  2. Without the token (or with a wrong one) /mcp and /push are refused.
  3. MCP over HTTP: the same eleven tools as the stdio server (seven, plus the four note tools); remember then recall finds the fact.
  4. /push: a message that matches the fact gets it pushed back as the hook's JSON; a short one gets "".
  5. push_client.py (the hook): with the service up it prints the service's answer; with the service
     stopped it does the push itself, the same answer. Each in its own session: a memory pushed into a
     session isn't pushed into it again for PUSH_REPEAT_MINUTES.
  6. The plugin on a machine with only the plugin (no data root; address, token and data folder from the
     plugin's settings, docs/plugin.md): the PreToolUse hook's note reaches the server through /note, the
     push and wake hooks get the service's answers and the wake is kept; with the service stopped the wake
     hook shows that kept copy, marked old, the others print nothing, and no data root is ever made.
Uses a throwaway data folder (data/service-test). Needs Ollama (embeddings); no Claude calls.
Run: ~/.local/share/memory-layer/venv/bin/python scripts/service_test.py
"""

import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "service-test"
shutil.rmtree(TEST_DATA, ignore_errors=True)
TEST_DATA.mkdir(parents=True)

with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    PORT = s.getsockname()[1]
URL = f"http://127.0.0.1:{PORT}"
ENV = {**{k: v for k, v in os.environ.items() if not k.startswith("MEMORY_LAYER_")},
       "MEMORY_LAYER_DATA": str(TEST_DATA), "MEMORY_LAYER_PORT": str(PORT), "PYTHONWARNINGS": "ignore"}

results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ""))
    results.append(ok)


def http(path: str, data: bytes | None = None, token: str | None = None) -> tuple[int, str]:
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(URL + path, data=data, headers=headers, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def text_of(result) -> str:
    return "\n".join(getattr(c, "text", str(c)) for c in result.content)


def hook(payload: dict, script: str = "push_client", env: dict | None = None) -> str:
    r = subprocess.run([sys.executable, "-I", str(ROOT / "memory_layer" / f"{script}.py")], env=env or ENV,
                       input=json.dumps(payload).encode(), capture_output=True, timeout=60)
    return r.stdout.decode()


def start():
    p = subprocess.Popen([sys.executable, "-m", "memory_layer.service"], cwd=ROOT, env=ENV,
                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    for _ in range(100):
        try:
            if http("/health") == (200, "ok"):
                return p
        except OSError:
            time.sleep(0.1)
    p.kill()
    raise SystemExit("the service didn't start: " + p.stderr.read().decode()[-2000:])


PLUGIN_HOME = TEST_DATA.parent / "service-test-plugin-home"  # a machine with only the plugin
shutil.rmtree(PLUGIN_HOME, ignore_errors=True)


def plugin_hook(script: str, payload: dict, token: str) -> str:
    """A hook as the plugin runs it on a machine with no data root."""
    return hook(payload, script, {**{k: v for k, v in ENV.items() if k != "MEMORY_LAYER_DATA"},
                                  "HOME": str(PLUGIN_HOME), "XDG_STATE_HOME": str(PLUGIN_HOME / "state"),
                                  "CLAUDE_PLUGIN_OPTION_URL": URL, "CLAUDE_PLUGIN_OPTION_TOKEN": token,
                                  "CLAUDE_PLUGIN_DATA": str(PLUGIN_HOME / "plugin-data")})


def memory_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


async def over_mcp(token: str) -> tuple[list[str], str, str, list[str]]:
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=60) as client:
        async with streamable_http_client(URL + "/mcp", http_client=client) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                init = await session.initialize()
                tools = sorted(t.name for t in (await session.list_tools()).tools)
                await session.call_tool("remember", {"text": "The secret test word for the memory layer is "
                                                     "'pomegranate'.", "who": "user", "status": "stated"})
                # Two sessions' notes for the same query; Claude Code's _meta names this call's.
                handoff = TEST_DATA / "system" / "handoff"
                handoff.mkdir(exist_ok=True)
                for tid, sid in (("toolu_mine", "s-mine"), ("toolu_other", "s-other")):
                    (handoff / f"recall-{tid}.json").write_text(json.dumps(
                        {"key": "secret test word", "session_id": sid, "at": memory_now()}))
                r = await session.call_tool("recall", {"query": "secret test word"},
                                            meta={"claudecode/toolUseId": "toolu_mine"})
                notes = sorted(p.name for p in handoff.glob("recall-*.json"))
                return tools, text_of(r), init.instructions or "", notes


service = start()
try:
    token = (TEST_DATA / "system" / "service.token").read_text().strip()
    check("starts; /health answers without a token", True)
    check("the token file is this user's only", oct((TEST_DATA / "system" / "service.token").stat().st_mode)[-3:] == "600")
    check("/push without the token: 401", http("/push", b"{}")[0] == 401)
    check("/push with a wrong token: 401", http("/push", b"{}", token="nope")[0] == 401)
    check("/mcp without the token: 401", http("/mcp", b"{}")[0] == 401)
    check("/wake without the token: 401", http("/wake", b"{}")[0] == 401)
    status, body = http("/wake", json.dumps({"session_id": "s-w", "cwd": "/home/x/garden"}).encode(), token=token)
    check("/wake: a SessionStart answer with the note", status == 200 and json.loads(body)["hookSpecificOutput"]
          ["hookEventName"] == "SessionStart" and "Memory wake note" in body, body[:300])
    check("/start-here without the token: 401", http("/start-here", b"{}")[0] == 401)
    status, body = http("/start-here", json.dumps({"session_id": "s-w", "cwd": "/home/x/garden"}).encode(), token=token)
    check("/start-here: empty for a folder whose project has no start-here note", status == 200 and body == "",
          f"{status} {body[:200]}")

    tools, recalled, instructions, notes = asyncio.run(over_mcp(token))
    check("MCP over HTTP: the same eleven tools", tools == ["moments", "notes_edit", "notes_history",
                                                             "notes_read", "passages", "recall", "remember", "review",
                                                             "settings", "threads", "wrap_up"], str(tools))
    check("...with the server's instructions", "long-term memory" in instructions)
    check("...remember, then recall finds it", "pomegranate" in recalled, recalled)
    check("...recall takes the hook note named by _meta's tool-use id, not the other session's",
          notes == ["recall-toolu_other.json"], str(notes))

    msg = {"session_id": "s-test", "cwd": "/home/x/garden", "transcript_path": "",
           "prompt": "What is the secret test word for the memory layer again?"}
    status, body = http("/push", json.dumps(msg).encode(), token=token)
    pushed = json.loads(body)["hookSpecificOutput"]["additionalContext"] if body else ""
    check("/push: a matching message gets the fact pushed", status == 200 and "pomegranate" in pushed, body[:300])
    check("/push: a short message gets nothing", http("/push", json.dumps({**msg, "prompt": "ok"}).encode(),
                                                      token=token) == (200, ""))
    check("/push: a broken body gets nothing, not an error", http("/push", b"not json", token=token) == (200, ""))
    # A memory pushed into a session isn't pushed into it again for 30 minutes, so each call is a new session.
    up = hook({**msg, "session_id": "s-up"})
    check("the hook with the service up: the service's answer", "pomegranate" in up and bool(json.loads(up)), up[:300])

    # 6. Only the plugin on this machine.
    check("/note refuses a call without the token", http("/note", b"{}")[0] == 401)
    call = {"session_id": "s-plug", "transcript_path": "", "cwd": "/home/x/garden", "tool_use_id": "toolu_plug",
            "tool_name": "mcp__plugin_memory-layer_memory__remember", "tool_input": {"text": "Figs  ripen."},
            "hook_event_name": "PreToolUse"}
    out = plugin_hook("tool_call_hook", call, token)
    sent = TEST_DATA / "system" / "handoff" / "remember-toolu_plug.json"
    note = json.loads(sent.read_text()) if sent.exists() else {}
    check("plugin: the PreToolUse note reaches the server through /note", out == "" and note.get("key") == "Figs ripen."
          and note.get("session_id") == "s-plug", str(note))
    plug = plugin_hook("push_client", {**msg, "session_id": "s-plug"}, token)
    check("plugin: the push hook gets the service's answer", "pomegranate" in plug, plug[:300])
    woke = plugin_hook("wake_client", {"session_id": "s-plug", "cwd": "/home/x/garden", "source": "startup"}, token)
    kept = PLUGIN_HOME / "plugin-data" / "last-wake.md"
    check("plugin: the wake hook gets the wake note and keeps it", "Memory wake note" in woke and kept.exists()
          and "Memory wake note" in kept.read_text(), woke[:300])
finally:
    stop_at = time.monotonic()
    service.terminate()
    service.wait(timeout=10)
    stop_took = time.monotonic() - stop_at

# systemd kills the service once its stop timeout passes; the unit's must cover the service's own grace
sys.path.insert(0, str(ROOT))
from memory_layer.config import SERVICE_STOP_SECONDS  # noqa: E402
unit = (ROOT / "scripts" / "night" / "memory-service.service").read_text()
stop_sec = int(next((ln.split("=", 1)[1] for ln in unit.splitlines() if ln.startswith("TimeoutStopSec=")), "0"))
check("the unit's stop timeout covers the service's grace and a real stop",
      stop_sec >= SERVICE_STOP_SECONDS + 2 and stop_sec > stop_took + 2,
      f"TimeoutStopSec={stop_sec}, grace {SERVICE_STOP_SECONDS}s, stop took {stop_took:.1f}s")

down = hook({**msg, "session_id": "s-down"})
check("the hook with the service stopped: the same answer, done locally", "pomegranate" in down and json.loads(down)
      == json.loads(up), down[:300])
log = [json.loads(line) for line in (TEST_DATA / "system" / "pushes.jsonl").read_text().splitlines()]
check("...every push logged, the local one too", sum(1 for e in log if e.get("status") == "ok") == 4, str(len(log)))
via = {e.get("session_id"): e.get("via") for e in log if e.get("status") == "ok"}
check("...each saying which path ran it", via == {"s-test": "service", "s-up": "service", "s-plug": "service", "s-down": "fallback"},
      str(via))
broken = [e for e in log if e.get("status") == "error"]
check("...the broken body's error too", [e.get("via") for e in broken] == ["service"], str(broken))

old = plugin_hook("wake_client", {"session_id": "s-plug2", "cwd": "/home/x/garden"}, token)
old_text = json.loads(old)["hookSpecificOutput"]["additionalContext"] if old else ""
check("plugin, service stopped: the wake hook shows the kept wake, marked old",
      old_text.startswith("From memory-layer: the memory service couldn't be reached") and "Memory wake note" in old_text,
      old[:300])
check("plugin, service stopped: the push hook prints nothing", plugin_hook("push_client", {**msg, "session_id": "s-p3"},
                                                                          token) == "")
check("plugin, service stopped: the PreToolUse hook prints nothing",
      plugin_hook("tool_call_hook", {**call, "tool_use_id": "toolu_plug2"}, token) == "")
check("plugin: no data root was ever made on the plugin-only machine",
      not (PLUGIN_HOME / ".local" / "share" / "memory-layer").exists(), str(sorted(PLUGIN_HOME.rglob("*"))[:10]))

shutil.rmtree(TEST_DATA, ignore_errors=True)
shutil.rmtree(PLUGIN_HOME, ignore_errors=True)
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
