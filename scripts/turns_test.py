"""/turns test: the client's converter, the service's copy and the hook (docs/service.md, "Transcripts").

  1. convert.py: secrets in known formats redacted, the scan's false hits and placeholders left alone;
     memory-layer's own tool results kept as a marker with ids, a wrap_up's `ok`; results cut at the cap
     with their length; thinking kept; side-chains, attachments and toolUseResult dropped.
  2. turns.receive: append, probe, a resend that overlaps (skips what the copy has), a refused send with
     where the copy is, a bad session id, ended.
  3. The hook against the service on a spare port: Stop sends the new lines and only complete ones; a lost
     cursor rescans without duplicates; two hooks at once; SessionEnd ends the session; with the service
     down the hook exits quietly, and the SessionStart catch-up fills the gap once it's back.
  4. Real sessions, read-only, when this machine has the raw archive: no memory-tool text survives.
Uses a throwaway data folder; real memory and real sessions are untouched. No Ollama or Claude calls.
Run: ~/.local/share/memory-layer/venv/bin/python scripts/turns_test.py
"""

import json
import os
import random
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "turns-test"
shutil.rmtree(TEST_DATA, ignore_errors=True)
PROJECTS = TEST_DATA / "claude-projects"
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    PORT = s.getsockname()[1]
ENV = {**{k: v for k, v in os.environ.items() if not k.startswith("MEMORY_LAYER_")},
       "MEMORY_LAYER_DATA": str(TEST_DATA), "MEMORY_LAYER_PORT": str(PORT),
       "MEMORY_LAYER_CLAUDE_PROJECTS": str(PROJECTS), "XDG_STATE_HOME": str(TEST_DATA / "state"),
       "PYTHONWARNINGS": "ignore"}
STATE = TEST_DATA / "state" / "memory-layer" / "turns"  # the hook's cursors
os.environ.update(ENV)  # before importing memory_layer
sys.path.insert(0, str(ROOT))

from memory_layer import data_root, turns  # noqa: E402
from memory_layer.config import TURNS_RESULT_CAP  # noqa: E402
from memory_layer.convert import Converter, convert_file, line_hash, redact  # noqa: E402
from memory_layer.ingest import still_open  # noqa: E402
from memory_layer.transcript import load  # noqa: E402

results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ""))
    results.append(ok)


def feed(raw: list[dict]) -> list[dict]:
    conv = Converter()
    return [r for n, d in enumerate(raw) for r in conv.feed(n, json.dumps(d))]


def asks(text: str, **extra) -> dict:
    return {"type": "user", "uuid": f"u{random.random()}", "timestamp": "2026-12-03T18:00:00Z", "cwd": "/home/x/porch",
            "message": {"content": text}, **extra}


def says(text: str, **extra) -> dict:
    return {"type": "assistant", "uuid": f"a{random.random()}", "timestamp": "2026-12-03T18:00:05Z",
            "message": {"model": "claude-opus-5-5", "content": [{"type": "text", "text": text}]}, **extra}


def tool_call(name: str, cid: str, inp: dict) -> dict:
    return {"type": "assistant", "uuid": f"c{cid}", "timestamp": "2026-12-03T18:00:06Z",
            "message": {"model": "claude-opus-5-5", "content": [{"type": "tool_use", "name": name, "id": cid, "input": inp}]}}


def tool_result(cid: str, content, **extra) -> dict:
    return {"type": "user", "uuid": f"r{cid}", "timestamp": "2026-12-03T18:00:07Z",
            "message": {"content": [{"type": "tool_result", "tool_use_id": cid, "content": content}]}, **extra}


def converter_part() -> None:
    # Secrets: built from pieces, so this file holds none.
    key = "sk-" + "ant-" + "a1B2" * 8
    gh = "gh" + "p_" + "Zx9" * 12
    url = "postgres://app:" + "s3cretPw" + "@db.local:5432/porch"
    bearer = "Bearer " + "eyQ1x" * 6
    pem = "-----BEGIN " + "PRIVATE KEY-----\nMIIEv" + "Q" * 40 + "\n-----END " + "PRIVATE KEY-----"
    out = redact(f"key {key} token {gh} db {url} auth {bearer}\n{pem}\nafter")
    check("secrets: each known format is redacted", all(s not in out for s in (key, gh, "s3cretPw", "eyQ1x" * 6, "MIIEv"))
          and out.count("[redacted:") == 5 and out.endswith("after"), out)
    check("...the URL keeps its shape", "postgres://app:[redacted: password]@db.local" in out, out)
    false_hits = ["mask-" + "sk-" + "a" * 24, "Bearer " + "MY_SERVICE_TOKEN_VARIABLE_NAME", "X-Amz-Credential=AKIA" + "B" * 16,
                  "postgres://user:" + "your-password" + "@localhost", "commit 3f9a1c2b8e7d6f5a4b3c2d1e0f9a8b7c6d5e4f3a"]
    check("...the scan's false hits, placeholders and hashes are left alone",
          [redact(x) for x in false_hits] == false_hits, str([redact(x) for x in false_hits]))

    recall_text = json.dumps({"result": "- Jack likes cedar fences. (id 1a2b3c4d)\n- The gate faces the shed. (id 5e6f7a8b)"})
    big = "x" * (TURNS_RESULT_CAP + 500)
    recs = feed([
        asks("what do we know about the fence?"),
        tool_call("mcp__memory-layer__recall", "t1", {"query": "fence"}),
        tool_result("t1", recall_text),
        tool_call("mcp__plugin_ml_memory-layer__wrap_up", "t2", {"title": "Fence"}),
        tool_result("t2", [{"type": "text", "text": "Wrapped up as moment 'Fence'."}]),
        tool_call("Bash", "t3", {"command": "cat big.log"}),
        tool_result("t3", big, toolUseResult={"stdout": big}),
        {"type": "assistant", "uuid": "th", "timestamp": "2026-12-03T18:00:08Z",
         "message": {"content": [{"type": "thinking", "thinking": "The log is long; cut it.", "signature": "sig"}]}},
        says("side work", isSidechain=True),
        {"type": "attachment", "attachment": {"type": "hook_additional_context", "content": "Memory wake note: secret plans"}},
        {"type": "file-history-snapshot", "snapshot": {}},
    ])
    flat = json.dumps(recs)
    res = {r["id"]: r for rec in recs for r in rec.get("results", [])}
    check("memory-layer results become markers with ids, never their text",
          res["t1"]["text"] == "[memory-layer recall: ids 1a2b3c4d, 5e6f7a8b]" and "cedar" not in flat, res["t1"]["text"])
    check("...a plugin's memory-layer wrap_up is a marker that kept `ok`", res["t2"].get("ok") is True and res["t2"]["memory"] == "wrap_up")
    check("other results are cut at the cap with their length",
          len(res["t3"]["text"].encode()) == TURNS_RESULT_CAP and res["t3"]["len"] == len(big), str(res["t3"].get("len")))
    check("...and the toolUseResult copy is dropped", flat.count("x" * 1000) == len(res["t3"]["text"]) // 1000)
    check("thinking is kept", any("The log is long" in t for rec in recs for t in rec.get("thinking", [])))
    check("side-chains, the wake note and bookkeeping are dropped",
          "side work" not in flat and "wake note" not in flat and "file-history" not in flat)
    check("the first cwd is kept once", [r["cwd"] for r in recs if r["type"] == "cwd"] == ["/home/x/porch"])


def receive_part() -> None:
    sid = "rcv00000-1111-2222-3333-444455556666"
    rec = lambda n: {"type": "user", "n": n, "text": f"line {n}"}  # noqa: E731
    body = {"session": sid, "client": "claude-code", "project": "C--porch", "cwd": "/porch"}
    check("probe of a new session: at 0", turns.receive(body) == (200, {"at": 0}))
    code, reply = turns.receive({**body, "from": 0, "prev": "", "to": 3, "last": "h3", "records": [rec(0), rec(2)]})
    check("first send appended", (code, reply) == (200, {"at": 3}), str(reply))
    code, reply = turns.receive({**body, "from": 3, "prev": "WRONG", "to": 5, "last": "h5", "records": [rec(3)]})
    check("a send whose previous line doesn't match is refused with where the copy is", (code, reply["at"]) == (409, 3))
    code, reply = turns.receive({**body, "from": 3, "prev": "h3", "to": 5, "last": "h5", "records": [rec(3), rec(4)]})
    check("a send that continues is appended", (code, reply) == (200, {"at": 5}))
    code, reply = turns.receive({**body, "from": 3, "prev": "h3", "to": 7, "last": "h7", "records": [rec(3), rec(4), rec(6)]})
    check("a resend that overlaps skips what the copy has", (code, reply) == (200, {"at": 7}))
    ns = [r["n"] for r in json.loads("[" + ",".join(turns.path_for(sid).read_text().splitlines()) + "]")
          if r["type"] == "user"]
    check("...no line twice", ns == [0, 2, 3, 4, 6], str(ns))
    code, reply = turns.receive({**body, "from": 5, "prev": "h5", "to": 7, "last": "h7", "records": [rec(6)]})
    check("an old resend changes nothing", (code, reply) == (200, {"at": 7}) and ns == [0, 2, 3, 4, 6])
    code, reply = turns.receive({**body, "from": 0, "prev": "", "to": 9, "last": "h9", "records": [rec(8)]})
    check("from line 0 into a copy past it: refused (nothing proves it's the same file)", (code, reply["at"]) == (409, 7))
    code, _ = turns.receive({**body, "from": 7, "prev": "h7", "to": 8, "last": "h8", "records": [rec(9)]})
    check("a record outside from..to is refused", code == 400)
    check("a session id that names a path is refused", turns.receive({**body, "session": "../../etc/passwd"})[0] == 400)
    turns.receive({**body, "from": 7, "prev": "h7", "to": 7, "last": "h7", "records": [], "ended": "logout"})
    check("ended: the copy says so and ingest stops waiting", turns.ended(turns.path_for(sid))
          and not still_open(turns.path_for(sid)))
    log = (data_root.system() / "turns.jsonl").read_text().splitlines()
    check("every request is logged", len(log) == 9 and '"refused"' in log[2], f"{len(log)} lines")


# ---- the hook against the service ----

def start():
    p = subprocess.Popen([sys.executable, "-m", "memory_layer.service"], cwd=ROOT, env=ENV,
                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    for _ in range(150):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=1) as r:
                if r.read() == b"ok":
                    return p
        except OSError:
            time.sleep(0.1)
    p.kill()
    raise SystemExit("the service didn't start: " + p.stderr.read().decode()[-2000:])


def stop(p) -> None:
    p.terminate()
    p.wait(timeout=20)


def hook(event: str, path: Path, sid: str, **extra) -> subprocess.CompletedProcess:
    payload = {"hook_event_name": event, "session_id": sid, "transcript_path": str(path), "cwd": "/home/x/porch", **extra}
    return subprocess.run([sys.executable, "-I", str(ROOT / "memory_layer" / "archive_transcript.py")], env=ENV,
                          input=json.dumps(payload).encode(), capture_output=True, timeout=60)


def write(path: Path, raw: list[dict], partial: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(d) + "\n" for d in raw) + partial, encoding="utf-8")


def same(copy: Path, raw: Path) -> bool:
    a, b = load(copy), load(raw)
    return (a.turns, a.title, a.cwd, a.started, a.ended, a.models) == (b.turns, b.title, b.cwd, b.started, b.ended, b.models)


def numbers(copy: Path) -> list[int]:
    """The raw line numbers of the copy's messages (a line can also give a `cwd` record with the same n)."""
    recs = [json.loads(x) for x in copy.read_text().splitlines()]
    return [r["n"] for r in recs if r.get("type") in ("user", "assistant")]


def hook_part() -> None:
    sid = "hook0000-1111-2222-3333-444455556666"
    raw = PROJECTS / "-home-x-porch" / f"{sid}.jsonl"
    copy = turns.path_for(sid)
    talk = [asks("plan the porch lights"), says("Two lights by the door."), asks("and a timer?"), says("A sunrise timer.")]
    svc = start()
    try:
        write(raw, talk[:2], partial='{"type": "user", "mess')
        r = hook("Stop", raw, sid)
        check("Stop: the hook exits 0 and prints nothing", r.returncode == 0 and not r.stdout, r.stderr.decode()[-300:])
        check("...the copy has the complete lines only", turns.mark(sid)[0] == 2 and len(load(copy).turns) == 2,
              str(turns.mark(sid)))
        write(raw, talk)
        hook("Stop", raw, sid)
        check("...the next Stop sends only what's new, and it reads as the raw file", same(copy, raw)
              and numbers(copy) == sorted(set(numbers(copy))), str(numbers(copy)))
        sent = len((data_root.system() / "turns.jsonl").read_text().splitlines())
        with open(raw, "a", encoding="utf-8") as f:  # what Claude Code writes after the Stop hook has run
            f.write(json.dumps({"type": "system", "subtype": "stop_hook_summary"}) + "\n")
        hook("Stop", raw, sid)
        check("only bookkeeping since the last send: nothing is sent",
              len((data_root.system() / "turns.jsonl").read_text().splitlines()) == sent)
        (STATE / f"{sid}.json").unlink()
        talk.append(asks("thanks"))
        write(raw, talk)
        hook("Stop", raw, sid)
        check("a lost cursor: asks the service, reads up to there once, no duplicates",
              same(copy, raw) and numbers(copy) == sorted(set(numbers(copy))), str(numbers(copy)))
        talk += [says("You're welcome."), asks("one more"), says("Sure.")]
        write(raw, talk)
        both = [subprocess.Popen([sys.executable, "-I", str(ROOT / "memory_layer" / "archive_transcript.py")], env=ENV,
                                 stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                for _ in range(2)]
        for p, ev in zip(both, ("Stop", "SessionEnd")):
            p.communicate(json.dumps({"hook_event_name": ev, "session_id": sid, "transcript_path": str(raw),
                                      "reason": "prompt_input_exit"}).encode(), timeout=60)
        check("Stop and SessionEnd at once: every line once, and the session ended",
              same(copy, raw) and numbers(copy) == sorted(set(numbers(copy))) and turns.ended(copy), str(numbers(copy)))
    finally:
        stop(svc)

    # The service down: the hook gives up quietly; the catch-up at the next SessionStart fills the gap.
    talk += [asks("back again after the outage"), says("Picking up.")]
    write(raw, talk)
    r = hook("Stop", raw, sid)
    errors = STATE / "_errors.log"
    check("service down: the hook exits 0, logs no error, the copy waits", r.returncode == 0 and not errors.exists()
          and not same(copy, raw), errors.read_text() if errors.exists() else "")
    other = "late0000-1111-2222-3333-444455556666"
    other_raw = PROJECTS / "-home-x-shed" / f"{other}.jsonl"
    write(other_raw, [asks("a session that ran while it was down"), says("Noted.")])
    hook("Stop", other_raw, other)  # the service is down: the hook only notes it has seen the session
    # A test run (`MEMORY_LAYER_OFF=1 claude -p ...`): its hook does nothing, so no catch-up ever sends it.
    off_sid = "off00000-1111-2222-3333-444455556666"
    off_raw = PROJECTS / "-home-x-shed" / f"{off_sid}.jsonl"
    write(off_raw, [asks("does CLAUDE.local.md load?"), says("Yes.")])
    subprocess.run([sys.executable, "-I", str(ROOT / "memory_layer" / "archive_transcript.py")],
                   env={**ENV, "MEMORY_LAYER_OFF": "1"}, input=json.dumps(
                       {"hook_event_name": "Stop", "session_id": off_sid, "transcript_path": str(off_raw)}).encode(),
                   capture_output=True, timeout=60)
    check("MEMORY_LAYER_OFF: the hook writes nothing at all", not (STATE / f"{off_sid}.json").exists())
    svc = start()
    try:
        dry = subprocess.run([sys.executable, "-I", str(ROOT / "memory_layer" / "archive_transcript.py"), "--catch-up",
                              "--dry-run"], env=ENV, capture_output=True, timeout=60)
        would = json.loads(dry.stdout or b"{}").get("would_send", {})
        check("catch-up --dry-run names what it would send and sends nothing",
              set(would) == {sid, other} and not turns.path_for(other).exists(), dry.stdout.decode()[-300:])
        r = subprocess.run([sys.executable, "-I", str(ROOT / "memory_layer" / "archive_transcript.py"), "--catch-up"],
                           env=ENV, capture_output=True, timeout=60)
        check("catch-up: both sessions filled in", r.returncode == 0 and same(copy, raw)
              and same(turns.path_for(other), PROJECTS / "-home-x-shed" / f"{other}.jsonl"), r.stderr.decode()[-300:])
        check("...but never a MEMORY_LAYER_OFF test run", not turns.path_for(off_sid).exists())
        check("...the resumed session is open again", not turns.ended(copy))
        log = [json.loads(x) for x in (data_root.system() / "turns.jsonl").read_text().splitlines()]
        r2 = subprocess.run([sys.executable, "-I", str(ROOT / "memory_layer" / "archive_transcript.py"), "--catch-up"],
                            env=ENV, capture_output=True, timeout=60)
        log2 = [json.loads(x) for x in (data_root.system() / "turns.jsonl").read_text().splitlines()]
        check("...a second catch-up only asks: nothing to send", r2.returncode == 0 and len(log2) == len(log) + 1
              and log2[-1]["result"] == "status" and log2[-1]["behind"] == 0, str(log2[-1]))
    finally:
        stop(svc)
    check("the hook never wrote the old raw copy", not (data_root.transcripts() / "-home-x-porch").exists())


def real_part() -> None:
    """Up to 20 real sessions from Claude Code's own transcripts on this machine, read-only."""
    live = Path.home() / ".claude" / "projects"
    files = [p for p in live.glob("*/*.jsonl") if p.stat().st_size > 20_000] if live.is_dir() else []
    if not files:
        print("SKIP  real sessions: no Claude Code transcripts on this machine")
        return
    random.seed(7)
    sample = random.sample(files, min(20, len(files)))
    markers = leaks = raw_bytes = conv_bytes = 0
    for p in sample:
        head, recs, lines, last = convert_file(p)
        raw_bytes += p.stat().st_size
        conv_bytes += sum(len(json.dumps(r)) for r in recs)
        for rec in recs:
            for res in rec.get("results", []):
                if res.get("memory"):
                    markers += 1
                    leaks += not res["text"].startswith("[memory-layer ")
        check(f"real session {p.stem[:8]}: its last line's hash is the hook's",
              last == line_hash(p.read_bytes().split(b"\n")[lines - 1]) if lines else True)
    check(f"real sessions: {markers} memory-tool results, all markers", leaks == 0, f"{leaks} leaked")
    check(f"real sessions: the copy is a fraction of the raw ({conv_bytes / max(raw_bytes, 1):.0%})",
          conv_bytes < raw_bytes * 0.3)


def main() -> int:
    converter_part()
    receive_part()
    hook_part()
    real_part()
    shutil.rmtree(TEST_DATA, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
