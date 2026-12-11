"""The night run: the curator's steps in order, once a night (docs/daily-use.md, "The night").

  1. Ollama: on Windows, start the app the way the Start menu does if it isn't answering, and wait
     up to NIGHT_WAIT_OLLAMA_S seconds; on Linux it is a service, so only check.
  2. Ingest: moments for sessions that ended without a wrap-up (memory_layer.ingest), and in the same
     call the keep pass's facts, proposed for review (memory_layer/keep_pass.py). It stops cleanly
     if Claude or Ollama can't answer, and leaves sessions still going for the next run.
  3. The finder: review proposals (no language model), in what's left of FINDER_LIMIT a night.
  3b. Repeats: if lessons were saved since the last check, one Claude call for lessons learned again
     (memory_layer/repeats.py); `repeats_checked` in the record says up to when.
  3c. The judge: one Claude call per open proposal not yet judged (memory_layer/judge.py, docs/judge.md);
     each is approved or rejected, applied and logged, undoable from `review` (nothing
     waits for the user).
  3d. Still true? Old facts that hold how something stood, read against newer memories on the same subject
     (memory_layer/still_true.py, docs/sorting.md): stale ones rewritten or retired, logged and undoable.
  4. The morning note: system/night.json, which the wake note shows as one line ("Last night: ..."), and
     a line in data/night_runs.jsonl.

Once a night on whichever system is up: both systems share this folder, and a run that finished today
is not repeated (--force runs anyway). A night that was missed is caught up the next night it runs,
since ingest and the finder pick up everything not yet done; fading is calculated from dates, so a
skipped night changes nothing. A step that fails is noted and the later steps still run (the finder
doesn't need Claude).

Run: python -m memory_layer.night [--force]
"""

import argparse
import contextlib
import io
import json
import os
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from memory_layer import memory, thinker
from memory_layer.config import OLLAMA_URL, SYSTEM_DIR
from memory_layer.config import FINDER_LIMIT, NIGHT_INGEST_WAIT_S, NIGHT_LOCK_STALE_HOURS, NIGHT_WAIT_OLLAMA_S

NIGHT_PATH = memory.NIGHT_PATH
RUNS_LOG = SYSTEM_DIR / "night_runs.jsonl"
LOCK = SYSTEM_DIR / "night.lock"
INGEST_LOCK = SYSTEM_DIR / "ingest.lock"  # one ingest at a time: the night's and the day worker's
OLLAMA_APP = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama app.exe"


def ollama_up() -> bool:
    try:
        with urllib.request.urlopen(OLLAMA_URL + "/api/tags", timeout=3) as r:
            return r.status == 200
    except OSError:
        return False


def ensure_ollama(wait: int = NIGHT_WAIT_OLLAMA_S) -> str:
    """'' if Ollama answers (starting the Windows app first if needed), else why not."""
    if ollama_up():
        return ""
    if sys.platform != "win32":
        return "Ollama isn't answering (start the ollama service)"
    if not OLLAMA_APP.exists():
        return f"Ollama isn't answering and its app wasn't found at {OLLAMA_APP}"
    subprocess.Popen([str(OLLAMA_APP)], creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    for _ in range(wait):
        time.sleep(1)
        if ollama_up():
            return ""
    return f"Ollama was started but didn't answer within {wait} s"


def _ingest() -> tuple[bool, str, list[str]]:
    """(finished, the STOP line if it stopped, the FAIL / GAVE UP lines for sessions it skipped)."""
    from memory_layer import ingest
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = ingest.main([], wait_s=NIGHT_INGEST_WAIT_S)  # a day worker's run finishes first
    text = out.getvalue()
    print(text, end="")
    lines = text.splitlines()
    stop = next((ln for ln in lines if ln.startswith(("STOP ", "BUSY "))), "")
    return code == 0, stop, [ln for ln in lines if ln.startswith(("FAIL ", "GAVE UP "))]


def _finder(con, limit) -> list[str]:
    from memory_layer import finder
    return finder.run(con, limit=limit)


def _repeats(con, since: str) -> str:
    from memory_layer import repeats
    return repeats.run(con, since)


def _judge(con) -> dict:
    from memory_layer import judge
    return judge.run(con)


def _still_true(con) -> dict:
    from memory_layer import still_true
    return still_true.run(con)




def _ingest_moments(con) -> dict:
    """{(id, updated): title} of live ingest moments: a new or re-summarized one shows up as a new key."""
    return {(r["id"], r["updated"]): r["title"] for r in con.execute(
        "SELECT id, updated, title FROM memories WHERE kind='moment' AND origin='ingest' AND superseded_by IS NULL "
        "ORDER BY updated")}


def _review_ids(con) -> set:
    return {r[0] for r in con.execute("SELECT id FROM review")}


def already_ran(today: str) -> bool:
    last = memory.last_night()
    return last.get("night") == today and last.get("finished") and not last.get("stopped")


@contextlib.contextmanager
def lock(path: Path | None = None, wait_s: float = 0, stale_hours: float = NIGHT_LOCK_STALE_HOURS):
    """One run at a time (a hand run and the timer): yields False if another holds `path` (default the night
    run's) after waiting up to `wait_s`. A lock older than `stale_hours` is a crash's."""
    path = path or LOCK
    deadline = time.time() + wait_s
    while True:
        if path.exists() and time.time() - path.stat().st_mtime > stale_hours * 3600:
            path.unlink(missing_ok=True)
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            if time.time() >= deadline:
                yield False
                return
            time.sleep(2)
    os.write(fd, str(os.getpid()).encode())
    os.close(fd)
    try:
        yield True
    finally:
        path.unlink(missing_ok=True)


def run(*, force=False, ollama=ensure_ollama, ingest=_ingest, finder=_finder, repeats=_repeats, judge=_judge,
        still_true=_still_true) -> dict:
    """The night's steps. The step functions can be swapped in tests. Returns the night's record."""
    started = memory.now()
    today = started[:10]
    if not force and already_ran(today):
        return {"night": today, "skipped": "already ran tonight"}
    with lock() as got:
        if not got:
            return {"night": today, "skipped": "another night run is going"}
        rec = {"night": today, "started": started, "host": sys.platform, "steps": {}}
        last = memory.last_night()
        since = last.get("repeats_checked", "")  # none yet: every lesson is new
        con = memory.connect()
        moments_before, reviews_before = _ingest_moments(con), _review_ids(con)
        con.close()
        problem = ollama()
        rec["steps"]["ollama"] = problem or "ok"
        if problem:
            rec["stopped"] = problem
        else:
            try:
                ok, stop, problems = ingest()
                if problems:
                    rec["ingest_problems"] = problems
                    rec["ingest_failed"] = sum(p.startswith("FAIL ") for p in problems)
                    rec["ingest_gave_up"] = sum(p.startswith("GAVE UP ") for p in problems)
                rec["steps"]["ingest"] = "ok" if ok else (stop or "stopped")
                if not ok:
                    rec["stopped"] = "ingest: " + (stop or "stopped")
            except Exception as e:  # noqa: BLE001
                rec["steps"]["ingest"] = rec["stopped"] = f"ingest failed: {e}"
        con = memory.connect()
        try:
            room = max(0, FINDER_LIMIT - len(_review_ids(con) - reviews_before))  # the keep pass came first
            try:
                rec["steps"]["finder"] = finder(con, room)
            except Exception as e:  # noqa: BLE001
                rec["steps"]["finder"] = f"failed: {e}"
            checked, rec["repeats_checked"] = memory.now(), since  # if the step fails: read them again next night
            try:
                rec["steps"]["repeats"] = repeats(con, since)
                rec["repeats_checked"] = checked  # lessons saved during the step are read next night
            except Exception as e:  # noqa: BLE001
                rec["steps"]["repeats"] = f"failed: {e}"
            rec["proposals"] = len(_review_ids(con) - reviews_before)  # before the judge decides some
            try:
                rec["judge"] = judge(con)
                rec["steps"]["judge"] = "ok" if "stopped" not in rec["judge"] else f"stopped: {rec['judge']['stopped']}"
            except Exception as e:  # noqa: BLE001
                rec["steps"]["judge"] = f"failed: {e}"
            try:  # after the judge: its proposals carry their view, so the judge never reads them
                rec["still_true"] = still_true(con)
                st = rec["still_true"]
                rec["steps"]["still_true"] = "ok" if "stopped" not in st else f"stopped: {st['stopped']}"
            except Exception as e:  # noqa: BLE001
                rec["steps"]["still_true"] = f"failed: {e}"
            now_moments = _ingest_moments(con)
            rec["new_moments"] = [t for (mid, upd), t in now_moments.items() if (mid, upd) not in moments_before]
            rec["finished"] = memory.now()
            # What Claude was used for since the night before (the day worker's summaries, wrap-ups' checks, this
            # night), from the token log; the first night counts the day before it.
            rec["claude"] = thinker.usage(last.get("finished") or (datetime.fromisoformat(started) - timedelta(days=1)).isoformat(), rec["finished"])
            NIGHT_PATH.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
            with open(RUNS_LOG, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            memory.write_wake(con)
        finally:
            con.close()
        return rec


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="The night run: ingest, the finder, repeats, the judge, still-true, the morning note.")
    ap.add_argument("--force", action="store_true", help="run even if a run already finished today")
    a = ap.parse_args(argv)
    print(f"Night run, {datetime.now():%Y-%m-%d %H:%M}")
    rec = run(force=a.force)
    if rec.get("skipped"):
        print(f"Skipped: {rec['skipped']}.")
        return 0
    print(memory.night_line(rec))
    return 1 if rec.get("stopped") else 0


if __name__ == "__main__":
    sys.exit(main())
