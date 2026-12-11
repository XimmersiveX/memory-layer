"""The finder: the curator's code half.

Plain code, no language model: it reads the store and the transcript archive and applies what it finds at
once, logged and undoable (memory.apply_now, docs/changes.md): its test is exact, so nothing is left to judge.

Its one job so far: **resumed sessions with two moments.** When a Code session is resumed, the new
transcript copies the earlier one's messages (same message ids), so one conversation can end up with
two moments, one per file. That is an exact test, unlike embedding similarity: on a replay every
similarity cutoff mostly found deliberate repeats (the same question to two models, persona reviews run
side by side) and follow-up sessions, while shared message ids found exactly the two known cases.

Run: python -m memory_layer.finder [--dry-run] [--limit N] [--transcripts DIR]
"""

import argparse
import json
import sys
from pathlib import Path

from memory_layer import memory
from memory_layer.ingest import ARCHIVE
from memory_layer.config import FINDER_LIMIT, RESUMED_MIN_CONTAINED, RESUMED_MIN_SHARED

SOURCE = "finder"


def message_ids(path: Path) -> set[str]:
    """The ids of a session's user and assistant messages (copied unchanged when a session is resumed).
    Both formats keep them: `uuid` on Claude Code's records and on the service's copy."""
    ids = set()
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                x = json.loads(line)
            except ValueError:
                continue
            if isinstance(x, dict) and x.get("uuid") and x.get("type") in ("user", "assistant"):
                ids.add(x["uuid"])
    return ids


def transcripts(folder: Path) -> list[Path]:
    """One file per session (as ingest reads them)."""
    return list(folder.glob("*.jsonl"))


def resumed_pairs(paths) -> list[tuple[str, str, int, int, int]]:
    """(shorter session, longer session, shared, shorter's count, longer's count) for every two
    transcripts that hold the same conversation: the longer one contains most of the shorter one."""
    ids = {p.stem: message_ids(p) for p in paths}
    owner: dict[str, list[str]] = {}
    for sid, s in ids.items():
        for m in s:
            owner.setdefault(m, []).append(sid)
    shared: dict[tuple[str, str], int] = {}
    for sids in owner.values():
        for i, a in enumerate(sids):
            for b in sids[i + 1:]:
                key = tuple(sorted((a, b)))
                shared[key] = shared.get(key, 0) + 1
    out = []
    for (a, b), n in shared.items():
        short, long_ = sorted((a, b), key=lambda s: (len(ids[s]), s))
        if n >= RESUMED_MIN_SHARED and n >= RESUMED_MIN_CONTAINED * len(ids[short]):
            out.append((short, long_, n, len(ids[short]), len(ids[long_])))
    return sorted(out)


def live_moments(con, session_id: str) -> list:
    """The live moments for a Code session, oldest first: ingest's (session_id) and a wrap-up's
    (details.code_session). A session wrapped up and then continued has both."""
    return con.execute(
        "SELECT * FROM memories WHERE kind='moment' AND superseded_by IS NULL AND "
        "(session_id=? OR json_extract(details, '$.code_session')=?) ORDER BY created",
        (session_id, session_id)).fetchall()


def duplicate_candidates(con, paths) -> list[dict]:
    """Merges for resumed sessions that have a moment for each file. Keeps the moment of the transcript that
    holds the whole conversation; the retired one stays, linked as its duplicate."""
    out = []
    for short, long_, n, n_short, n_long in resumed_pairs(paths):
        kept = live_moments(con, long_)
        if not kept:
            continue
        keep = kept[0]
        base = (f"One conversation saved as two transcript files: session {long_[:8]} was resumed from "
                f"{short[:8]} and holds {n} of its {n_short} messages ({n_long} in all), so one moment "
                f"covers it all.")
        for drop in live_moments(con, short):  # every moment of the earlier part, if it has two
            if drop["id"] == keep["id"]:
                continue
            reason = base
            wk, wd = memory.written_by(keep), memory.written_by(drop)
            if wk != wd:
                reason += f" Written by different models ({wk} kept, {wd} retired)."
            out.append({"kind": "merge", "action": {"keep": keep["id"], "drop": drop["id"]},
                        "cites": [keep["id"], drop["id"]], "reason": reason})
    return out


def run(con, *, folder: Path = ARCHIVE, limit: int = FINDER_LIMIT, dry_run: bool = False, at=None) -> list[str]:
    """Find candidates and apply up to `limit` new ones. Returns one line per candidate."""
    lines, made = [], 0
    for c in duplicate_candidates(con, transcripts(folder)):
        label = memory._would(con, c["kind"], c["action"])
        if dry_run:
            lines.append(f"would apply {c['kind']}: {label}")
            continue
        if made >= limit:
            if memory.made_before(con, c["kind"], c["action"]):  # made, undone or no longer applying: nothing to say
                continue
            lines.append(f"held for a later night (limit {limit}): {label}")
            continue
        try:
            done = memory.apply_now(con, c["kind"], c["action"], cites=c["cites"], why=c["reason"], source=SOURCE, at=at)
        except ValueError as e:  # changed since it was found (a moment retired): the rest still run
            lines.append(f"skipped {c['kind']}: {label} ({e})")
            continue
        if done is not None:  # one made or undone before says nothing: it would repeat every night
            made += 1
            lines.append(f"applied {c['kind']}: {label}")
    if made:
        memory.write_wake(con, at=at)
    return lines


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Find and apply exact merges (no language model).")
    ap.add_argument("--dry-run", action="store_true", help="list candidates, change nothing")
    ap.add_argument("--limit", type=int, default=FINDER_LIMIT, help=f"new merges per run (default {FINDER_LIMIT})")
    ap.add_argument("--transcripts", type=Path, default=ARCHIVE, help="transcript archive folder")
    a = ap.parse_args(argv)
    con = memory.connect()
    lines = run(con, folder=a.transcripts, limit=a.limit, dry_run=a.dry_run)
    print("\n".join(lines) if lines else "Nothing found.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
