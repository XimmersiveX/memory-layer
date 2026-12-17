"""Strength test with a simulated clock: nothing sleeps, every call gets `at`.

Part A, the curves from docs/design.md §3 (no Ollama needed):
  - mentioned once (normal tier) goes cold around day 70
  - used weekly stays warm and never drops below 60%
  - used monthly fades at first, then holds (never cold, and recovers)
  - a jogged cold memory comes back warm at about 35-40%
  - meaningful memories fade very slowly (about a year's half-life); superseded ones are cold at once
Part B, the search paths (needs Ollama for embeddings):
  - cold memories are left out of recall and moments, and jog finds them
  - recall logs uses for its top 3 only
  - a near-duplicate fact strengthens the existing one; a who/status conflict is stored as new
  - every search is logged, and one that finds nothing says so
  - the shadow push picks hits above its cutoff, logs no uses, and skips repeats within a session

Uses a throwaway data folder (data/strength-test), so real memory is untouched.
Run: ~/.local/share/memory-layer/venv/bin/python scripts/strength_test.py
"""

import json
import os
import shutil
import sys
from datetime import datetime, timedelta, timezone
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "strength-test"
shutil.rmtree(TEST_DATA, ignore_errors=True)
os.environ["MEMORY_LAYER_DATA"] = str(TEST_DATA)  # before importing memory_layer
os.environ["MEMORY_LAYER_CLAUDE_PROJECTS"] = str(TEST_DATA / "claude-projects")  # the push reads only transcripts in here
sys.path.insert(0, str(ROOT))

from memory_layer import memory, push_hook  # noqa: E402

DAY0 = datetime(2026, 1, 1, 12, 0, 0)
RNG = np.random.default_rng(0)


def day(n: float) -> str:
    return (DAY0 + timedelta(days=n)).strftime("%Y-%m-%dT%H:%M:%S")


def fake_vec() -> np.ndarray:
    v = RNG.standard_normal(1024).astype(np.float32)
    return v / np.linalg.norm(v)


def check(name: str, ok: bool, detail: str = "") -> bool:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))
    return ok


def s_at(con, fid, n) -> float:
    return memory.strength(memory.get(con, fid), day(n))


def first_cold_day(con, fid, until=400) -> float | None:
    for tenth in range(until * 10):
        if memory.is_cold(memory.get(con, fid), day(tenth / 10)):
            return tenth / 10
    return None


def follow(con, fid, every: int, days: int = 365):
    """Use a memory every `every` days for `days` days. Returns (strength just before
    each use, lowest strength on any day, strength at the end)."""
    before, lowest = [], 1.0
    for d in range(1, days + 1):
        s = s_at(con, fid, d)
        lowest = min(lowest, s)
        if d % every == 0:
            before.append(s)
            memory.use(con, fid, "recall", at=day(d))
    return before, lowest, s_at(con, fid, days)


def pct(xs) -> str:
    return " ".join(f"{x:.0%}" for x in xs)


def part_a(con) -> list[bool]:
    print("--- Part A: curves ---")
    r = []
    add = lambda tier="normal", meaningful=False: memory.add_fact(  # noqa: E731
        con, f"curve {tier}", tier=tier, meaningful=meaningful, created=day(0), vec=fake_vec(), origin="test")

    once = add()
    cold = first_cold_day(con, once)
    r.append(check("mentioned once (normal) goes cold around day 70", cold is not None and 65 <= cold <= 75,
                   f"cold on day {cold}"))
    for tier, lo, hi in (("detail", 30, 40), ("key", 200, 215)):
        c = first_cold_day(con, add(tier))
        r.append(check(f"mentioned once ({tier}) goes cold on time", c is not None and lo <= c <= hi, f"day {c}"))

    weekly = add()
    before, lowest, end = follow(con, weekly, 7)
    print(f"      weekly, strength before each use: {pct(before[:16])} ... end {end:.0%}")
    r.append(check("used weekly stays warm, never below 60%", lowest >= 0.60, f"lowest {lowest:.0%}"))

    monthly = add()
    before, lowest, end = follow(con, monthly, 30)
    print(f"      monthly, strength before each use: {pct(before)}")
    dip = min(before)
    r.append(check("used monthly never goes cold", lowest >= memory.COLD_BELOW, f"lowest {lowest:.0%}"))
    r.append(check("used monthly fades at first", dip < before[0], f"first {before[0]:.0%}, dip {dip:.0%}"))
    r.append(check("used monthly then holds and recovers", before[-1] > dip and before[-1] >= before[2],
                   f"dip {dip:.0%}, last {before[-1]:.0%}"))
    hl = memory.get(con, monthly)["half_life"]
    r.append(check("use stretches the half-life x1.5, up to the cap (2026-11-11)",
                   abs(hl - min(30 * 1.5 ** 12, memory.HALF_LIFE_CAP)) < 1e-6, f"{hl:.0f} days"))

    # The cap: a memory used every day for a month stops at HALF_LIFE_CAP; meaningful at its own cap.
    daily, deep = add(), add("key", meaningful=True)
    for d in range(1, 31):
        memory.use(con, daily, "recall", at=day(d))
        memory.use(con, deep, "recall", at=day(d))
    hl, hl_m = memory.get(con, daily)["half_life"], memory.get(con, deep)["half_life"]
    r.append(check("daily use stops at the cap", hl == memory.HALF_LIFE_CAP, f"{hl:.0f} days"))
    r.append(check("meaningful stops at its own cap", hl_m == memory.MEANINGFUL_HALF_LIFE_CAP, f"{hl_m:.0f} days"))
    r.append(check("used every day, it stays strong", memory.strength(memory.get(con, daily), day(30)) > 0.95))
    r.append(check("at the cap, unused goes cold in about 7 months",
                   not memory.is_cold(memory.get(con, daily), day(30 + 200))
                   and memory.is_cold(memory.get(con, daily), day(30 + 215))))

    jog = add()
    s = memory.use(con, jog, "jog", at=day(75))
    r.append(check("jogging a cold memory brings it back warm at ~35-40%", 0.35 <= s <= 0.40, f"{s:.0%}"))
    r.append(check("uses are logged", con.execute("SELECT COUNT(*) FROM uses WHERE memory_id=?", (jog,)).fetchone()[0] == 1))

    meaningful = add("key", meaningful=True)
    r.append(check("meaningful fades slowly: about half after a year, still warm at two",
                   0.45 < s_at(con, meaningful, 365) < 0.55 and not memory.is_cold(memory.get(con, meaningful),
                                                                    day(730))))
    old, new = add(), add()
    memory.supersede(con, old, new, "test")
    r.append(check("superseded is cold at once", memory.is_cold(memory.get(con, old), day(0))))

    # Several uses on one day: strength rises each time, the half-life stretches once.
    same_day = add()
    for hour in (1, 2, 3, 4):
        memory.use(con, same_day, "recall", at=day(10 + hour / 24))
    hl = memory.get(con, same_day)["half_life"]
    r.append(check("four uses in one day stretch the half-life once", abs(hl - 30 * 1.5) < 1e-6, f"{hl:.0f} days"))
    memory.use(con, same_day, "recall", at=day(11.5))
    hl = memory.get(con, same_day)["half_life"]
    r.append(check("a use on the next day stretches it again", abs(hl - 30 * 1.5 ** 2) < 1e-6, f"{hl:.1f} days"))
    r.append(check("every one of those uses is logged",
                   con.execute("SELECT COUNT(*) FROM uses WHERE memory_id=?", (same_day,)).fetchone()[0] == 5))

    # Migrated moments carry a UTC offset; strength must still be computed (local time).
    con.execute("UPDATE memories SET last_used=? WHERE id=?", ("2026-01-01T12:00:00-07:00", once))
    r.append(check("timestamps with an offset are handled", 0 < s_at(con, once, 1) <= 1))
    return r


def part_b(con) -> list[bool]:
    print("--- Part B: search paths (Ollama) ---")
    r = []
    old_fact = memory.add_fact(con, "Jack's garden shed is painted dark green.", who="user", status="done",
                               created=day(0), origin="test")
    warm_facts = [memory.add_fact(con, t, who="user", status="stated", created=day(200), origin="test") for t in (
        "Jack's garden has three raised beds for vegetables.",
        "Jack waters the garden with a drip irrigation kit.",
        "Jack grows basil and tomatoes in the garden.",
        "Jack keeps his garden tools in a metal box by the back door.",
    )]
    old_moment = memory.upsert_moment(con, "s-old", title="Painting the shed", started=day(0), source="chat",
                                      summary="Jack painted his garden shed dark green over a weekend.")
    new_moment = memory.upsert_moment(con, "s-new", title="Garden watering plan", started=day(200), source="chat",
                                      summary="Jack set up drip irrigation for his raised garden beds.")
    now = day(220)  # old (normal fact, key moment) are cold by now; day-200 ones are warm
    # The query has to match the warm garden memories too: with the search instruction
    # "garden shed colour" scores them under the use floor, so the log wouldn't call them found.

    hits = [h[1]["id"] for h in memory.search_and_log(con, "Jack's garden and garden shed", at=now, session="s-a")]
    r.append(check("cold fact left out of recall", old_fact not in hits))
    r.append(check("cold moment left out of recall", old_moment not in hits))
    garden_hits = hits
    n = con.execute("SELECT COUNT(*) FROM uses WHERE at=?", (now,)).fetchone()[0]
    r.append(check("being found is not a use (a wrap-up names what was used)", len(hits) == 5 and n == 0,
                   f"{len(hits)} hits, {n} uses"))

    # A search that matches nothing well still returns its top hits, but they are not uses.
    off = memory.search_and_log(con, "recipe for banana bread", at=day(220.5))
    n = con.execute("SELECT COUNT(*) FROM uses WHERE at=?", (day(220.5),)).fetchone()[0]
    r.append(check("poor matches are returned but not counted as uses",
                   len(off) > 0 and off[0][0] < memory.USE_MIN_SCORE and n == 0,
                   f"best score {off[0][0]:.2f}, {n} uses"))

    m = [h[1]["id"] for h in memory.search_and_log(con, "painting the shed", kinds=("moment",), at=now)]
    r.append(check("moments leaves cold moments out", m == [new_moment]))

    jog = [h[1]["id"] for h in memory.search_and_log(con, "garden shed colour", jog=True, at=now)]
    r.append(check("jog finds the cold fact", old_fact in jog[:3]))
    r.append(check("jog finds the cold moment", old_moment in jog[:3]))
    r.append(check("jog logs 'jog' uses", con.execute("SELECT COUNT(*) FROM uses WHERE how='jog'").fetchone()[0] == len(jog[:3])))
    r.append(check("jogged fact is warm again", not memory.is_cold(memory.get(con, old_fact), now),
                   f"{s_at(con, old_fact, 220):.0%}"))
    hits = [h[1]["id"] for h in memory.search(con, "garden shed colour", at=now)]
    r.append(check("jogged fact shows up in normal recall", old_fact in hits))

    # Near-duplicate reinforcement.
    target = warm_facts[1]
    before = memory.get(con, target)
    count = con.execute("SELECT COUNT(*) FROM memories WHERE kind='fact'").fetchone()[0]
    fid, existing, sim = memory.add_or_reinforce(con, "Jack waters the garden with a drip-irrigation kit.",
                                                 who="user", status="stated", at=day(221))
    after = memory.get(con, target)
    count2 = con.execute("SELECT COUNT(*) FROM memories WHERE kind='fact'").fetchone()[0]
    r.append(check("near-duplicate strengthens the existing fact", fid == target and existing is not None,
                   f"similarity {sim:.3f}" if sim else "stored as new"))
    r.append(check("near-duplicate adds no copy", count2 == count))
    r.append(check("reinforce is a logged use", after["last_used"] == day(221) and after["half_life"] > before["half_life"]
                   and con.execute("SELECT COUNT(*) FROM uses WHERE memory_id=? AND how='reinforce'", (target,)).fetchone()[0] == 1))

    fid, existing, _ = memory.add_or_reinforce(con, "Jack waters the garden with a drip irrigation kit.",
                                               who="user", status="planned", at=day(221))
    r.append(check("same text, different status is stored as new", existing is None and fid != target))
    fid, existing, _ = memory.add_or_reinforce(con, "Jack's neighbour has a pond with koi.", at=day(221))
    r.append(check("an unrelated fact is stored as new", existing is None))
    # A restated cold fact comes back warm with its history, not as a second copy.
    cold_fact = memory.add_fact(con, "Jack keeps his seed packets in a tin box in the shed.", who="user",
                                status="stated", created=day(0))
    was_cold = memory.is_cold(memory.get(con, cold_fact), day(221))
    count = con.execute("SELECT COUNT(*) FROM memories WHERE kind='fact'").fetchone()[0]
    fid, existing, _ = memory.add_or_reinforce(con, "Jack keeps his seed packets in a tin box in the shed.",
                                               who="user", status="stated", at=day(221))
    r.append(check("a restated cold fact is revived, not copied",
                   was_cold and fid == cold_fact and existing is not None
                   and not memory.is_cold(memory.get(con, cold_fact), day(221))
                   and con.execute("SELECT COUNT(*) FROM memories WHERE kind='fact'").fetchone()[0] == count))

    # Search log: every search is logged, and one that finds nothing says so.
    log = [json.loads(line) for line in memory.SEARCH_LOG.read_text(encoding="utf-8").splitlines()]
    bread = [e for e in log if e["query"] == "recipe for banana bread"]
    garden = [e for e in log if e["query"] == "Jack's garden and garden shed"]
    r.append(check("search log marks a search that found nothing",
                   len(bread) == 1 and not bread[0]["found"] and bread[0]["used"] == 0 and bool(bread[0]["top"])))
    r.append(check("search log marks a search that found something",
                   len(garden) == 1 and garden[0]["found"] and garden[0]["used"] == 0))
    r.append(check("search log names the session and every memory shown",
                   garden[0]["session"] == "s-a" and garden[0]["shown"] == garden_hits))
    jogged = [e for e in log if e["query"] == "garden shed colour"]
    r.append(check("search log counts a jog's uses", len(jogged) == 1 and jogged[0]["used"] == len(jog[:3])))

    # Shadow push (build C point 0): logs what it would push, pushes nothing, logs no uses.
    push_log = TEST_DATA / "system" / "pushes.jsonl"
    push_hook.PUSH_MIN_SCORE = memory.USE_MIN_SCORE  # the test store's scores are lower than real ones
    push_hook.PUSH_MIN_SCORE_MOMENT = memory.USE_MIN_SCORE
    uses_before = con.execute("SELECT COUNT(*) FROM uses").fetchone()[0]
    msg = {"prompt": "How is Jack's garden watering going?", "session_id": "s1"}
    first = push_hook.shadow(msg, con, at=day(222), log=push_log)
    r.append(check("shadow push picks memories above the cutoff, at most PUSH_MAX",
                   first["status"] == "ok" and 0 < len(first["would_push"]) <= push_hook.PUSH_MAX
                   and all(h["score"] >= push_hook.PUSH_MIN_SCORE for h in first["warm"]
                           if h["id"] in first["would_push"]), f"{first.get('would_push')}"))
    r.append(check("shadow push logs no uses", con.execute("SELECT COUNT(*) FROM uses").fetchone()[0] == uses_before))
    pushed = push_hook.context_for(con, first)
    r.append(check("pushed context is labeled and has one line per pick, with its id",
                   pushed.startswith(push_hook.PUSH_HEADER)
                   and len(pushed.splitlines()) == 1 + len(first["would_push"])
                   and all(i[:memory.SHORT_ID] in pushed or "[moment]" in pushed for i in first["would_push"])
                   and push_hook.context_for(con, {"would_push": []}) == "", pushed[:200]))
    again = push_hook.shadow(msg, con, at=day(222)[:-2] + "40", log=push_log)  # 40 seconds later
    r.append(check("a memory just pushed in this session isn't pushed again",
                   not set(again["would_push"]) & set(first["would_push"])
                   and set(again["repeats"]) == set(first["would_push"])))
    other = push_hook.shadow({**msg, "session_id": "s2"}, con, at=day(222)[:-2] + "50", log=push_log)
    r.append(check("another session can push it", other["would_push"] == first["would_push"]))
    # Moments need more than facts; the cap comes after, so a fact takes the slot.
    push_hook.PUSH_MIN_SCORE_MOMENT = 1.01
    high = push_hook.shadow({**msg, "session_id": "s4"}, con, at=day(222)[:-2] + "55", log=push_log)
    push_hook.PUSH_MIN_SCORE_MOMENT = memory.USE_MIN_SCORE
    kinds = {h["id"]: h["kind"] for h in high["warm"]}
    facts_ok = [h["id"] for h in high["warm"] if h["kind"] == "fact" and h["score"] >= push_hook.PUSH_MIN_SCORE]
    r.append(check("a moment under its own floor isn't pushed; facts fill the slots",
                   any(k == "moment" for k in kinds.values())
                   and all(kinds[i] == "fact" for i in high["would_push"])
                   and high["would_push"] == facts_ok[:push_hook.PUSH_MAX], f"{high['warm']}"))
    # A compaction drops the session's pushes from context, so they can be pushed again.
    tp = TEST_DATA / "claude-projects" / "-home-x" / "s3.jsonl"
    tp.parent.mkdir(parents=True, exist_ok=True)
    s3 = {**msg, "session_id": "s3", "transcript_path": str(tp)}
    before = push_hook.shadow(s3, con, at=day(222)[:-2] + "10", log=push_log)
    compact_utc = datetime.fromisoformat(day(222)[:-2] + "20").astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    tp.write_text(json.dumps({"type": "system", "subtype": "compact_boundary", "timestamp": compact_utc}) + "\n",
                  encoding="utf-8")
    after = push_hook.shadow(s3, con, at=day(222)[:-2] + "45", log=push_log)
    r.append(check("after a compaction a memory can be pushed again in the same session",
                   before["would_push"] and after["would_push"] == before["would_push"] and not after["repeats"],
                   f"{before.get('would_push')} {after.get('would_push')} {after.get('repeats')}"))
    later = push_hook.shadow(msg, con, at=day(222.05), log=push_log)  # 72 minutes later
    r.append(check("after PUSH_REPEAT_MINUTES it can be pushed again", later["would_push"] == first["would_push"]))
    short = push_hook.shadow({**msg, "prompt": "ok, do it"}, con, at=day(222.1), log=push_log)
    r.append(check("short messages push nothing", short["status"] == "skipped: short" and "warm" not in short))
    wrapped = push_hook.shadow({**msg, "prompt": "<system-reminder>\nThe user started this session without "
                                "choosing a project folder, so your working directory is a scratch workspace.\n"
                                "</system-reminder>\nok, do it"}, con, at=day(222.2), log=push_log)
    r.append(check("the app's <system-reminder> blocks aren't searched",
                   wrapped["status"] == "skipped: short" and wrapped["prompt"] == "ok, do it"
                   and wrapped["stripped_words"] > 0, f"{wrapped}"))
    report = push_hook.shadow({**msg, "prompt": '<agent-message from="a1">\n[Subagent hand-back] Jack\'s garden '
                               "watering schedule, full report follows...\n</agent-message>\nok, thanks"},
                              con, at=day(222.21), log=push_log)
    r.append(check("a subagent's report isn't searched as the user's words",
                   report["status"] == "skipped: short" and report["prompt"] == "ok, thanks", f"{report}"))
    skips = {"All right, Claude, where are we at?": "skipped: greeting",
             "How's it going, Claude?": "skipped: greeting",
             "Hey Claude, what's up?": "skipped: greeting",
             "All right, let's wrap up this session.": "skipped: wrap-up",
             "Awesome, thank you. You can wrap up this session. I'll start a new session whenever I get to work.":
                 "skipped: wrap-up",
             "Go ahead and push and let's clean up this session.": "skipped: wrap-up",
             "I didn't wrap up the session to see if it's there. How is Jack's garden watering going?": "ok",
             "Hey Claude, how is Jack's garden watering going?": "ok"}
    got = {p: push_hook.shadow({**msg, "prompt": p, "session_id": "s9"}, con, at=day(222.22), log=push_log)
           for p in skips}
    wrong = {p: g["status"] for p, g in got.items() if g["status"] != skips[p]}
    r.append(check("greetings and wrap-up requests push nothing; talk about a wrap-up still does", not wrong, f"{wrong}"))
    addressed = got["Hey Claude, how is Jack's garden watering going?"]
    r.append(check("Claude's name is dropped from the query only where Claude is addressed",
                   addressed.get("query") == "how is Jack's garden watering going?"
                   and push_hook.topic_words("Is there a Claude desktop app for Linux?")
                   == "Is there a Claude desktop app for Linux?", f"{addressed.get('query')}"))
    own_id =memory.add_fact(con, "Jack waters the garden every morning before work.", session_id="s3",
                             origin="remember", created=day(222.3))
    mine = push_hook.shadow({**msg, "session_id": "s3"}, con, at=day(222.3), log=push_log)
    theirs = push_hook.shadow({**msg, "session_id": "s4"}, con, at=day(222.3), log=push_log)
    r.append(check("a session's own fact isn't pushed back to it; for another session it's not its own",
                   own_id in mine["own"] and own_id not in mine["would_push"] and theirs["own"] == [],
                   f"mine={mine.get('own')} {mine.get('would_push')} theirs={theirs.get('would_push')}"))
    wrap_mid = memory.upsert_moment(con, "wrap-s5", title="Garden wrap-up", summary="Watering talk.", source="code",
                                    origin="wrap_up", code_session="s5")
    wrap_fact = memory.add_fact(con, "Jack waters the garden at dawn on weekdays.", session_id="wrap-s5",
                                source_id=wrap_mid, origin="wrap_up", created=day(222.3))
    after_wrap = push_hook.shadow({**msg, "session_id": "s5"}, con, at=day(222.31), log=push_log)
    r.append(check("a fact from this session's own wrap-up isn't pushed back to it",
                   wrap_fact in after_wrap["own"] and wrap_fact not in after_wrap["would_push"], f"{after_wrap.get('own')}"))
    r.append(check("filler words count only as an opening",
                   push_hook.topic_words("Well, so the man page is well written") == "the man page is well written"))
    path_msg = push_hook.shadow({**msg, "prompt": "/mnt/data/notes/garden.md, how is the watering going?",
                                 "session_id": "s6"}, con, at=day(222.32), log=push_log)
    cmd_msg = push_hook.shadow({**msg, "prompt": "/code-review high on the garden watering hook",
                                "session_id": "s6"}, con, at=day(222.32), log=push_log)
    r.append(check("a message starting with a path is searched; a slash command isn't",
                   path_msg["status"] == "ok" and cmd_msg["status"] == "skipped: command",
                   f"{path_msg['status']} {cmd_msg['status']}"))
    named = push_hook.users_words("Why does a <system-reminder> tag confuse the garden watering log?")
    r.append(check("a tag named mid-sentence is the user's words, not an app block",
                   named == "Why does a <system-reminder> tag confuse the garden watering log?", named))
    ro = memory.connect_read_only(con.execute("PRAGMA database_list").fetchone()["file"])
    try:
        via_ro = push_hook.shadow({**msg, "session_id": "s7"}, ro, at=day(222.33), log=push_log)
        refused = False
        try:
            ro.execute("UPDATE memories SET text=text WHERE 0")
        except Exception:
            refused = True
    finally:
        ro.close()
    r.append(check("the push hook's read-only store searches and refuses writes",
                   via_ro["status"] == "ok" and refused, via_ro["status"]))

    # For the docs: how close do realistic paraphrases and status changes get?
    base = memory.embed("Jack decided to keep all memory in one SQLite file.")
    for t in ("Jack plans to keep all memory in one SQLite file.",
              "Jack is considering keeping all memory in one SQLite file.",
              "All of Jack's memory is kept in a single SQLite file.",
              "Jack decided to keep all memory in one SQLite file"):
        print(f"      similarity {float(base @ memory.embed(t)):.3f}  {t}")
    return r


def main() -> int:
    results = []
    for name, part in (("a.db", part_a), ("b.db", part_b)):  # separate stores so the parts don't mix
        con = memory.connect(TEST_DATA / name)
        results += part(con)
        con.close()
    shutil.rmtree(TEST_DATA, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
