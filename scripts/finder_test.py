"""Finder test: resumed sessions with two moments become merge proposals.

Fake transcripts and moments in a throwaway data folder (data/finder-test), so real memory is untouched.
Checks: only real resumed pairs are proposed, the moment that covers the whole conversation is kept,
wrap-up moments are found through their code session, the limit holds, a second run adds nothing, a
rejected one never comes back, and the finder changes nothing outside the review queue.
Needs Ollama (embedding model only). Run: ~/.local/share/memory-layer/venv/bin/python scripts/finder_test.py
"""

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "finder-test"
shutil.rmtree(TEST_DATA, ignore_errors=True)
TEST_DATA.mkdir(parents=True)
os.environ["MEMORY_LAYER_DATA"] = str(TEST_DATA)  # before importing memory_layer
sys.path.insert(0, str(ROOT))

from memory_layer import data_root  # noqa: E402
from memory_layer import finder, memory  # noqa: E402

AT = "2026-11-20T09:00:00"
TX = data_root.transcripts(TEST_DATA)
results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))
    results.append(ok)


def transcript(sid: str, uuids) -> None:
    """The service's copy of a session (convert.py's format): its records keep Claude Code's message ids."""
    TX.mkdir(parents=True, exist_ok=True)
    with open(TX / f"{sid}.jsonl", "w", encoding="utf-8") as f:
        f.write(json.dumps({"type": "session", "id": sid, "client": "claude-code", "project": "proj"}) + "\n")
        for i, u in enumerate(uuids):
            f.write(json.dumps({"type": "user" if i % 2 == 0 else "assistant", "n": i, "uuid": u}) + "\n")
        f.write("not json\n")


def moment(con, sid, title, *, origin="ingest", model="claude-opus-5-5", code_session=""):
    return memory.upsert_moment(con, sid, title=title, summary=f"Summary of {title}.", origin=origin,
                                model=model, model_from="thinker", code_session=code_session, started=AT)


def snapshot(con) -> dict:
    return {t: con.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall()
            for t in ("memories", "links", "uses", "threads", "sessions")}


def main() -> int:
    con = memory.connect()
    ids = [f"m{i:04d}" for i in range(200)]

    # A: resumed. a1 has 30 messages; a2 copies them and adds 20. Both have moments.
    transcript("a1", ids[:30]); transcript("a2", ids[:50])
    m_a1, m_a2 = moment(con, "a1", "Early part of A", model="claude-sonnet-5-5"), moment(con, "a2", "All of A")
    # B: resumed, but the earlier part was wrapped up (moment found through code_session).
    transcript("b1", ids[60:90]); transcript("b2", ids[60:100])
    m_b1 = moment(con, "wrap-2026-11-20T08:00", "B wrapped up", origin="wrap_up", code_session="b1")
    m_b2 = moment(con, "b2", "All of B")
    # C: resumed, but only one file has a moment: nothing to merge.
    transcript("c1", ids[100:130]); transcript("c2", ids[100:140])
    moment(con, "c2", "All of C")
    # D: two sessions sharing too few messages (a fork that went its own way).
    transcript("d1", ids[140:170]); transcript("d2", ids[140:150] + [f"x{i}" for i in range(40)])
    moment(con, "d1", "D one"); moment(con, "d2", "D two")

    pairs = finder.resumed_pairs(finder.transcripts(TX))
    check("only real resumed pairs found", [(p[0], p[1]) for p in pairs] == [("a1", "a2"), ("b1", "b2"), ("c1", "c2")],
          str(pairs))

    before = snapshot(con)
    dry = finder.run(con, folder=TX, dry_run=True, at=AT)
    check("dry run changes nothing", len(dry) == 2 and snapshot(con) == before
          and not con.execute("SELECT 1 FROM changes").fetchone(), str(dry))

    lines = finder.run(con, folder=TX, limit=1, at=AT)
    check("limit holds the rest", sum(l.startswith("applied") for l in lines) == 1
          and sum(l.startswith("held") for l in lines) == 1, str(lines))
    lines = finder.run(con, folder=TX, at=AT)
    check("second run applies only the held one", len(lines) == 1 and lines[0].startswith("applied"), str(lines))

    changes = {json.loads(r["payload"])["drop"]: (r, c) for r, c in (
        (memory.resolve_review(con, c["review_id"]), c) for c in con.execute("SELECT * FROM changes"))}
    check("two merges applied, each logged with its undo", len(changes) == 2
          and all(r["status"] == "approved" and bool(json.loads(c["undo"])) for r, c in changes.values()))
    check("the duplicate is retired behind the moment covering the whole conversation",
          memory.get(con, m_a1)["superseded_by"] == m_a2)
    check("different writers named in the reason", "different models" in changes[m_a1][0]["reason"])
    check("wrap-up moment found through its code session", memory.get(con, m_b1)["superseded_by"] == m_b2)
    check("same writer not flagged", "different models" not in changes[m_b1][0]["reason"])
    check("nothing waits in a queue", memory.count_open_reviews(con, at=AT) == 0)

    memory.undo_change(con, changes[m_a1][1]["id"], at=AT)
    check("undo brings the retired moment back", memory.get(con, m_a1)["superseded_by"] is None)
    lines = finder.run(con, folder=TX, at=AT)
    check("an undone merge is never made again, and not logged", lines == [], str(lines))
    lines = finder.run(con, folder=TX, limit=0, at=AT)
    check("with no room, undone ones still aren't called held", lines == [], str(lines))

    # F: the earlier part was wrapped up and then went on, so it has two moments; both are merged.
    transcript("f1", ids[170:195]); transcript("f2", ids[170:200])
    m_f1w = moment(con, "wrap-2026-11-21T08:00", "F wrapped up", origin="wrap_up", code_session="f1")
    m_f1i = moment(con, "f1", "F went on after the wrap-up")
    m_f2 = moment(con, "f2", "All of F")
    finder.run(con, folder=TX, at=AT)
    check("both moments of the earlier part are merged", memory.get(con, m_f1w)["superseded_by"] == m_f2
          and memory.get(con, m_f1i)["superseded_by"] == m_f2)

    con.close()
    shutil.rmtree(TEST_DATA, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
