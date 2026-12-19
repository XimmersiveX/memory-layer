"""Store test: add facts and a moment, search them, check supersede and linking.

Uses a throwaway data folder (data/smoke-test), so real memory is untouched.
Needs Ollama (embedding model only). Run: ~/.local/share/memory-layer/venv/bin/python scripts/smoke_test.py
"""

import json
import os
from datetime import datetime, timedelta
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "smoke-test"
shutil.rmtree(TEST_DATA, ignore_errors=True)
os.environ["MEMORY_LAYER_DATA"] = str(TEST_DATA)  # before importing memory_layer
sys.path.insert(0, str(ROOT))

from memory_layer import memory  # noqa: E402

FACTS = [
    ("Jack prefers Python over JavaScript for personal projects.", "user", "stated"),
    ("Jack's PC has a GTX 1080 with 8 GB of VRAM, so local models must stay small.", "user", "stated"),
    ("Jack decided to keep all memory in one SQLite file instead of a vector database.", "user", "decided"),
    ("Jack switched from pip to uv for new Python projects.", "user", "done"),
]
QUERIES = [
    ("which programming language do I like?", "Python over JavaScript"),
    ("what graphics card do I have?", "GTX 1080"),
    ("where is memory stored?", "SQLite"),
    ("how do I install python packages?", "uv"),
]


def check(name: str, ok: bool, detail: str = "") -> bool:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))
    return ok


def main() -> int:
    con = memory.connect()
    results = []

    ids = [memory.add_fact(con, t, who=w, status=s) for t, w, s in FACTS]
    for q, expect in QUERIES:
        top = memory.search(con, q, kinds=("fact",), limit=1)[0][1]
        results.append(check(f"search {q!r}", expect in top["text"], top["text"]))

    stored = memory.get(con, ids[0])
    results.append(check("text stored word for word", stored["text"] == FACTS[0][0]))
    results.append(check("who/status stored", (stored["who"], stored["status"]) == ("user", "stated")))
    bad = memory.get(con, memory.add_fact(con, "Test fact with bad tags.", who="bob", status="maybe"))
    results.append(check("unknown who/status dropped", bad["who"] is None and bad["status"] is None))

    # A fact written before its session has a moment gets attached when the moment arrives.
    early = memory.add_fact(con, "Jack planned a raised-bed garden.", session_id="s-garden", who="user", status="planned")
    mid = memory.upsert_moment(con, "s-garden", title="Planning a garden", summary="Jack planned a raised-bed vegetable garden.",
                               decisions=["Use drip irrigation"], source="chat", started="2026-11-10T09:00:00")
    results.append(check("orphan fact attached to its moment", memory.get(con, early)["source_id"] == mid))
    mid2 = memory.upsert_moment(con, "s-garden", title="Planning a garden", summary="Jack planned a raised-bed garden with drip irrigation.")
    results.append(check("re-upserting a moment keeps its id", mid2 == mid))
    top = memory.search(con, "garden plans", kinds=("moment",), limit=1)[0][1]
    results.append(check("moment search", top["id"] == mid and "drip" in top["text"]))

    # Superseded facts leave normal search but are kept.
    new = memory.add_fact(con, "Jack switched from pip to uv, and uses uv for every project now.", who="user", status="done")
    memory.supersede(con, ids[3], new, "test correction")
    hits = [r["id"] for _, r in memory.search(con, "python package installer", kinds=("fact",), limit=10)]
    all_hits = [r["id"] for _, r in memory.search(con, "python package installer", kinds=("fact",), limit=10, include_superseded=True)]
    results.append(check("superseded fact hidden from search", ids[3] not in hits and new in hits))
    results.append(check("superseded fact still stored", ids[3] in all_hits))
    link = con.execute("SELECT * FROM links WHERE a=? AND b=?", (new, ids[3])).fetchone()
    results.append(check("correction link stored", link is not None and link["kind"] == "corrects"))

    # Replacing a fact in conversation: a small rewording must replace, not reinforce, the old fact.
    pref = memory.add_fact(con, "Jack wants every conversation kept forever.", who="user", status="stated")
    line = memory.format_line(memory.get(con, pref))
    results.append(check("recall line shows a short id", f"id {pref[:memory.SHORT_ID]}" in line, line))
    rid, old, existing = memory.replace_fact(con, pref[:memory.SHORT_ID], "Jack wants every conversation kept, but not forever.",
                                             who="user", status="decided")
    results.append(check("replace: old fact superseded by the new one",
                         memory.get(con, pref)["superseded_by"] == rid and existing is None and old["id"] == pref))
    results.append(check("replace: new fact stored word for word",
                         memory.get(con, rid)["text"] == "Jack wants every conversation kept, but not forever."))
    # Replacing with text another warm fact already says: point at that fact, store no copy.
    wrong = memory.add_fact(con, "Jack's PC has a GTX 1070.", who="user", status="stated")
    before = con.execute("SELECT count(*) FROM memories").fetchone()[0]
    rid2, _, existing2 = memory.replace_fact(con, wrong[:8], FACTS[1][0], who="user", status="stated")
    after = con.execute("SELECT count(*) FROM memories").fetchone()[0]
    results.append(check("replace with an existing fact reuses it",
                         existing2 is not None and rid2 == ids[1] and after == before
                         and memory.get(con, wrong)["superseded_by"] == ids[1]))
    for name, ref in [("unknown id", "ffffffffff"), ("moment", mid[:8]), ("already replaced", pref[:8])]:
        try:
            memory.replace_fact(con, ref, "Anything.")
            results.append(check(f"replace refuses {name}", False))
        except ValueError as e:
            results.append(check(f"replace refuses {name}", True, str(e)))

    # Meaningful memories fade very slowly; reinforcing with meaningful marks the existing one.
    m1, _, _ = memory.add_or_reinforce(con, "Claude wants to keep the thread about the unwritten part.",
                                       who="claude", status="stated", tier="key", meaningful=True)
    r1 = memory.get(con, m1)
    results.append(check("meaningful fact gets a long half-life",
                         r1["meaningful"] == 1 and r1["half_life"] >= memory.MEANINGFUL_HALF_LIFE))
    later = memory.strength(r1, at=(datetime.fromisoformat(r1["last_used"]) + timedelta(days=180)).isoformat())
    results.append(check("meaningful fact fades slowly", 0.65 < later < 0.75, f"{later:.2f} after 180 days"))
    plain, _, _ = memory.add_or_reinforce(con, "Jack likes short, plain explanations.", who="user", status="stated")
    again, old_row, _ = memory.add_or_reinforce(con, "Jack likes short, plain explanations.", who="user",
                                                status="stated", meaningful=True)
    results.append(check("reinforcing with meaningful marks the existing fact",
                         again == plain and old_row is not None and memory.get(con, plain)["meaningful"] == 1))
    results.append(check("recall line shows meaningful", "meaningful" in memory.format_line(memory.get(con, plain))))

    # Open threads.
    t0 = "2026-11-11T20:00:00"
    lumber, old, _ = memory.open_thread(con, "Buy the lumber for the raised garden bed.", source_id=mid, at=t0)
    results.append(check("thread opened", old is None and memory.get_thread(con, lumber)["status"] == "open"))
    again, old, sim = memory.open_thread(con, "Buy the lumber for the raised garden bed", at="2026-11-13T09:00:00")
    results.append(check("same item again strengthens the open thread, no copy",
                         again == lumber and old is not None and con.execute("SELECT COUNT(*) FROM threads").fetchone()[0] == 1,
                         f"similarity {sim:.3f}" if sim else ""))
    results.append(check("coming up again is a logged use",
                         con.execute("SELECT COUNT(*) FROM uses WHERE memory_id=?", (lumber,)).fetchone()[0] == 1))
    shed, _, _ = memory.open_thread(con, "Paint the shed before winter.", project="home", at=t0)
    tank, _, _ = memory.open_thread(con, "Test the new water heater's pressure valve.", at="2026-09-01T09:00:00")
    listed = [r["id"] for r in memory.list_threads(con, at="2026-11-14T09:00:00")]
    results.append(check("list: warm open threads, most recently mentioned first, quiet left out",
                         listed == [lumber, shed], str([x[:8] for x in listed])))
    results.append(check("quiet=True adds the quiet one at the end",
                         [r["id"] for r in memory.list_threads(con, quiet=True, at="2026-11-14T09:00:00")][-1] == tank))
    results.append(check("project filter", [r["id"] for r in memory.list_threads(con, project="HOME", at="2026-11-14T09:00:00")] == [shed]))
    results.append(check("left out: past the limit, and quiet ones hidden",
                         memory.threads_left_out(con, limit=1, at="2026-11-14T09:00:00") == (1, 1)
                         and memory.threads_left_out(con, quiet=True, at="2026-11-14T09:00:00") == (0, 0)))
    line = memory.format_thread(memory.get_thread(con, tank), at="2026-11-14T09:00:00")
    results.append(check("quiet thread is marked quiet", "quiet" in line and f"id {tank[:8]}" in line, line))
    memory.close_thread(con, lumber[:8], "done", note="bought on Saturday")
    memory.close_thread(con, shed[:8], "dropped")
    done_row = memory.get_thread(con, lumber)
    results.append(check("closed by short id, note kept", done_row["status"] == "done" and done_row["note"] == "bought on Saturday"))
    results.append(check("closed threads leave the list", memory.list_threads(con, quiet=True, at="2026-11-14T09:00:00") == [
        memory.get_thread(con, tank)]))
    for bad, why in ((lumber[:8], "already"), ("ffffffff", "No thread"), (tank[:8] + "x", "No thread")):
        try:
            memory.close_thread(con, bad, "done")
            results.append(check(f"refuses {why}", False))
        except ValueError as e:
            results.append(check(f"refuses: {why}", why in str(e), str(e)))
    try:
        memory.close_thread(con, tank[:8], "finished")
        results.append(check("refuses an unknown status", False))
    except ValueError as e:
        results.append(check("refuses an unknown status", "done" in str(e), str(e)))
    newer, _, _ = memory.open_thread(con, "Buy the lumber for the raised garden bed.", at="2026-11-20T09:00:00")
    results.append(check("an item matching only a closed thread opens a new one", newer != lumber))

    # Starting half-life by kind of fact.
    def hl(text, **kw):
        fid, _, _ = memory.add_or_reinforce(con, text, **kw)
        return memory.get(con, fid)["half_life"]
    results.append(check("a lesson starts at 90 days", hl("Check the camera math order before adding a ceiling.",
                                                          who="claude", status="lesson") == 90))
    results.append(check("a decision starts at 30 days", hl("Jack chose oak for the porch steps.", who="user", status="decided") == 30))
    results.append(check("a stated fact starts at 30 days", hl("Jack's truck is a 2004 Silverado.", who="user", status="stated") == 30))
    results.append(check("a plan starts at 30 days", hl("Jack plans to reseal the driveway in spring.", who="user", status="planned") == 30))
    results.append(check("done news starts at 30 days", hl("The porch light was replaced on Tuesday.", who="user", status="done") == 30))
    results.append(check("no status falls back to 30 days", hl("The shop door sticks in cold weather.") == 30))
    results.append(check("an explicit tier wins", hl("Jack's sister's birthday is in March.", who="user", status="stated", tier="key") == 90))
    results.append(check("meaningful still starts at 365", hl("Jack built this memory so he and Claude can know each other.",
                                                              who="user", status="stated", meaningful=True) == 365))
    plan_id = memory.search(con, "reseal the driveway", kinds=("fact",), limit=1)[0][1]["id"]
    new_id, _, _ = memory.replace_fact(con, plan_id[:8], "Jack decided to repave the driveway instead of resealing it.",
                                       who="user", status="decided")
    results.append(check("a correction starts at 90 days, whatever its status", memory.get(con, new_id)["half_life"] == 90))

    # The wake note: the last note left for the next session, newest sessions, open threads.
    memory.upsert_moment(con, "s-wake", title="Wiring the wake note", summary="Jack and Claude built the wake note.",
                         source="chat", started="2026-11-12T09:30:00", next_session="Start by testing the import line.")
    memory.upsert_moment(con, "s-later", title="A later talk", summary="I talked with Jack about   his garden.",
                         source="chat", started="2026-11-12T10:00:00", model="claude-opus-5-5", model_from="thinker")
    text = memory.write_wake(con, at="2026-11-12T10:30:00")
    lines = text.splitlines()
    results.append(check("wake note written to data/wake.md", memory.WAKE_PATH.read_text(encoding="utf-8") == text))
    # The last conversation itself on top, in its writer's voice, then the note left for this session.
    results.append(check("wake note: opens with the last conversation and its writer",
                         lines[2] == '**Last time: "A later talk"** (2026-11-12 10:00, chat; written by opus-5-5)'
                         and lines[4] == "I talked with Jack about his garden."))
    results.append(check("wake note: the newest note for this session, naming its session when older",
                         '**What I left for this session (from "Wiring the wake note", 2026-11-12 09:30):** Start by testing' in text
                         and text.index("Last time") < text.index("What I left")))
    results.append(check("wake note: earlier sessions listed after",
                         "**Before that:**\n- 2026-11-12 09:30 (chat): Wiring the wake note" in text
                         and "(chat): A later talk" not in text))
    results.append(check("wake note: open threads with ids", f"(id {tank[:8]})" not in text and f"(id {newer[:8]})" in text,
                         "quiet thread left out, warm one listed"))
    results.append(check("wake note stays short", len(lines) <= 30, f"{len(lines)} lines"))

    # Rewriting a session's moments: the old ones stay, superseded and linked; one live moment.
    old_ingest = memory.upsert_moment(con, "s-rw", title="Old ingest", summary="Jack and Claude tuned a carburetor.",
                                      started="2026-11-10T09:00:00", origin="ingest", tier="normal")
    old_wrap = memory.upsert_moment(con, "wrap-rw", title="Old wrap-up", summary="Claude reported the carburetor work.",
                                    started="2026-11-10T11:00:00", origin="wrap_up", code_session="s-rw",
                                    next_session="Check the idle mixture first.")
    memory.use(con, old_wrap, "recall", at="2026-11-11T09:00:00")
    rw = memory.rewrite_moment(con, [old_ingest, old_wrap], "s-rw", title="Tuning the carburetor",
                               summary="I helped Jack tune his carburetor; I had the jet size wrong at first.",
                               keep="Jack tunes by ear.", model="claude-opus-5-5")
    new = memory.get(con, rw)
    d = json.loads(new["details"])
    results.append(check("rewrite: old moments superseded, not deleted",
                         all(memory.get(con, i)["superseded_by"] == rw for i in (old_ingest, old_wrap))))
    results.append(check("rewrite: the new one is the session's live moment", memory.get_moment(con, "s-rw")["id"] == rw))
    results.append(check("rewrite: linked to both old moments",
                         con.execute("SELECT count(*) FROM links WHERE a=? AND kind='rewrites'", (rw,)).fetchone()[0] == 2))
    results.append(check("rewrite: keeps the strongest old moment's use and the newest one's place",
                         new["last_used"] == memory.get(con, old_wrap)["last_used"] and d["started"] == "2026-11-10T11:00:00"
                         and d["next_session"] == "Check the idle mixture first." and new["origin"] == "rewrite"
                         and new["model"] == "claude-opus-5-5"))
    hits = [r["id"] for _, r in memory.search(con, "carburetor tuning", kinds=("moment",), limit=5)]
    results.append(check("rewrite: only the new one in search", rw in hits and old_ingest not in hits and old_wrap not in hits))
    try:
        memory.rewrite_moment(con, [old_ingest], "s-rw", title="x", summary="y")
        twice = False
    except ValueError:
        twice = True
    results.append(check("rewrite: an already-replaced moment can't be rewritten again", twice))

    con.close()
    shutil.rmtree(TEST_DATA, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
