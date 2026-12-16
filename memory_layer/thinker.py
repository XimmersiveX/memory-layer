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
One kind of call gets read-only tools (`tools=Tools(...)`, the still-true pass's second look, docs/sorting.md):
  --restricted             no tool runs code or fetches unless named; file tools only in the given folders
  --tools Read,Grep,Glob,Bash, Bash only for commands that read and take no path outside the folders (_commands)
  --disallowedTools        never the data root, ~/.claude, ~/.ssh, tokens, .env or secrets (Grep, Glob and any
                           command naming them too); no git -c, --output or --exec-path
  --permission-prompts none anything else is denied, never asked
Every call is logged to system/thinker_calls.jsonl (time, backend, model, tokens, seconds).
"""

import json
import os
import subprocess
import time
from pathlib import Path
from typing import NamedTuple

from memory_layer.config import CLAUDE_EXE, CLAUDE_MODEL, LLM_MODEL, OLLAMA_URL, THINKER
from memory_layer.config import CLAUDE_TIMEOUT_S, DATA_DIR, SYSTEM_DIR

CALL_LOG = SYSTEM_DIR / "thinker_calls.jsonl"
WORKDIR = SYSTEM_DIR / "thinker"


ANSWERED_BY = "_model"  # key added to a Claude answer: the model that answered

# Commands a call with tools may run, as Claude Code permission patterns (`*` any words). A rule matches the
# command's words before the shell expands them, so none of these takes a path outside the tool folders: listing
# and reading files is the file tools' job (kept to the folders by --restricted), and git runs only as
# `git -C <a tool folder>...` for reading (_commands). _never() denies `..` and git's options that run a program
# or write a file (`-c`, `--output`, `--exec-path`), whatever a pattern lets in.
READ_ONLY_COMMANDS = ("git config --global --get *", "which *", "systemctl --user status *",
                      "systemctl --user list-timers *", "journalctl --user *")
GIT_READING = ("log", "show", "status", "config --get")


class Tools(NamedTuple):
    """Read-only tools for one call: the folders its file tools may read, and commands it may run besides
    READ_ONLY_COMMANDS (each a permission pattern like "pacman -Q *")."""
    dirs: tuple[Path, ...]
    commands: tuple[str, ...] = ()


def _commands(tools: Tools) -> tuple[str, ...]:
    """Every command pattern the call may run: READ_ONLY_COMMANDS, git reading inside each tool folder, the user's."""
    git = tuple(f"git -C {d}{sub} {verb} *" for d in tools.dirs for sub in ("", "/*") for verb in GIT_READING)
    return READ_ONLY_COMMANDS + git + tuple(tools.commands)


def _never() -> list[str]:
    """Deny rules (they win over the allowed ones): the private paths for the file tools and for any command
    naming them (as ~/x, $HOME/x or the full path), and git's program-running and file-writing options."""
    home = Path.home()
    data = str(DATA_DIR.relative_to(home)) if DATA_DIR.is_relative_to(home) else str(DATA_DIR)
    return ([f"Read({p})" for p in (f"{DATA_DIR}/**", f"{home}/.claude/**", f"{home}/.ssh/**", f"{home}/.gnupg/**",
                                    "**/.env*", "**/*.token", "**/*.key", "**/*.pem", "**/secrets/**")]
            + [f"Bash(*{p}*)" for p in (data, ".claude", ".ssh", ".gnupg", ".env", ".token", "secrets")]
            + ["Bash(*..*)", "Bash(git *-c *)", "Bash(git *--output*)", "Bash(git *--exec*)"])


class ThinkerError(RuntimeError):
    """The backend could not answer (not signed in, offline, bad output). Skip the night; retry later."""


def ask(system: str, user: str, schema: dict | None = None, *, backend: str | None = None,
        purpose: str = "", model: str | None = None, tools: Tools | None = None) -> dict:
    """model: for the Claude backend, which model answers (default CLAUDE_MODEL).
    Ingest passes the session's own model, so the model that had a conversation writes its summary.
    tools: read-only tools for this call (Claude only); its tool calls are logged with it."""
    backend = backend or THINKER
    if tools and backend != "claude":
        raise ThinkerError(f"tools need the claude backend, not {backend!r}")
    if backend == "claude":
        data = _ask_claude(system, user, schema, purpose, model or CLAUDE_MODEL, tools)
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


def _tool_flags(tools: Tools) -> list[str]:
    allowed = ["Read", "Grep", "Glob"] + [f"Bash({c})" for c in _commands(tools)]
    flags = ["--output-format", "stream-json", "--verbose", "--restricted", "--tools", "Read,Grep,Glob,Bash",
             "--allowedTools", *allowed, "--disallowedTools", *_never(),
             "--permission-prompts", "none", "--permission-mode", "default"]
    for d in tools.dirs:
        flags += ["--add-dir", str(d)]
    return flags


def _read_stream(stdout: str) -> tuple[dict | None, list[str], int]:
    """A stream-json reply: (the final result, the tool calls in short, how many were denied)."""
    final, calls, denied = None, [], 0
    for line in stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        if ev.get("type") == "result":
            final = ev
        content = (ev.get("message") or {}).get("content") if isinstance(ev.get("message"), dict) else None
        for b in content if isinstance(content, list) else []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use" and b.get("name") != "StructuredOutput":
                inp = b.get("input") or {}
                what = inp.get("command") or inp.get("file_path") or " ".join(
                    str(inp[k]) for k in ("pattern", "path") if inp.get(k))
                calls.append(f"{b.get('name')}: {str(what)[:160]}")
            elif b.get("type") == "tool_result" and b.get("is_error") and any(
                    w in json.dumps(b.get("content")) for w in ("denied", "outside")):  # a rule, or --restricted's folders
                denied += 1
    return final, calls, denied


def _ask_claude(system: str, user: str, schema: dict | None, purpose: str, model: str,
                tools: Tools | None = None) -> dict:
    if not CLAUDE_EXE:
        raise ThinkerError("claude CLI not found (set CLAUDE_EXE)")
    WORKDIR.mkdir(parents=True, exist_ok=True)
    cmd = [CLAUDE_EXE, "-p", "--model", model, *(_tool_flags(tools) if tools else ["--output-format", "json",
                                                                                    "--tools", ""]),
           "--strict-mcp-config", "--setting-sources", "", "--no-session-persistence", "--system-prompt", system]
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
    calls, denied = [], 0
    if tools:
        out, calls, denied = _read_stream(p.stdout)
    else:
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
          "cache_write_tokens": u.get("cache_creation_input_tokens"), "output_tokens": u.get("output_tokens"),
          **({"turns": out.get("num_turns"), "tool_calls": len(calls), "denied": denied, "looked": calls}
             if tools else {})})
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
