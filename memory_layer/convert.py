"""Claude Code's transcript lines -> the service's own session format (docs/service.md, "Transcripts").

Used by the client (the Stop/SessionEnd hook, archive_transcript.py) before anything is sent, and by
transcript.py for a raw .jsonl. Standard library only: it runs in every hook.

A `Converter` is fed the raw .jsonl lines of one session in order and returns 0 to 2 records per line.
What it keeps (measured on 20 sessions: about a tenth of the raw file):
- `user` {n, uuid, time, text, results}: the typed text with harness blocks already dropped (the same
  rule transcript.load used), a queued prompt typed mid-task (`queued`), tool results whole up to
  TURNS_RESULT_CAP bytes, cut past that with the original `len`;
- `assistant` {n, uuid, time, model, text, thinking, calls}: every non-side-chain reply record (empty ones
  too: their time counts as the session's), tool calls with name and input;
- `title` {n, title} and `cwd` {n, cwd} (the first one seen).
memory-layer's own tool results (recall, moments, notes_read...) are a one-line marker with the ids they
named, never their text, so memory isn't fed back into memory; a wrap_up's marker keeps `ok`, which
transcript.load needs to tell a wrap-up that saved its moment. Dropped, as transcript.load always did:
side-chains, meta and compaction recaps, attachments (the wake note and pushes are attachments),
bookkeeping records, and the `toolUseResult` field (a second copy of the tool output).

`n` is the raw line number from 0. Secrets in known formats are replaced by `[redacted: <kind>]` in every
text the record carries (redact()); the client's own file keeps the original.
"""

import hashlib
import json
import re
from pathlib import Path

from memory_layer.config import TURNS_RESULT_CAP, WRAP_UP_REPLIES

# Known formats only, no guessing from randomness (commit hashes and ids look random). Measured on a
# transcript archive: 2 live tokens and 9 dev database
# passwords in 1.5 GB; the word boundary on `sk-`, the ALL_CAPS rule on Bearer and the presigned-URL rule
# on AWS ids are the three false hits that scan found. Order matters: the Anthropic key before `sk-`.
SECRETS = [
    ("anthropic key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("openai key", re.compile(r"(?<![A-Za-z0-9_-])sk-(?:proj-)?[A-Za-z0-9]{20,}")),
    ("github token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})")),
    ("aws access key", re.compile(r"(?<!Credential=)\bAKIA[0-9A-Z]{16}\b")),
    ("google api key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("stripe key", re.compile(r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}")),
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S)),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
]
# Only the secret part of these is replaced, so the text still reads (`postgres://app:[redacted...]@db`).
URL_PASSWORD = re.compile(r"([a-z][a-z0-9+.-]*://[^\s/:@'\"]+:)([^\s/@'\"]{4,})(@)")
BEARER = re.compile(r"(Bearer )(?![A-Z0-9_]+\b)([A-Za-z0-9._~+/-]{24,})")
# Examples and placeholders in docs and code are left alone (the scan's rule).
PLACEHOLDER = re.compile(r"x{4,}|\.\.\.|<|EXAMPLE|example|your|YOUR|REDACTED|1234", re.I)


def redact(text: str) -> str:
    if not text or not isinstance(text, str):
        return text
    for kind, rx in SECRETS:
        text = rx.sub(lambda m, k=kind: m.group(0) if PLACEHOLDER.search(m.group(0)) else f"[redacted: {k}]", text)
    text = URL_PASSWORD.sub(lambda m: m.group(0) if PLACEHOLDER.search(m.group(2))
                            else f"{m.group(1)}[redacted: password]{m.group(3)}", text)
    return BEARER.sub(lambda m: m.group(0) if PLACEHOLDER.search(m.group(2))
                      else f"{m.group(1)}[redacted: bearer token]", text)


def redact_all(value):
    """redact() on every string inside a tool call's input (dicts, lists), keys left as they are."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [redact_all(v) for v in value]
    if isinstance(value, dict):
        return {k: redact_all(v) for k, v in value.items()}
    return value


def line_hash(line: bytes) -> str:
    """A raw line's short hash (without its newline): how a send proves it continues the copy's last line."""
    return hashlib.sha256(line.rstrip(b"\r\n")).hexdigest()[:16]


def typed(text: str) -> bool:
    """True for text the user typed or pasted; False for harness blocks, which start with a tag
    (<system-reminder>, <command-name>, <task-notification>, ...). A paste (<pasted_content>) is kept."""
    t = text.strip()
    return bool(t) and (not t.startswith("<") or t.startswith("<pasted_content"))


def user_text(content) -> str:
    """What the user typed. Harness blocks are dropped one block at a time: a <system-reminder> block
    often sits in front of the typed text in the same record."""
    if isinstance(content, str):
        return content.strip() if typed(content) else ""
    if isinstance(content, list):  # tool results come back as user records; they have no text blocks
        parts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
        return "\n".join(p.strip() for p in parts if typed(p)).strip()
    return ""


def model_of(d: dict) -> str | None:
    """The model that wrote an assistant record. Claude Code writes '<synthetic>' for its own notices."""
    m = (d.get("message") or {}).get("model")
    return m if m and not m.startswith("<") else None


def result_text(content) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for x in content or []:
        if isinstance(x, dict):
            parts.append(x.get("text", "") if x.get("type") == "text" else f"[{x.get('type', '?')}]")
    return "\n".join(parts)


MEMORY_IDS = re.compile(r"\bid[: ]+([0-9a-f]{8})\b")


def memory_tool(name: str) -> str | None:
    """'recall' for mcp__memory-layer__recall (or a plugin's mcp__plugin_..._memory-layer__recall)."""
    return name.rsplit("__", 1)[-1] if "memory-layer" in name and "__" in name else None


def is_wrap_up(name: str) -> bool:
    return memory_tool(name) == "wrap_up"


# A session id the client may name: also keeps an id from naming another path (the hook's cursor, the copy).
SESSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{7,127}$")


def newest(paths) -> dict[str, Path]:
    """Session id -> its newest file: a session that moved project folders has a file under each."""
    out: dict[str, tuple[float, Path]] = {}
    for p in paths:
        m = p.stat().st_mtime
        if p.stem not in out or m > out[p.stem][0]:
            out[p.stem] = (m, p)
    return {sid: p for sid, (_, p) in out.items()}


# ---- the copy's format: what turns.py appends ----

def header(sid: str, client: str, project: str) -> dict:
    return {"type": "session", "id": sid, "client": client, "project": project}


def at_mark(lines: int, last: str) -> dict:
    """What closes a send: how many raw lines the copy holds and the last one's hash."""
    return {"type": "at", "lines": lines, "hash": last}


def ended_record(reason: str) -> dict:
    """A SessionEnd. A session resumed later just goes on after it."""
    return {"type": "ended", "reason": reason}


def encode(recs) -> bytes:
    """Records as the copy's lines. ASCII only: a raw U+2028 would split a line for splitlines()."""
    return "".join(json.dumps(r) + "\n" for r in recs).encode("ascii")


def convert_file(path, *, client: str = "claude-code") -> tuple[dict, list[dict], int, str]:
    """(header, records, complete lines, hash of the last one) for a whole raw file, split on newlines as
    the hook splits them (a last line without its newline isn't complete yet). For readers of a raw file
    (transcript.records), the archive's one-time conversion and tests; the hook converts only what's new."""
    path = Path(path)
    lines = path.read_bytes().split(b"\n")[:-1]
    conv = Converter()
    recs = [r for n, line in enumerate(lines) for r in conv.feed(n, line.decode("utf-8", errors="replace"))]
    return header(path.stem, client, path.parent.name), recs, len(lines), line_hash(lines[-1]) if lines else ""


def copy_text(head: dict, recs: list[dict], lines: int, last: str, ended: str | None = None) -> str:
    """A whole copy in the service's format, as turns.py would have written it: header, records, mark."""
    return encode([head, *recs, at_mark(lines, last), *([ended_record(ended)] if ended is not None else [])]).decode("ascii")


class Converter:
    """Feed one session's raw lines in order; `state` survives between sends (the hook's cursor keeps it)."""

    def __init__(self, state: dict | None = None):
        state = state or {}
        self.pending: dict[str, str] = dict(state.get("pending") or {})  # memory-layer call id -> tool
        self.cwd_seen: bool = bool(state.get("cwd_seen"))

    @property
    def state(self) -> dict:
        return {"pending": self.pending, "cwd_seen": self.cwd_seen}

    def feed(self, n: int, line) -> list[dict]:
        try:
            d = json.loads(line)
        except ValueError:
            return []
        if not isinstance(d, dict):
            return []
        out = []
        kind = d.get("type")
        if d.get("cwd") and not self.cwd_seen:
            self.cwd_seen = True
            out.append({"type": "cwd", "n": n, "cwd": d["cwd"]})
        if kind == "custom-title" and d.get("customTitle"):
            out.append({"type": "title", "n": n, "title": d["customTitle"]})
            return out
        att = d.get("attachment") if kind == "attachment" else None
        if (isinstance(att, dict) and att.get("type") == "queued_command"
                and (att.get("origin") or {}).get("kind") == "human" and not d.get("isSidechain")
                and str(att.get("prompt", "")).strip()):
            out.append({"type": "user", "n": n, "uuid": d.get("uuid"), "time": d.get("timestamp", ""),
                        "text": redact(str(att["prompt"]).strip()), "queued": True})
            return out
        if kind not in ("user", "assistant") or d.get("isSidechain") or d.get("isMeta") or d.get("isCompactSummary"):
            return out
        content = (d.get("message") or {}).get("content")
        blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
        rec = {"type": kind, "n": n, "uuid": d.get("uuid"), "time": d.get("timestamp", "")}
        if kind == "user":
            rec["text"] = redact(user_text(content))
            results = [self._result(b) for b in blocks if b.get("type") == "tool_result"]
            if results:
                rec["results"] = results
            if not rec["text"] and not results:
                return out
        else:
            if m := model_of(d):
                rec["model"] = m
            texts = [redact(b["text"]) for b in blocks if b.get("type") == "text" and str(b.get("text", "")).strip()]
            thinking = [redact(b["thinking"]) for b in blocks
                        if b.get("type") == "thinking" and str(b.get("thinking", "")).strip()]
            calls = []
            for b in blocks:
                if b.get("type") == "tool_use":
                    name = b.get("name", "?")
                    calls.append({"id": b.get("id"), "name": name, "input": redact_all(b.get("input"))})
                    if (tool := memory_tool(name)) and b.get("id"):
                        self.pending[b["id"]] = tool
            rec.update({k: v for k, v in (("text", texts), ("thinking", thinking), ("calls", calls)) if v})
        out.append(rec)
        return out

    def _result(self, b: dict) -> dict:
        tid = b.get("tool_use_id")
        text = result_text(b.get("content"))
        r = {"id": tid}
        if b.get("is_error"):
            r["error"] = True
        if tid in self.pending:
            tool = self.pending.pop(tid)
            ids = list(dict.fromkeys(MEMORY_IDS.findall(text)))
            r["memory"] = tool
            r["text"] = f"[memory-layer {tool}" + (f": ids {', '.join(ids)}]" if ids else "]")
            if tool == "wrap_up":
                r["ok"] = not b.get("is_error") and any(w in text for w in WRAP_UP_REPLIES)
            return r
        raw = redact(text).encode("utf-8")  # before the cut, so a secret across it can't half survive
        if len(raw) > TURNS_RESULT_CAP:
            r["len"] = len(raw)
            raw = raw[:TURNS_RESULT_CAP]
        r["text"] = raw.decode("utf-8", errors="ignore")
        return r
