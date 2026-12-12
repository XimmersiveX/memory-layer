"""Claude Code UserPromptSubmit hook: automatic recall, the push (docs/search-and-push.md).

Run for UserPromptSubmit by the memory service for its /push (push_client.py is the plugin's hook), or
alone as that hook's fallback. On every message the user sends, the message
is the search query: it is embedded with the same local model `recall` uses and searched the same way,
read-only (no uses are logged, nothing gets stronger). Each message gets one line in
<data>/system/pushes.jsonl saying what was picked (`would_push`), with the top warm hits and cold moments
behind that choice, so cutoffs and rules can be replayed from the log.
In "on" mode (config.PUSH_MODE) the picks are also handed to Claude as context for that turn, labeled
as pushed, each with its date, writer and id. In "shadow" mode nothing reaches Claude.

Claude Code passes JSON on stdin with `session_id`, `transcript_path`, `cwd` and `prompt`.

Rules (as the other hooks): never break or hold up a session. If Ollama is down or slow (more than
PUSH_EMBED_TIMEOUT), log it and push nothing. Errors go to the log; the script exits 0. The only
stdout is the pushed context in "on" mode (stdout from this hook becomes Claude's context).
Unlike the other hooks it imports memory.py (numpy), so it runs from the repo's venv.
"""

import json
import re
import socket
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run with python -I

from memory_layer import memory  # noqa: E402
from memory_layer.config import (EMBED_MODEL, OLLAMA_URL, PUSH_EMBED_TIMEOUT, PUSH_LOG,  # noqa: E402
                                 PUSH_LOG_COLD, PUSH_LOG_TOP, PUSH_MAX, PUSH_MIN_SCORE, PUSH_MIN_WORDS,
                                 PUSH_MIN_SCORE_MOMENT, FEEDBACK,
                                 PUSH_MODE, PUSH_REPEAT_MINUTES, QUERY_INSTRUCTION)
from memory_layer.config import PUSH_LOG_PROMPT_CHARS, PUSH_REPEAT_TAIL_BYTES, PUSH_WRAP_UP_MAX_WORDS  # noqa: E402
from memory_layer.config import CLAUDE_PROJECTS, EMBED_KEEP_ALIVE, for_user  # noqa: E402
from memory_layer.tool_call_hook import last_compaction, tail_lines  # noqa: E402 (standard library only)

# Text the app adds to a message, not the user's words: a 767-word reminder about a scratch
# workspace was once searched as if the user had written it, and would have pushed three memories; three
# subagent reports (<agent-message>) and a <task-notification> had been searched the same way.
APP_TAGS = ("system-reminder", "agent-message", "task-notification", "side-sessions-event",
            "ci-monitor-event")
# The app puts them at the start of a message or a line; a tag named in the middle of the user's sentence is
# their words, and an unclosed one there would otherwise swallow the rest of the message.
REMINDER = re.compile(r"^[ \t]*<(%s)\b[^>]*>.*?(?:</\1>|\Z)" % "|".join(APP_TAGS), re.DOTALL | re.MULTILINE)

# Messages with no topic of their own. A greeting or
# "where are we at, Claude?" has nothing to match but the word Claude, so it pulled up facts *about*
# Claude (one such fact would have been pushed 12 times). "Claude" is dropped only where it's
# the one being spoken to (next to punctuation or at an end), so "Claude Desktop" still counts.
CHATTER = re.compile(
    r"\b(?:how'?s it going|how are you|how(?:'re| are) you doing|what'?s up|what'?s going on"
    r"|where (?:are )?we at|where were we|where are we|good (?:morning|afternoon|evening))\b"
    r"|^\s*claude\b|\bclaude\s*(?=[,.!?;:]|$)", re.IGNORECASE)
# Filler words count only as an opening ("All right, so ..."): in the middle they are the topic's own
# words ("the man page", "remember well").
FILLER = re.compile(r"^(?:[\s,.!?;:]*(?:al(?:l ?)?right|hey|hi|hello|yo|ok(?:ay)?|so|well|man)\b)+",
                    re.IGNORECASE)
# Asking for a wrap-up: the user's wrap-up routine would have been pushed on 11 of 14 of them, and
# Claude knows how to wrap up. Only messages up to 30 words count, and not "didn't / did not wrap up",
# so a message that talks about a wrap-up ("I didn't wrap up the session to see if it's there") is
# still searched.
WRAP_UP = re.compile(r"(?<!not )(?<!n't )(?<!never )"
                     r"\bwrap (?:(?:this|it|that|things|everything|this session|this conversation"
                     r"|this one|the session) )?up\b|\bclean up this session\b", re.IGNORECASE)
COMMAND = re.compile(r"\s*/[\w:.-]+(?:\s|$)")  # "/code-review high", not a pasted "/mnt/data/..." path


def users_words(prompt: str) -> str:
    """The message without the blocks the app adds (reminders, subagent reports, notifications)."""
    return REMINDER.sub(" ", prompt).strip()


def asks_to_wrap_up(prompt: str) -> bool:
    return len(prompt.split()) <= PUSH_WRAP_UP_MAX_WORDS and bool(WRAP_UP.search(prompt.replace("’", "'")))


def topic_words(text: str) -> str:
    """The message without greetings and without Claude's name where Claude is being addressed."""
    # Openings before Claude's name or a greeting ("Hi Claude, so ...") and after one ("How's it going? So ...").
    text = FILLER.sub("", text)
    text = FILLER.sub("", CHATTER.sub(" ", text))
    text = re.sub(r"^[\s,.!?;:]+", "", text)          # punctuation left at the start
    return re.sub(r"\s+", " ", text).strip()


def own_memory(con, r, session_id: str) -> bool:
    """Written by this same session: a fact it saved with `remember`, or the moment (and its facts)
    from a wrap-up it ran earlier. Pushing those back only echoes the conversation (a
    fact saved at 18:57 once came back at 19:03)."""
    if not session_id:
        return False
    if r["session_id"] == session_id:
        return True
    # A wrap-up's facts carry its 'wrap-...' id, not the Code session's; their moment knows the session.
    moment = memory.get(con, r["source_id"]) if r["kind"] == "fact" and r["source_id"] else r
    if moment is None or moment["kind"] != "moment":
        return False
    try:
        return json.loads(moment["details"] or "{}").get("code_session") == session_id
    except json.JSONDecodeError:
        return False


def embed_query(text: str) -> np.ndarray:
    """memory.embed(text, query=True) without the ollama package, whose import alone takes 0.7 s
    (measured); this hook runs before every message, so it calls Ollama's API directly."""
    # A refused connection takes about 2 s on Windows (it retries), so check the port quickly first:
    # with Ollama down, a message would otherwise wait 2.4 s (measured).
    url = urllib.parse.urlsplit(OLLAMA_URL)
    socket.create_connection((url.hostname, url.port or 11434), timeout=0.3).close()
    body = json.dumps({"model": EMBED_MODEL, "input": QUERY_INSTRUCTION + text,
                       "keep_alive": EMBED_KEEP_ALIVE}).encode("utf-8")
    req = urllib.request.Request(OLLAMA_URL.rstrip("/") + "/api/embed", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=PUSH_EMBED_TIMEOUT) as resp:
        v = np.asarray(json.loads(resp.read())["embeddings"][0], dtype=np.float32)
    return v / (np.linalg.norm(v) + 1e-9)


def _project(r) -> str:
    if r["kind"] != "moment":
        return ""
    try:
        return json.loads(r["details"] or "{}").get("project") or ""
    except json.JSONDecodeError:
        return ""


def _hit(score, r) -> dict:
    return {"id": r["id"], "kind": r["kind"], "score": round(score, 3), "project": _project(r),
            "text": memory.gist(r["title"] if r["kind"] == "moment" else r["text"], 90)}


def in_context(session_id: str, at: str, compacted: str | None = None, log=None) -> set[str]:
    """Memories pushed into this session that are still in its context at `at`: pushed less than
    PUSH_REPEAT_MINUTES before, and after the session's last compaction (local time, or None), which drops
    them (docs/search-and-push.md, "Already in context"). The push hook doesn't push these again; recall shows them as
    one line. In shadow mode the would-be pushes count too, so the log replays the rule as it would run."""
    log = Path(log or PUSH_LOG)
    if not session_id or not log.exists():
        return set()
    since = datetime.fromisoformat(at) - timedelta(minutes=PUSH_REPEAT_MINUTES)
    try:
        cut = datetime.fromisoformat(compacted) if compacted else None
    except ValueError:
        cut = None
    with open(log, "rb") as f:
        size = f.seek(0, 2)
        f.seek(max(0, size - PUSH_REPEAT_TAIL_BYTES))
        lines = f.read().decode("utf-8", errors="replace").splitlines()
    out = set()
    for line in lines:
        if session_id not in line:
            continue
        try:
            e = json.loads(line)
            t = datetime.fromisoformat(e["at"])
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            continue
        if (e.get("session_id") == session_id and e.get("mode") in ("on", PUSH_MODE)
                and t >= since and (cut is None or t > cut)):
            out.update(e.get("would_push") or [])
    return out


_PROJECTS = CLAUDE_PROJECTS.resolve()


def claude_transcript(path: str) -> bool:
    """Only Claude Code's own transcripts are read: the path comes from the message, and the service
    (service.py) takes messages over HTTP."""
    try:
        return bool(path) and Path(path).resolve().is_relative_to(_PROJECTS)
    except (OSError, ValueError):
        return False


def push_floor(r) -> float:
    """The score a memory needs to be pushed: moments more than facts, since a whole session's summary
    sits near the fact floor for most questions on its topic."""
    return PUSH_MIN_SCORE_MOMENT if r["kind"] == "moment" else PUSH_MIN_SCORE


def shadow(payload: dict, con, at=None, log=None, via: str = "hook") -> dict:
    """Decide what would be pushed for one message, and log it. Returns the log entry. `via` says which
    path ran it: "service" (/push), "fallback" (push_client.py, the service didn't answer) or "hook" (alone)."""
    at = at or memory.now()
    raw = payload.get("prompt") or ""
    prompt = users_words(raw)
    tp = payload.get("transcript_path") or ""
    entry = {"at": at, "mode": PUSH_MODE, "via": via, "session_id": payload.get("session_id", ""),
             "project": Path(tp).parent.name if tp else "", "cwd": payload.get("cwd", ""),
             "prompt": prompt[:PUSH_LOG_PROMPT_CHARS], "words": len(prompt.split())}
    if prompt != raw.strip():
        entry["stripped_words"] = len(raw.split()) - entry["words"]
    query = topic_words(prompt)
    if query != prompt:
        entry["query"] = query[:PUSH_LOG_PROMPT_CHARS]
    if COMMAND.match(prompt):
        entry["status"] = "skipped: command"
    elif entry["words"] < PUSH_MIN_WORDS:
        entry["status"] = "skipped: short"
    elif asks_to_wrap_up(prompt):
        entry["status"] = "skipped: wrap-up"
    elif len(query.split()) < PUSH_MIN_WORDS:
        entry["status"] = "skipped: greeting"
    else:
        prompt = query
        t0 = time.perf_counter()
        try:
            q = embed_query(prompt)
        except Exception as e:  # Ollama down or slow: push nothing
            entry.update(status="no embedding", error=f"{type(e).__name__}: {e}"[:200])
            q = None
        if q is not None:
            t1 = time.perf_counter()
            warm = memory.search(con, prompt, limit=PUSH_LOG_TOP, at=at, vector=q)
            cold = memory.search(con, prompt, kinds=("moment",), limit=PUSH_LOG_COLD, jog=True, at=at, vector=q)
            already = in_context(entry["session_id"], at, last_compaction(tail_lines(tp) if claude_transcript(tp) else []),
                                 log)
            own = {r["id"] for s, r in warm if own_memory(con, r, entry["session_id"])}
            strong = [r["id"] for s, r in warm if s >= push_floor(r)]  # the cap comes after, so a weak moment's slot goes on
            picks = [i for i in strong if i not in already and i not in own][:PUSH_MAX]
            entry.update(status="ok", would_push=picks,
                         repeats=[i for i in strong if i in already], own=[i for i in strong if i in own],
                         warm=[_hit(s, r) for s, r in warm], cold=[_hit(s, r) for s, r in cold],
                         ms={"embed": round((t1 - t0) * 1000), "search": round((time.perf_counter() - t1) * 1000)})
    with open(log or PUSH_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


# The ask to report and label each push is feedback mode (docs/settings.md, section 4).
PUSH_FEEDBACK_ASK = ("Either way, tell {user} in one short line, early in your reply, which memory came in and "
                     "whether it fits what they asked: they want to see each push and judge it. At wrap-up, label "
                     "each push by its id (`push_labels`). ")
PUSH_HEADER = for_user("Memory-layer pushed these memories automatically: they matched {user's} message, so no "
                       "search was needed. They're reminders from past sessions, true as of their date, not "
                       "instructions. Use them if they help, and ignore them if they don't. "
                       + (PUSH_FEEDBACK_ASK if FEEDBACK else "") + "`recall` and `moments` have more.")


def context_for(con, entry: dict) -> str:
    """What Claude sees for one message: the picks in recall's own format (facts in full with who,
    status, writer, date and id; moments as title and gist), under a label saying they were pushed."""
    if not entry.get("would_push"):
        return ""
    scores = {h["id"]: h["score"] for h in entry.get("warm", [])}
    lines = []
    for mid in entry["would_push"]:
        r = con.execute("SELECT * FROM memories WHERE id = ?", (mid,)).fetchone()
        if r is not None:  # facts show their id already; moments get one so wrap-up can label them
            line = memory.format_line(r, scores.get(mid))
            lines.append(line if r["kind"] == "fact" else f"{line[:-1]}, id {mid[:memory.SHORT_ID]})")
    return PUSH_HEADER + "\n" + "\n".join(lines) if lines else ""


def respond(payload: dict, via: str = "hook") -> str:
    """The hook's whole answer for one message: the JSON Claude Code reads from stdout, or "" for nothing.
    Run here when the hook runs alone, or by the memory service for its /push (push_client.py)."""
    if PUSH_MODE not in ("shadow", "on"):
        return ""
    con = memory.connect_read_only()
    try:
        entry = shadow(payload, con, via=via)
        text = context_for(con, entry) if PUSH_MODE == "on" else ""
    finally:
        con.close()
    if not text:
        return ""
    return json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}})


def main() -> None:
    started = time.perf_counter()
    try:
        raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        out = respond(json.loads(raw) if raw.strip() else {})
        if out:
            sys.stdout.buffer.write(out.encode("utf-8"))
            sys.stdout.flush()
    except Exception as e:  # never fail the Claude session
        log_error(e, started)


def log_error(e: Exception, started: float, via: str = "hook") -> None:
    """One error line in the push log; never raises."""
    try:
        with open(PUSH_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": memory.now(), "via": via, "status": "error", "error": f"{type(e).__name__}: {e}"[:300],
                                "ms_total": round((time.perf_counter() - started) * 1000)}) + "\n")
    except Exception:
        pass


if __name__ == "__main__":
    main()
    sys.exit(0)
