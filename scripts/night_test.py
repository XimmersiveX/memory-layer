"""Night run test (docs/daily-use.md, "The night"): the steps run in order, once a night, the morning note
lands in the wake note, a failed step doesn't stop the later ones, and two runs never overlap.

Ingest, Ollama and repeats are stand-ins (no Claude calls); the finder is the real one over an empty
archive. Uses a throwaway data folder (data/night-test), so real memory is untouched.
Needs Ollama (embedding model only). Run: ~/.local/share/memory-layer/venv/bin/python scripts/night_test.py
"""

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "night-test"
shutil.rmtree(TEST_DATA, ignore_errors=True)
TEST_DATA.mkdir(parents=True)
os.environ["MEMORY_LAYER_DATA"] = str(TEST_DATA)  # before importing memory_layer
sys.path.insert(0, str(ROOT))

from memory_layer import memory, night  # noqa: E402

results, calls = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))
    results.append(ok)


def ollama_ok():
    calls.append("ollama")
    return ""


def ollama_down():
    calls.append("ollama")
    return "Ollama isn't answering (test)"


def ingest_one():
    calls.append("ingest")
    con = memory.connect()
    memory.upsert_moment(con, f"s-night-{len(calls)}", title="Fixing the porch light", summary="Jack fixed it.",
                         source="code", started=memory.now(), ended=memory.now(), origin="ingest")
    con.close()
    return True, "", []


def finder_one(con, limit):
    """A merge applied at once, as apply_now records it: the row and its logged change."""
    calls.append("finder")
    rid = os.urandom(4).hex()
    con.execute("INSERT INTO review (id, kind, payload, status, created, source, decided) VALUES (?,?,?,?,?,?,?)",
                (rid, "merge", "{}", "approved", memory.now(), "test", memory.now()))
    con.execute("INSERT INTO changes (id, at, review_id, action, what, undo) VALUES (?,?,?,?,?,?)",
                (os.urandom(4).hex(), memory.now(), rid, "approved", "merge (test)", "[]"))
    con.commit()
    return ["applied merge: test"]


def repeats_ok(con, since):
    calls.append("repeats")
    return "no new lessons (test)"


def still_true_ok(con):
    calls.append("still_true")
    return {"candidates": 3, "read": 3, "applied": 1, "kept": 0, "check": 1, "refused": 0}


def repeats_broken(con, since):
    calls.append("repeats")
    raise RuntimeError("disk full (test)")


con = memory.connect()
con.close()
steps = dict(ollama=ollama_ok, ingest=ingest_one, finder=finder_one, repeats=repeats_ok, still_true=still_true_ok)

# 1. A full night: every step in order, the record, the log line, the morning note in the wake note.
rec = night.run(**steps)
wake = memory.WAKE_PATH.read_text(encoding="utf-8")
check("steps run in order, no judge", calls == ["ollama", "ingest", "finder", "repeats", "still_true"], str(calls))
check("record counts the new moment and the change applied",
      rec.get("new_moments") == ["Fixing the porch light"] and rec.get("changes") == {"merge": 1}, str(rec))
check("night.json written", json.loads(night.NIGHT_PATH.read_text(encoding="utf-8"))["night"] == rec["night"])
check("one line in night_runs.jsonl", len(night.RUNS_LOG.read_text(encoding="utf-8").splitlines()) == 1)
check("wake note has the morning line",
      "**Last night (" in wake and "1 new moment from sessions without a wrap-up (Fixing the porch light)" in wake
      and "applied since the night before: 1 merge(s) (each undoable in `review`)" in wake and "proposal" not in wake
      and "still-true: 1 stale fact(s) sorted (undoable in `review`), 1 need a look" in wake, wake)
check("lock removed after the run", not night.LOCK.exists())

# 2. Once a night: a second run the same day does nothing; --force runs.
calls.clear()
again = night.run(**steps)
check("second run the same night is skipped", again.get("skipped") == "already ran tonight" and calls == [])

# 3. Ollama down: ingest is skipped, the finder and repeats still run, the note says it stopped.
calls.clear()
rec = night.run(force=True, **{**steps, "ollama": ollama_down})
wake = memory.WAKE_PATH.read_text(encoding="utf-8")
check("no ingest without Ollama, later steps still run", calls == ["ollama", "finder", "repeats", "still_true"], str(calls))
check("stopped is recorded and shown", rec.get("stopped", "").startswith("Ollama isn't answering")
      and "stopped: Ollama isn't answering (test) (the rest waits for the next night)" in wake, wake)
check("a stopped night can run again", not night.already_ran(rec["night"]))

# 4. A failing step is noted; the run still finishes.
calls.clear()
rec = night.run(force=True, **{**steps, "repeats": repeats_broken})
wake = memory.WAKE_PATH.read_text(encoding="utf-8")
check("failed step noted", rec["steps"]["repeats"] == "failed: disk full (test)" and "failed: repeats" in wake, wake)
check("night finished anyway", bool(rec.get("finished")) and not night.LOCK.exists())

# 5. Never two at once; a lock left by a crash is cleared after NIGHT_LOCK_STALE_HOURS.
night.LOCK.write_text("123")
calls.clear()
busy = night.run(force=True, **steps)
check("a run already going blocks another", busy.get("skipped") == "another night run is going" and calls == [])
old = time.time() - (night.NIGHT_LOCK_STALE_HOURS + 1) * 3600
os.utime(night.LOCK, (old, old))
stale = night.run(force=True, **steps)
check("a stale lock is cleared", not stale.get("skipped") and calls[-1] == "still_true", str(stale))

# 6. The line goes once the night is old; nothing new says so.
con = memory.connect()
later = memory.wake_text(con, at="2099-01-01T09:00:00")
check("old night not shown", "**Last night" not in later)
check("nothing new", memory.night_line({"finished": "2026-11-28T03:01:00"})
      == "**Last night (2026-11-28 03:01):** nothing new.")
con.close()

# 7. The real finder over an empty archive applies nothing and doesn't fail; only changes since the night
#    before are counted.
calls.clear()
real = night.run(force=True, **{**steps, "ingest": lambda: (True, "", []), "finder": night._finder})
check("real finder step runs", real["steps"]["finder"] == [] and real["changes"] == {}, str(real))

shutil.rmtree(TEST_DATA, ignore_errors=True)
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
