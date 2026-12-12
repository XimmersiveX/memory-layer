"""Review queue test: propose, check, approve, reject, expire.

The step's done condition: proposing changes nothing else in the store (every other table is the same
before and after), and an approval applies exactly the action the proposal carries.
Uses a throwaway data folder (data/review-test), so real memory is untouched.
Needs Ollama (embedding model only). Run: ~/.local/share/memory-layer/venv/bin/python scripts/review_test.py
"""

import json
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "review-test"
shutil.rmtree(TEST_DATA, ignore_errors=True)
TEST_DATA.mkdir(parents=True)
os.environ["MEMORY_LAYER_DATA"] = str(TEST_DATA)  # before importing memory_layer
sys.path.insert(0, str(ROOT))

from memory_layer import data_root  # noqa: E402
from memory_layer import memory  # noqa: E402

AT = "2026-11-20T09:00:00"
LATER = "2026-11-21T09:00:00"
results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))
    results.append(ok)


def raises(fn) -> str:
    try:
        fn()
    except ValueError as e:
        return str(e)
    return ""


def snapshot(con) -> dict:
    """Every table except review, row for row."""
    tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'") if r[0] != "review"]
    return {t: sorted(map(tuple, con.execute(f'SELECT * FROM "{t}"').fetchall())) for t in tables}


def main() -> int:
    # An old store's review table (before the review columns) gains the new columns on connect.
    data_root.store("memory", TEST_DATA).parent.mkdir(parents=True, exist_ok=True)
    old = sqlite3.connect(data_root.store("memory", TEST_DATA))
    old.execute("CREATE TABLE review (id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL, "
                "status TEXT NOT NULL DEFAULT 'open', created TEXT NOT NULL)")
    old.commit()
    old.close()
    con = memory.connect()
    cols = {r["name"] for r in con.execute("PRAGMA table_info(review)")}
    check("old review table gains its new columns", {"cites", "reason", "source", "decided", "note"} <= cols)

    # A small store: two moments of one event, facts, a thread.
    m1 = memory.upsert_moment(con, "s-wrap", title="Karpathy in 2026", summary="Jack asked what Karpathy did in 2026.",
                              source="code", started=AT)
    m2 = memory.upsert_moment(con, "s-ingest", title="Karpathy's 2026 moves", summary="Jack asked about Karpathy in 2026.",
                              source="code", started=AT)
    f_old = memory.add_fact(con, "Jack plans to keep transcripts forever.", who="user", status="planned", created=AT)
    f_new = memory.add_fact(con, "Jack decided transcripts won't be kept once memory-layer is finished.",
                            who="user", status="decided", created=LATER)
    f_fix = memory.add_fact(con, "The test garden uses drip irrigation.", who="user", status="decided", created=AT)
    t = memory.open_thread(con, "Buy the raised-bed lumber", at=AT)
    t_id = t if isinstance(t, str) else t[0]

    before = snapshot(con)
    p_merge, new1 = memory.propose(con, "merge", {"keep": m1[:8], "drop": m2[:8]}, cites=[m1, m2],
                                   reason="The same question, recorded twice.", source="test", at=LATER)
    p_thread, _ = memory.propose(con, "thread_closure", {"thread": t_id[:8], "note": "bought on Nov 21"},
                                 cites=[m1], reason="A later session says it was bought.", source="test", at=LATER)
    p_contra, _ = memory.propose(con, "contradiction", {"old": f_old, "new": f_new}, cites=[f_old, f_new],
                                 reason="A later decision overrides the plan.", source="test", at=LATER)
    p_fix, _ = memory.propose(con, "contradiction", {"old": f_fix, "text": "The test garden is watered by hand.",
                                                     "who": "user", "status": "decided"},
                              reason="Jack changed his mind.", source="test", at=LATER)
    p_keep, _ = memory.propose(con, "keep_pass", {"moment": m2, "model": "claude-opus-5-5", "facts": [
        {"text": "Jack tests questions without web search to see what Claude knows.", "who": "user",
         "status": "stated"}]}, reason="Never wrapped up.", source="test", at=LATER)
    p_reject, _ = memory.propose(con, "keep_pass", {"facts": [{"text": "Jack likes rejected facts."}]},
                                 reason="To be rejected.", source="test", at=LATER)
    check("proposals created", new1 and len({p_merge, p_thread, p_contra, p_fix, p_keep, p_reject}) == 6)
    check("proposing changes nothing else in the store", snapshot(con) == before)

    again, created = memory.propose(con, "merge", {"keep": m1, "drop": m2}, source="test", at=LATER)
    check("the same proposal isn't added twice", again == p_merge and not created)

    check("unknown kind refused", "Unknown kind" in raises(lambda: memory.propose(con, "delete", {})))
    check("merge of one memory refused", "two different" in raises(
        lambda: memory.propose(con, "merge", {"keep": m1, "drop": m1})))
    check("merge of a moment and a fact refused", "not one of each" in raises(
        lambda: memory.propose(con, "merge", {"keep": m1, "drop": f_old})))
    check("unknown id refused", "No memory has id" in raises(
        lambda: memory.propose(con, "merge", {"keep": m1, "drop": "abcdef12"})))
    check("contradiction needs a fact", "not a fact" in raises(
        lambda: memory.propose(con, "contradiction", {"old": m1, "text": "x"})))
    check("keep_pass needs facts", "1 to 6" in raises(lambda: memory.propose(con, "keep_pass", {"facts": []})))
    check("unknown cite refused", "No thread has id" in raises(
        lambda: memory.propose(con, "merge", {"keep": f_old, "drop": f_fix}, cites=["zzzzzz99"])))

    listing = "\n".join(memory.format_review(con, r, at=LATER) for r in memory.open_reviews(con, at=LATER))
    print(listing)
    check("listing says what each would do",
          'Would: keep moment "Karpathy in 2026"' in listing and "retire moment \"Karpathy's 2026 moves\"" in listing
          and 'Would: close thread "Buy the raised-bed lumber" (open) as done (bought on Nov 21).' in listing
          and "Would: retire fact \"Jack plans to keep transcripts forever.\"" in listing
          and 'with "The test garden is watered by hand."' in listing
          and "save 1 fact(s) from moment" in listing and "expires in 14 days" in listing)
    check("cites not in the action are listed", 'Cites: moment "Karpathy in 2026"' in listing)
    check("the wake note doesn't list open proposals (changes are applied at once)",
          "proposal" not in memory.wake_text(con, at=LATER))

    # Approvals apply exactly their action.
    msg = memory.decide_review(con, p_merge[:8], True, note="yes", at=LATER)
    check("merge approved", msg.startswith('Merged: kept moment "Karpathy in 2026"')
          and memory.get(con, m2)["superseded_by"] == m1
          and con.execute("SELECT kind FROM links WHERE a=? AND b=?", (m1, m2)).fetchone()[0] == "duplicate", msg)
    check("a decided proposal can't be decided again", "already approved" in raises(
        lambda: memory.decide_review(con, p_merge, False, at=LATER)))
    msg = memory.decide_review(con, p_thread, True, at=LATER)
    th = memory.get_thread(con, t_id)
    check("thread closed", msg.startswith("Closed (done): Buy the raised-bed lumber") and th["status"] == "done"
          and th["note"] == "bought on Nov 21", msg)
    msg = memory.decide_review(con, p_contra, True, at=LATER)
    check("contradiction by fact approved", memory.get(con, f_old)["superseded_by"] == f_new, msg)
    msg = memory.decide_review(con, p_fix, True, at=LATER)
    fixed = memory.get(con, memory.get(con, f_fix)["superseded_by"])
    check("contradiction by text approved", fixed["text"] == "The test garden is watered by hand."
          and fixed["origin"] == "review", msg)
    msg = memory.decide_review(con, p_keep, True, at=LATER)
    kept = con.execute("SELECT * FROM memories WHERE text LIKE 'Jack tests questions%'").fetchone()
    # m2 was merged into m1 above: the facts go to the live moment, not the retired one.
    check("keep_pass approved, facts on the live moment", kept is not None and kept["origin"] == "review"
          and kept["source_id"] == m1
          and kept["model"] == "claude-opus-5-5" and kept["session_id"] == "s-ingest", msg)
    n_facts = con.execute("SELECT COUNT(*) FROM memories WHERE kind='fact'").fetchone()[0]
    msg = memory.decide_review(con, p_reject, False, note="no", at=LATER)
    check("rejected: nothing applied", msg.startswith("Rejected: save 1 fact(s)")
          and con.execute("SELECT COUNT(*) FROM memories WHERE kind='fact'").fetchone()[0] == n_facts, msg)
    again, created = memory.propose(con, "keep_pass", {"facts": [{"text": "Jack likes rejected facts."}]},
                                    source="test", at=LATER)
    check("a rejected proposal is never proposed again", again == p_reject and not created)

    # A proposal whose action no longer applies stays open, to be rejected.
    f_a = memory.add_fact(con, "Test fact A for staleness.", created=AT)
    f_b = memory.add_fact(con, "Test fact B for staleness.", created=AT)
    p_stale, _ = memory.propose(con, "merge", {"keep": f_a, "drop": f_b}, source="test", at=LATER)
    memory.supersede(con, f_b, f_a, "changed by hand")
    err = raises(lambda: memory.decide_review(con, p_stale, True, at=LATER))
    check("stale proposal not applied", "no longer applies" in err
          and memory.resolve_review(con, p_stale)["status"] == "open", err)
    memory.decide_review(con, p_stale, False, at=LATER)

    # Unanswered proposals expire after 14 days.
    p_old, _ = memory.propose(con, "merge", {"keep": f_new, "drop": fixed["id"]}, source="test", at=AT)
    check("open before 14 days", memory.count_open_reviews(con, at="2026-12-03T08:00:00") == 1)
    check("expired after 14 days", memory.open_reviews(con, at="2026-12-05T09:00:00") == []
          and memory.resolve_review(con, p_old)["status"] == "expired")
    check("wake note quiet when nothing waits", "proposal" not in memory.wake_text(con, at="2026-12-05T09:00:00"))

    statuses = dict(con.execute("SELECT id, status FROM review").fetchall())
    check("every decision recorded", statuses[p_merge] == "approved" and statuses[p_reject] == "rejected"
          and memory.resolve_review(con, p_merge)["note"] == "yes"
          and memory.resolve_review(con, p_merge)["decided"] == LATER)

    # Store review.
    # A short id is a literal prefix: "_" isn't a wildcard.
    check("a short id with _ is taken literally", "No memory has id" in raises(
        lambda: memory.resolve_memory(con, f_new[:3] + "_" + f_new[4:8])))
    # A use inside a caller's transaction joins it: rolled back together.
    before = memory.get(con, f_new)["strength"], con.execute("SELECT COUNT(*) FROM uses").fetchone()[0]
    con.execute("BEGIN IMMEDIATE")
    con.execute("UPDATE memories SET text=text || ' (draft)' WHERE id=?", (f_new,))
    memory.use(con, f_new, "recall", at=LATER)
    check("use() leaves the caller's transaction open", con.in_transaction)
    con.rollback()
    after = memory.get(con, f_new)["strength"], con.execute("SELECT COUNT(*) FROM uses").fetchone()[0]
    check("...so a rollback undoes both", after == before and not memory.get(con, f_new)["text"].endswith("(draft)"))
    # Approving a keep_pass proposal while Ollama fails saves nothing, and the proposal stays open.
    p_two, _ = memory.propose(con, "keep_pass", {"facts": [{"text": "Jack grows tomatoes on the porch."},
                                                           {"text": "Jack waters them at dusk."}]}, source="test", at=LATER)
    real_embed, calls = memory.embed, []
    def flaky(text, **kw):
        calls.append(text)
        if len(calls) == 2:
            raise ConnectionError("Ollama went away")
        return real_embed(text, **kw)
    memory.embed = flaky
    err = ""
    try:
        memory.decide_review(con, p_two, True, at=LATER)
    except ConnectionError as e:
        err = str(e)
    finally:
        memory.embed = real_embed
    saved = con.execute("SELECT COUNT(*) FROM memories WHERE text LIKE 'Jack grows tomatoes%'").fetchone()[0]
    check("Ollama failing mid-approval saves nothing, proposal still open",
          "Ollama went away" in err and saved == 0 and memory.resolve_review(con, p_two)["status"] == "open", err)
    # The wake note's temp file is its own and never left behind.
    wake = TEST_DATA / "wake-test.md"
    memory.write_wake(con, at=LATER, path=wake)
    check("wake note written, no temp file left", wake.exists() and not list(TEST_DATA.glob("wake-test*.tmp")))
    con.close()
    shutil.rmtree(TEST_DATA, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
