"""Finder test: resumed sessions with two moments become merge proposals.

Fake transcripts and moments in a throwaway data folder (data/finder-test), so real memory is untouched.
Checks: only real resumed pairs are proposed, the moment that covers the whole conversation is kept,
wrap-up moments are found through their code session, the limit holds, a second run adds nothing, a
rejected one never comes back, and the finder changes nothing outside the review queue.
Needs Ollama (embedding model only). Run: .venv\\Scripts\\python.exe scripts\\finder_test.py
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
    check("dry run proposes nothing", len(dry) == 2 and memory.count_open_reviews(con, at=AT) == 0, str(dry))

    lines = finder.run(con, folder=TX, limit=1, at=AT)
    check("limit holds the rest", sum(l.startswith("proposed") for l in lines) == 1
          and sum(l.startswith("held") for l in lines) == 1, str(lines))
    lines = finder.run(con, folder=TX, at=AT)
    check("second run adds only the held one, silent on the open one",
          len(lines) == 1 and lines[0].startswith("proposed"), str(lines))
    check("finder changes nothing outside review", snapshot(con) == before)

    rows = {json.loads(r["payload"])["drop"]: r for r in memory.open_reviews(con, at=AT)}
    check("two proposals", len(rows) == 2)
    a = json.loads(rows[m_a1]["payload"]) if m_a1 in rows else {}
    check("keeps the moment covering the whole conversation", a.get("keep") == m_a2)
    check("different writers named in the reason", "different models" in (rows.get(m_a1, {}) or {})["reason"])
    b = json.loads(rows[m_b1]["payload"]) if m_b1 in rows else {}
    check("wrap-up moment found through its code session", b.get("keep") == m_b2)
    check("same writer not flagged", "different models" not in rows[m_b1]["reason"])
    check("wake note says proposals wait", "proposal" in memory.wake_text(con, at=AT))

    memory.decide_review(con, rows[m_a1]["id"], False, at=AT)
    lines = finder.run(con, folder=TX, at=AT)
    check("a rejected proposal is never proposed again, and not logged", lines == [], str(lines))
    lines = finder.run(con, folder=TX, limit=0, at=AT)
    check("with no room, known proposals still aren't called held", lines == [], str(lines))

    # F: the earlier part was wrapped up and then went on, so it has two moments; both are proposed.
    transcript("f1", ids[170:195]); transcript("f2", ids[170:200])
    m_f1w = moment(con, "wrap-2026-11-21T08:00", "F wrapped up", origin="wrap_up", code_session="f1")
    m_f1i = moment(con, "f1", "F went on after the wrap-up")
    m_f2 = moment(con, "f2", "All of F")
    finder.run(con, folder=TX, at=AT)
    drops = {json.loads(r["payload"])["drop"] for r in memory.open_reviews(con, at=AT)
             if json.loads(r["payload"])["keep"] == m_f2}
    check("both moments of the earlier part are proposed for merging", drops == {m_f1w, m_f1i}, str(drops))

    con.close()
    shutil.rmtree(TEST_DATA, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
