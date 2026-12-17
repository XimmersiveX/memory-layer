"""Transcript parser and ingest's wrap-up check, on small made-up transcripts. No Ollama needed.

Covers two bugs found in a review:
  - a <system-reminder> block in front of typed text made the parser drop the whole user message
  - a wrap_up call that failed (Ollama down, an error) still made ingest skip the session
plus what the parser already dropped on purpose (harness records, compaction recaps).

Uses a throwaway data folder (data/transcript-test), so real memory is untouched.
Run: ~/.local/share/memory-layer/venv/bin/python scripts/transcript_test.py
"""

import json
from datetime import datetime
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "transcript-test"
shutil.rmtree(TEST_DATA, ignore_errors=True)
os.environ["MEMORY_LAYER_DATA"] = str(TEST_DATA)  # before importing memory_layer
os.environ["XDG_STATE_HOME"] = str(TEST_DATA / "state")  # the /turns hook's cursors
sys.path.insert(0, str(ROOT))

import subprocess  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402

from memory_layer import data_root  # noqa: E402
from memory_layer.config import INGEST_TIER, SHORT_SESSION_TIER  # noqa: E402
from memory_layer.convert import convert_file, copy_text  # noqa: E402
from memory_layer.ingest import archived_sessions, last_wrap_up_turn, starting_tier, still_open  # noqa: E402

from memory_layer.server import OLLAMA_DOWN  # noqa: E402
from memory_layer.transcript import find_tool_call, find_wrap_up_call, load, take_hook_note, to_text, wait_for_wrap_up_call  # noqa: E402

WRAP = "mcp__memory-layer__wrap_up"
OK_RESULT = json.dumps({"result": "Wrapped up as moment 'Garden plans'.\nNo facts saved."})


def check(name: str, ok: bool, detail: str = "") -> bool:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))
    return ok


def user(content, **extra) -> dict:
    return {"type": "user", "timestamp": "2026-11-09T18:00:00Z", "message": {"content": content}, **extra}


def text(t: str) -> dict:
    return {"type": "text", "text": t}


def says(t: str) -> dict:
    return {"type": "assistant", "timestamp": "2026-11-09T18:00:05Z", "message": {"content": [text(t)]}}


def calls(tool: str, call_id: str) -> dict:
    return {"type": "assistant", "timestamp": "2026-11-09T18:00:06Z",
            "message": {"content": [{"type": "tool_use", "name": tool, "id": call_id}]}}


def result(call_id: str, content, is_error: bool = False) -> dict:
    return user([{"type": "tool_result", "tool_use_id": call_id, "content": content, "is_error": is_error}])


MISMATCHES = []  # sessions whose service copy reads differently from the raw file


def session(name: str, records: list[dict]):
    """The raw file, as Claude Code writes it, and the service's copy of it (convert.py), which ingest reads.
    Both must load into the same dialogue."""
    raw = TEST_DATA / "raw" / "C--test" / f"{name}.jsonl"
    raw.parent.mkdir(parents=True, exist_ok=True)
    raw.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    path = data_root.transcripts(TEST_DATA) / f"{name}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(copy_text(*convert_file(raw)), encoding="utf-8")
    s, r = load(path), load(raw)
    if (s.turns, s.title, s.cwd, s.started, s.ended, s.models, s.project) != (
            r.turns, r.title, r.cwd, r.started, r.ended, r.models, r.project):
        MISMATCHES.append(name)
    return s


def main() -> int:
    r = []

    s = session("typed", [
        user([text("<system-reminder>\nToday's date is 2026-11-09.\n</system-reminder>"), text("whats going on with the shed?")]),
        says("The shed is painted."),
        user("<command-name>/model</command-name>"),
        user([text("<system-reminder>only a reminder</system-reminder>")]),
        user("<pasted_content id=\"1a\">a pasted log line</pasted_content>"),
        user("Claude's own recap of the session so far.", isCompactSummary=True),
        user("thanks"),
    ])
    users = [t.text for t in s.turns if t.role == "user"]
    r.append(check("typed text after a reminder block is kept", "whats going on with the shed?" in users, str(users)))
    r.append(check("the reminder itself is dropped", "system-reminder" not in to_text(s)))
    r.append(check("harness-only records are dropped", not any("command-name" in u or "only a reminder" in u for u in users)))
    r.append(check("a paste is kept", any("a pasted log line" in u for u in users)))
    r.append(check("compaction recap is dropped", "own recap" not in to_text(s)))
    r.append(check("user turns in order", len(users) == 3 and users[-1] == "thanks", f"{len(users)} user turns"))

    start = [user("plan the garden"), says("Here is a plan.")]
    s = session("wrap-ok", start + [user("wrap up"), calls(WRAP, "t1"), result("t1", OK_RESULT), says("Saved.")])
    r.append(check("successful wrap_up: session counts as wrapped up", last_wrap_up_turn(s) is not None))

    s = session("wrap-ok-list", start + [user("wrap up"), calls(WRAP, "t1"), result("t1", [text(OK_RESULT)])])
    r.append(check("successful wrap_up (result as text blocks)", last_wrap_up_turn(s) is not None))

    s = session("wrap-old", start + [user("wrap up"), calls(WRAP, "t1"), result("t1", "Wrapped up as episode 'Garden'.")])
    r.append(check("successful wrap_up in the old (Mem0-era) wording", last_wrap_up_turn(s) is not None))

    s = session("wrap-down", start + [user("wrap up"), calls(WRAP, "t1"), result("t1", OLLAMA_DOWN), says("Ollama is off.")])
    r.append(check("wrap_up with Ollama down: not wrapped up", last_wrap_up_turn(s) is None))

    s = session("wrap-error", start + [user("wrap up"), calls(WRAP, "t1"), result("t1", "Error: database is locked", True)])
    r.append(check("wrap_up that errored: not wrapped up", last_wrap_up_turn(s) is None))

    s = session("wrap-no-result", start + [user("wrap up"), calls(WRAP, "t1")])
    r.append(check("wrap_up with no result yet: not wrapped up", last_wrap_up_turn(s) is None))

    s = session("wrap-retry", start + [user("wrap up"), calls(WRAP, "t1"), result("t1", OLLAMA_DOWN),
                                       user("started it, try again"), calls(WRAP, "t2"), result("t2", OK_RESULT),
                                       user("one more thing about the garden"), says("Noted.")])
    w = last_wrap_up_turn(s)
    after = to_text(type(s)(s.session_id, s.project, turns=s.turns[w + 1:])) if w is not None else ""
    r.append(check("failed then successful wrap_up: counts from the one that worked",
                   "one more thing" in after and "try again" not in after, after))

    s = session("other-tool", start + [calls("mcp__memory-layer__recall", "t1"), result("t1", OK_RESULT)])
    r.append(check("another tool's result never counts as a wrap-up", last_wrap_up_turn(s) is None))

    # Ingest: starting tier, open sessions, one copy per moved session.
    short = session("short", start)
    long = session("long", start * 3)
    r.append(check("one- or two-turn session starts at the short tier", starting_tier(short) == SHORT_SESSION_TIER,
                   f"{len(short.turns)} turns -> {starting_tier(short)}"))
    r.append(check("longer session starts at the ingest tier", starting_tier(long) == INGEST_TIER,
                   f"{len(long.turns)} turns -> {starting_tier(long)}"))

    path = data_root.transcripts(TEST_DATA) / "long.jsonl"
    now = time.time()
    os.utime(path, (now, now))
    r.append(check("a transcript changed just now is still open", still_open(path, at=now + 60)))
    r.append(check("one untouched for an hour is not", not still_open(path, at=now + 3600)))
    copies = [p for p in archived_sessions() if p.stem == "long"]
    r.append(check("one copy per session id, the service's", copies == [path], str(copies)))
    r.append(check("the service's copy loads into the same dialogue as the raw file", not MISMATCHES, str(MISMATCHES)))

    # wrap_up finds the Code session calling it.
    live = TEST_DATA / "claude-projects"
    def live_session(folder: str, name: str, records: list[dict], age_s: float = 0):
        p = live / folder / f"{name}.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("\n".join(json.dumps(x) for x in records) + "\n", encoding="utf-8")
        os.utime(p, (now - age_s, now - age_s))
    def wrap_call(title: str, sid: str, cwd: str, ts: str = "2026-11-21T17:00:00Z") -> dict:
        return {"type": "assistant", "sessionId": sid, "cwd": cwd, "timestamp": ts,
                "message": {"content": [{"type": "tool_use", "name": WRAP, "id": "w1", "input": {"title": title}}]}}
    live_session("C--dev-porch", "s-porch", [user("ship it"), wrap_call("Porch map  fixes", "s-porch", r"C:\dev\porch")])
    live_session("C--dev-other", "s-other", [wrap_call("Something else", "s-other", r"C:\dev\other")])
    live_session("C--dev-old", "s-old", [wrap_call("Old title", "s-old", r"C:\dev\old")], age_s=3600)
    hit = find_wrap_up_call("Porch map fixes", live, at=now)
    r.append(check("finds the Code session calling wrap_up (title spacing ignored)",
                   hit is not None and hit["session_id"] == "s-porch" and hit["project"] == "C--dev-porch"
                   and hit["cwd"] == r"C:\dev\porch", str(hit)))
    r.append(check("no transcript with that title: None (a chat)", find_wrap_up_call("Garden chat", live, at=now) is None))
    r.append(check("a transcript untouched for an hour is not read", find_wrap_up_call("Old title", live, at=now) is None))
    r.append(check("a missing projects folder: None", find_wrap_up_call("Porch map fixes", live / "nope", at=now) is None))
    live_session("C--dev-recall", "s-recall", [calls("mcp__memory-layer__recall", "r1")])
    r.append(check("another tool's call never matches", find_wrap_up_call("", live, at=now) is None))

    # Which model wrote it.
    def by(model: str, rec: dict) -> dict:
        rec["message"]["model"] = model
        return rec
    s = session("models", [user("hi"), by("claude-opus-5-5", says("one")), user("go on"),
                           by("claude-opus-5-5", says("two")), by("<synthetic>", says("notice")),
                           user("switching"), by("claude-fable-5-2", says("three"))])
    r.append(check("the session's model is the one that wrote the most replies",
                   s.main_model() == "claude-opus-5-5", str(s.models)))
    r.append(check("Claude Code's <synthetic> notices are not a model", "<synthetic>" not in s.models))
    tie = session("tie", [user("a"), by("claude-opus-5-5", says("x")), user("b"), by("claude-fable-5-2", says("y"))])
    r.append(check("a tie goes to the later model", tie.main_model() == "claude-fable-5-2", str(tie.models)))
    r.append(check("no model recorded: None", session("nomodel", start).main_model() is None))
    live_session("C--dev-fable", "s-fable", [by("claude-fable-5-2", wrap_call("Fable wraps", "s-fable", r"C:\dev\f"))])
    hit = find_wrap_up_call("Fable wraps", live, at=now)
    r.append(check("wrap_up lookup returns the model that made the call",
                   hit is not None and hit["model"] == "claude-fable-5-2", str(hit)))
    rem = {"type": "assistant", "sessionId": "s-rem", "cwd": r"C:\dev\r", "timestamp": "2026-11-21T17:01:00Z",
           "message": {"model": "claude-opus-5-5", "content": [{"type": "tool_use", "name": "mcp__memory-layer__remember",
                                                                "id": "m1", "input": {"text": "Jack likes  otters."}}]}}
    live_session("C--dev-rem", "s-rem", [rem])
    hit = find_tool_call("__remember", "text", "Jack likes otters.", live, at=now)
    r.append(check("remember lookup finds its call and model",
                   hit is not None and hit["model"] == "claude-opus-5-5" and hit["session_id"] == "s-rem", str(hit)))
    r.append(check("a wrap_up lookup never matches a remember call",
                   find_wrap_up_call("Jack likes otters.", live, at=now) is None))

    # The lookup race: the call lands on disk a moment after wrap_up looks.
    later = threading.Timer(0.8, live_session, ("C--dev-race", "s-race", [wrap_call("Raced", "s-race", "C:/dev/race")]))
    later.start()
    t0 = time.monotonic()
    hit, tries = wait_for_wrap_up_call("Raced", live, seconds=3, interval=0.25)
    later.join()
    r.append(check("the retry finds a call written after the first look",
                   hit is not None and hit["session_id"] == "s-race" and tries > 1, f"{hit} tries={tries}"))
    t0 = time.monotonic()
    hit, tries = wait_for_wrap_up_call("Never written", live, seconds=0.6, interval=0.25)
    took = time.monotonic() - t0
    r.append(check("a call that never comes: None after about the given time",
                   hit is None and 0.5 <= took < 1.5 and tries >= 2, f"took={took:.2f} tries={tries}"))

    # The PreToolUse hook leaves a note before the call reaches the server.
    hook_t = live / "C--dev-hooked" / "s-hook.jsonl"
    live_session("C--dev-hooked", "s-hook", [user("wrap up"), by("claude-opus-5-5", says("ok")), by("<synthetic>", says("note"))])
    def run_hook(payload: dict):
        return subprocess.run([sys.executable, "-I", str(ROOT / "memory_layer" / "tool_call_hook.py")],
                              input=json.dumps(payload), capture_output=True, text=True,
                              env={**os.environ, "MEMORY_LAYER_DATA": str(TEST_DATA)})
    hooked = run_hook({"session_id": "s-hook", "transcript_path": str(hook_t), "cwd": r"C:\dev\hooked\sub",
                       "tool_name": WRAP, "tool_input": {"title": "Hooked  wrap"}, "tool_use_id": "toolu_1"})
    handoff = TEST_DATA / "system" / "handoff"
    r.append(check("the hook exits 0, prints nothing, and leaves one note",
                   hooked.returncode == 0 and hooked.stdout == "" and [p.name for p in handoff.glob("*.json")]
                   == ["wrap_up-toolu_1.json"], f"{hooked.returncode} {hooked.stdout!r} {list(handoff.glob('*'))}"))
    run_hook({"session_id": "s-hook", "transcript_path": str(hook_t), "tool_name": "mcp__memory-layer__threads",
              "tool_input": {"query": "x"}, "tool_use_id": "toolu_2"})
    r.append(check("another tool leaves no note", not list(handoff.glob("threads-*"))))
    run_hook({"session_id": "s-hook", "transcript_path": str(hook_t), "tool_name": "mcp__memory-layer__moments",
              "tool_input": {"query": "porch  steps"}, "tool_use_id": "toolu_6"})
    r.append(check("a moments search leaves a note keyed by its query (its search log names the session)",
                   (handoff / "moments-toolu_6.json").exists()
                   and json.loads((handoff / "moments-toolu_6.json").read_text(encoding="utf-8"))["key"] == "porch steps"))
    run_hook({"session_id": "s-hook", "transcript_path": str(hook_t), "tool_name": "mcp__memory-layer__recall",
              "tool_input": {"query": "garden  plans"}, "tool_use_id": "toolu_4"})
    nr = take_hook_note("recall", "garden plans", handoff)
    r.append(check("recall leaves a note keyed by its query (2026-11-28)", nr is not None and nr["session_id"] == "s-hook"
                   and nr["agent_id"] is None and nr["compacted"] is None, str(nr)))
    with open(hook_t, "a", encoding="utf-8") as f:
        f.write(json.dumps({"type": "system", "subtype": "compact_boundary", "timestamp": "2026-11-28T14:13:57.851Z"}) + "\n")
    run_hook({"session_id": "s-hook", "transcript_path": str(hook_t), "tool_name": "mcp__memory-layer__recall",
              "tool_input": {"query": "after compact"}, "tool_use_id": "toolu_5", "agent_id": "agent-7"})
    nc = take_hook_note("recall", "after compact", handoff)
    want = datetime.fromisoformat("2026-11-28T14:13:57+00:00").astimezone().strftime("%Y-%m-%dT%H:%M:%S")
    r.append(check("the note says when the session last compacted (local time) and which subagent called",
                   nc is not None and nc["compacted"] == want and nc["agent_id"] == "agent-7"
                   and nc["model"] == "claude-opus-5-5", str(nc)))
    broken = run_hook({"tool_name": WRAP, "tool_input": None})
    r.append(check("bad input never fails the session", broken.returncode == 0 and broken.stdout == ""))
    n = take_hook_note("wrap_up", "Hooked wrap", handoff)
    r.append(check("the server takes the note: session, folder, cwd, model from the transcript",
                   n is not None and n["session_id"] == "s-hook" and n["project"] == "C--dev-hooked"
                   and n["cwd"] == r"C:\dev\hooked\sub" and n["model"] == "claude-opus-5-5" and n["via"] == "hook", str(n)))
    r.append(check("a note is used once", take_hook_note("wrap_up", "Hooked wrap", handoff) is None))
    # Two sessions on the shared service call recall with the same query: each takes its own note by id.
    for tid, sid, at in (("toolu_a", "s-a", "2026-11-28T16:00:00"), ("toolu_b", "s-b", "2026-11-28T16:00:05")):
        (handoff / f"recall-{tid}.json").write_text(json.dumps({"key": "same words", "session_id": sid, "at": at}))
    na = take_hook_note("recall", "same words", handoff, tool_use_id="toolu_a")
    r.append(check("with a tool-use id: that call's note, not the newest with the title",
                   na is not None and na["session_id"] == "s-a" and na["matched"] == "id"
                   and (handoff / "recall-toolu_b.json").exists(), str(na)))
    nb = take_hook_note("recall", "same words", handoff, tool_use_id="toolu_gone")
    r.append(check("an id with no note of its name: the title match", nb is not None and nb["session_id"] == "s-b"
                   and nb["matched"] == "title", str(nb)))
    (handoff / "recall-toolu_c.json").write_text(json.dumps({"key": "dots", "session_id": "s-c", "at": "x"}))
    nd = take_hook_note("recall", "dots", handoff, tool_use_id="../handoff/recall-toolu_c")
    old = handoff / "recall-toolu_never.json"
    old.write_text(json.dumps({"key": "never", "at": "2026-11-01T00:00:00"}))
    os.utime(old, (time.time() - 2 * 86400,) * 2)
    (handoff / "recall-toolu_e.json").write_text(json.dumps({"key": "by id", "session_id": "s-e", "at": "x"}))
    take_hook_note("recall", "by id", handoff, tool_use_id="toolu_e")
    r.append(check("a note taken by id still sweeps notes more than a day old", not old.exists()))
    r.append(check("an id that is a path is not used as one", nd is not None and nd["matched"] == "title", str(nd)))
    # On Windows stdin defaults to cp1252: the hook must read UTF-8 (once a key came out "2029â€“2030").
    garbled = subprocess.run([sys.executable, "-I", str(ROOT / "memory_layer" / "tool_call_hook.py")],
                             input=json.dumps({"session_id": "s-hook", "transcript_path": str(hook_t), "tool_name": WRAP,
                                               "tool_input": {"title": "Jack’s 2029–2030 ā"}, "tool_use_id": "toolu_3"},
                                              ensure_ascii=False).encode("utf-8"), capture_output=True,
                             env={**os.environ, "MEMORY_LAYER_DATA": str(TEST_DATA), "PYTHONIOENCODING": "cp1252"})
    n3 = take_hook_note("wrap_up", "Jack’s 2029–2030 ā", handoff)
    r.append(check("the hook reads UTF-8 whatever the locale", garbled.returncode == 0 and n3 is not None, str(n3)))
    stale = handoff / "wrap_up-toolu_old.json"
    stale.write_text(json.dumps({"key": "Old", "at": "2026-11-01T00:00:00"}), encoding="utf-8")
    os.utime(stale, (time.time() - 2 * 86400,) * 2)
    take_hook_note("wrap_up", "Anything", handoff)
    r.append(check("a note more than a day old is removed", not stale.exists()))
    arch_src = live / "C--dev-hooked" / "s-arch.jsonl"
    arch_src.parent.mkdir(parents=True, exist_ok=True)
    arch_src.write_text('{"type": "user"}\n', encoding="utf-8")
    archived = subprocess.run([sys.executable, "-I", str(ROOT / "memory_layer" / "archive_transcript.py")],
                              input=json.dumps({"transcript_path": str(arch_src)}).encode("utf-8"), capture_output=True,
                              env={**os.environ, "MEMORY_LAYER_DATA": str(TEST_DATA), "PYTHONIOENCODING": "cp1252",
                                   "MEMORY_LAYER_URL": "http://127.0.0.1:9"})  # nothing listens there
    dest = data_root.transcripts(TEST_DATA)
    r.append(check("with no service the /turns hook exits quietly and copies nothing (turns_test covers sending)",
                   archived.returncode == 0 and not archived.stdout and not (dest / "s-arch.jsonl").exists(),
                   f"{archived.returncode} {archived.stderr[-200:]}"))
    calls_log = [json.loads(x) for x in (TEST_DATA / "system" / "hook_calls.jsonl").read_text(encoding="utf-8").splitlines()]
    r.append(check("every hook call is logged with the fields Claude Code sent",
                   len(calls_log) == 7 and "tool_use_id" in calls_log[0]["fields"] and calls_log[1]["tool"] is None,
                   str(calls_log)))
    off_src = live / "C--dev-hooked" / "s-off.jsonl"
    off_src.write_text('{"type": "user"}\n', encoding="utf-8")
    off_in = json.dumps({"transcript_path": str(off_src), "session_id": "s-off", "cwd": "/x/hooked",
                         "hook_event_name": "SessionStart", "prompt": "hi", "tool_name": "Bash"}).encode("utf-8")
    off_env = {**os.environ, "MEMORY_LAYER_DATA": str(TEST_DATA), "MEMORY_LAYER_OFF": "1"}
    off_runs = [subprocess.run([sys.executable, "-I", str(ROOT / "memory_layer" / f"{h}.py")], input=off_in,
                               capture_output=True, env=off_env)
                for h in ("archive_transcript", "tool_call_hook", "push_client", "wake_client")]
    calls_after = (TEST_DATA / "system" / "hook_calls.jsonl").read_text(encoding="utf-8").splitlines()
    r.append(check("MEMORY_LAYER_OFF=1: every hook exits quietly, archives and logs nothing",
                   all(p.returncode == 0 and not p.stdout for p in off_runs) and not (dest / "s-off.jsonl").exists()
                   and not (TEST_DATA / "state" / "memory-layer" / "turns" / "s-off.json").exists()
                   and len(calls_after) == len(calls_log), str([(p.returncode, p.stdout[:80], p.stderr[-200:]) for p in off_runs])))

    shutil.rmtree(TEST_DATA, ignore_errors=True)
    print(f"\n{sum(r)}/{len(r)} passed")
    return 0 if all(r) else 1


if __name__ == "__main__":
    sys.exit(main())
