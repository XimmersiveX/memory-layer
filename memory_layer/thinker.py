"""Who does the night thinking: Claude (via `claude -p`) or the local model (via Ollama).

One function, `ask(system, user, schema)`, returns the answer as a dict. The setting
THINKER in config.py (or the MEMORY_LAYER_THINKER environment variable) picks the backend.
Claude does the thinking; the local model stays as a switch (docs/design.md, "Design rules").

How the Claude call is isolated (so a night run doesn't feed back into memory):
  --tools ""               no tools; it only reads the prompt and answers
  --strict-mcp-config      no MCP servers (the memory server isn't started)
  --setting-sources ""     no user/project settings, so the archive hook doesn't fire
  --no-session-persistence no transcript written, so ingest never sees its own calls
  --system-prompt          replaces Claude Code's default system prompt
  cwd = system/thinker      an empty folder, so no CLAUDE.md is read
Every call is logged to system/thinker_calls.jsonl (time, backend, model, tokens, seconds).
"""

import json
import os
import subprocess
import time

from memory_layer.config import CLAUDE_EXE, CLAUDE_MODEL, LLM_MODEL, OLLAMA_URL, THINKER
from memory_layer.config import CLAUDE_TIMEOUT_S, SYSTEM_DIR

CALL_LOG = SYSTEM_DIR / "thinker_calls.jsonl"
WORKDIR = SYSTEM_DIR / "thinker"


ANSWERED_BY = "_model"  # key added to a Claude answer: the model that answered


class ThinkerError(RuntimeError):
    """The backend could not answer (not signed in, offline, bad output). Skip the night; retry later."""


def ask(system: str, user: str, schema: dict | None = None, *, backend: str | None = None,
        purpose: str = "", model: str | None = None) -> dict:
    """model: for the Claude backend, which model answers (default CLAUDE_MODEL).
    Ingest passes the session's own model, so the model that had a conversation writes its summary."""
    backend = backend or THINKER
    if backend == "claude":
        data = _ask_claude(system, user, schema, purpose, model or CLAUDE_MODEL)
    elif backend == "local":
        data = _ask_local(system, user, purpose)
    else:
        raise ValueError(f"unknown thinker backend {backend!r} (use 'claude' or 'local')")
    if not isinstance(data, dict):  # e.g. the local model answering with a JSON list
        raise ThinkerError(f"{backend} answer was JSON but not an object: {str(data)[:200]}")
    return data


def _log(entry: dict) -> None:
    entry = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), **entry}
    with CALL_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def usage(since: str, until: str) -> dict:
    """Claude calls logged between two times (memory.now() or the log's own form): {'calls', 'read', 'written'}
    in tokens, read counting cache reads and writes (docs/settings.md, "3. The `settings` tool and the cost line"). The local model is free."""
    since, until = since.replace("T", " "), until.replace("T", " ")
    out = {"calls": 0, "read": 0, "written": 0}
    try:
        with CALL_LOG.open(encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(r, dict) or r.get("backend") != "claude" or not since < r.get("at", "") <= until:
                    continue
                out["calls"] += 1
                out["read"] += sum(r.get(k) or 0 for k in ("input_tokens", "cache_read_tokens", "cache_write_tokens"))
                out["written"] += r.get("output_tokens") or 0
    except OSError:
        pass
    return out


def _parse_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):  # tolerate a fenced answer
        text = text.strip("`").removeprefix("json").strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start:end + 1])
        raise


def _clean_env() -> dict:
    """The environment without the variables a Claude Desktop / Code session sets for its own children
    (its proxy ANTHROPIC_BASE_URL, host-auth flags, CLAUDECODE). Run from inside a Code session (e.g.
    "run ingest"), the CLI would otherwise go through the desktop app instead of its own sign-in,
    unlike the night job. A long-lived CLAUDE_CODE_OAUTH_TOKEN (claude setup-token) is kept."""
    keep = {"CLAUDE_CODE_OAUTH_TOKEN"}
    return {k: v for k, v in os.environ.items()
            if k in keep or not (k == "CLAUDECODE" or k == "ANTHROPIC_BASE_URL"
                                 or k.startswith(("CLAUDE_CODE_", "CLAUDE_AGENT_SDK_")))}


def _ask_claude(system: str, user: str, schema: dict | None, purpose: str, model: str) -> dict:
    if not CLAUDE_EXE:
        raise ThinkerError("claude CLI not found (set CLAUDE_EXE)")
    WORKDIR.mkdir(parents=True, exist_ok=True)
    cmd = [CLAUDE_EXE, "-p", "--output-format", "json", "--model", model,
           "--tools", "", "--strict-mcp-config", "--setting-sources", "",
           "--no-session-persistence", "--system-prompt", system]
    if schema:
        cmd += ["--json-schema", json.dumps(schema)]
    env = _clean_env()
    t = time.perf_counter()
    try:
        p = subprocess.run(cmd, input=user, capture_output=True, text=True, encoding="utf-8",
                           cwd=WORKDIR, env=env, timeout=CLAUDE_TIMEOUT_S)
    except subprocess.TimeoutExpired as e:
        _log({"backend": "claude", "model": model, "purpose": purpose, "chars_in": len(user),
              "error": "timeout"})
        raise ThinkerError(f"claude -p timed out after {CLAUDE_TIMEOUT_S}s") from e
    wall = round(time.perf_counter() - t, 1)
    try:
        out = json.loads(p.stdout)
    except json.JSONDecodeError:
        out = None
    if not out or out.get("is_error"):
        msg = (out or {}).get("result") or p.stderr.strip() or p.stdout.strip()[:300] or f"exit {p.returncode}"
        _log({"backend": "claude", "model": model, "purpose": purpose, "chars_in": len(user),
              "wall_s": wall, "error": msg})
        raise ThinkerError(f"claude -p failed: {msg}")
    u = out.get("usage") or {}
    _log({"backend": "claude", "model": model, "models_used": list((out.get("modelUsage") or {}).keys()),
          "purpose": purpose, "chars_in": len(user), "wall_s": wall,
          "input_tokens": u.get("input_tokens"), "cache_read_tokens": u.get("cache_read_input_tokens"),
          "cache_write_tokens": u.get("cache_creation_input_tokens"), "output_tokens": u.get("output_tokens")})
    data = out.get("structured_output")
    if not isinstance(data, dict):
        try:
            data = _parse_json(out.get("result") or "")
        except (json.JSONDecodeError, ValueError) as e:
            raise ThinkerError(f"claude -p answer was not JSON: {(out.get('result') or '')[:200]}") from e
    if isinstance(data, dict):  # the model that did the work, an alias like "opus" resolved (callers may record it)
        usage = out.get("modelUsage") or {}
        data[ANSWERED_BY] = max(usage, key=lambda m: (usage[m] or {}).get("outputTokens") or 0) if usage else model
    return data


def _ask_local(system: str, user: str, purpose: str) -> dict:
    from ollama import Client  # only needed when the local model is switched on

    t = time.perf_counter()
    try:
        r = Client(host=OLLAMA_URL).chat(
            model=LLM_MODEL,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            format="json",
            options={"temperature": 0.2, "num_predict": 1200},
        )
    except Exception as e:  # Ollama not running, model missing, ...
        _log({"backend": "local", "model": LLM_MODEL, "purpose": purpose, "chars_in": len(user), "error": str(e)})
        raise ThinkerError(f"local model failed: {e}") from e
    _log({"backend": "local", "model": LLM_MODEL, "purpose": purpose, "chars_in": len(user),
          "wall_s": round(time.perf_counter() - t, 1),
          "input_tokens": r.get("prompt_eval_count"), "output_tokens": r.get("eval_count")})
    try:
        return json.loads(r["message"]["content"])
    except json.JSONDecodeError as e:
        raise ThinkerError("local model answer was not JSON") from e
