"""A stretch's facts: what the stretch call wrote, checked in code and saved.

A stretch's moment keeps the story and the decisions but loses what a wrap-up saves as separate
facts: on a replay, 2 of 20 wrap-up facts came through whole and few of Claude's lessons as lessons.
So the same call that writes the moment also writes those facts, in the
wrap-up's own form, each with a quote (summarize.facts_prompt; one read of the transcript), under the rule
for what belongs in memory. This module checks them and saves what passes at once, as one change per
stretch, logged and undoable (memory.apply_now, docs/changes.md). The change's kind is stored as
`keep_pass`, the name from when a separate pass wrote these facts. No second call reviews them:
on a replay the writing call with the rule in its prompt kept 71% worth keeping, the old propose-then-judge
path about 20%.

Three checks before anything is saved:
  1. every fact quotes the line of the conversation it rests on, and the quote must be found in the
     transcript (whitespace and case aside) or the fact is dropped: no invented details;
  2. a fact memory already holds (similarity >= DUPLICATE_SIMILARITY to a live fact) is dropped, and so is
     one the session saved itself with `remember` (similarity >= SAME_SESSION_DUPLICATE_SIMILARITY to any
     fact of that session, a replaced one too: the stretch call reads the transcript, which shows what was
     said, not what was saved);
  3. at most REVIEW_MAX_FACTS facts.

Every stretch read leaves one line in system/stretch_facts.jsonl (LOG): what the call wrote, what was kept
and what was dropped, with why. The worker's printed line only reaches the journal, which doesn't last.
"""

import json
import re

from memory_layer import memory
from memory_layer.config import DUPLICATE_SIMILARITY
from memory_layer.config import MIN_QUOTE_WORDS
from memory_layer.config import SAME_SESSION_DUPLICATE_SIMILARITY, SYSTEM_DIR
from memory_layer.transcript import Session, to_text



LOG = SYSTEM_DIR / "stretch_facts.jsonl"


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("’", "'").replace("“", '"').replace("”", '"')).strip().lower()


def quote_found(quote: str, text_norm: str) -> bool:
    q = _norm(quote).strip(" .\"'…")
    return len(q.split()) >= MIN_QUOTE_WORDS and q in text_norm


def check(con, sess: Session, facts: list[dict], *, known_before: str | None = None):
    """(kept, dropped with why): quotes found in the transcript, nothing memory already holds or the session
    saved itself, at most REVIEW_MAX_FACTS. known_before: count only facts created before this time as known
    (the replay, so the wrap-up's own later facts don't hide what the stretch call recovers)."""
    text_norm = _norm(to_text(sess))
    live = [r for r in con.execute("SELECT * FROM memories WHERE kind='fact' AND superseded_by IS NULL")
            if not known_before or r["created"] < known_before]
    own = [r for r in con.execute("SELECT * FROM memories WHERE kind='fact' AND session_id=?", (sess.session_id,))
           if not known_before or r["created"] < known_before]  # replaced ones too
    kept, dropped = [], []
    for f in facts:
        if not quote_found(f.get("quote", ""), text_norm):
            dropped.append((f, "quote not found in the transcript"))
            continue
        vec = memory.embed(f["text"])
        top = memory._rank(live, vec, 1)
        if top and top[0][0] >= DUPLICATE_SIMILARITY:
            dropped.append((f, f"already in memory ({top[0][0]:.2f}): {top[0][1]['text']}"))
            continue
        mine = memory._rank(own, vec, 1)
        if mine and mine[0][0] >= SAME_SESSION_DUPLICATE_SIMILARITY:
            dropped.append((f, f"already saved in this session ({mine[0][0]:.2f}): {mine[0][1]['text']}"))
            continue
        if len(kept) >= memory.REVIEW_MAX_FACTS:
            dropped.append((f, f"over {memory.REVIEW_MAX_FACTS} facts"))
            continue
        kept.append(f)
    return kept, dropped


def save(con, moment_id: str, sess: Session, facts: list[dict], model: str | None, at=None) -> str | None:
    """Save the stretch's facts at once as one change, kind `keep_pass` (memory.apply_now). Returns what was saved, or
    None (nothing to save, or the same set was saved or undone before)."""
    if not facts:
        return None
    action = {"facts": [{"text": f["text"], "who": f["who"], "status": f["status"]} for f in facts],
              "moment": moment_id, "model": model or ""}
    quotes = "; ".join(f"\"{memory._short(f['quote'], 120)}\"" for f in facts)
    reason = (f"Session {sess.session_id[:8]} had no wrap-up for this part; Claude ({model or 'unknown model'}) read "
              f"it afterwards and kept these. Each rests on a line found in the transcript: {quotes}")
    return memory.apply_now(con, "keep_pass", action, cites=[moment_id], why=reason, source="keep_pass",
                            model=model, at=at)


def run_one(con, sess: Session, asked: list[dict], moment_id: str | None, *, model: str | None = None,
            dry_run=False, known_before: str | None = None) -> dict:
    """Check the facts the summary call wrote (summarize(..., facts=True)) and, unless dry_run or no moment,
    save them. Returns what happened, for logs and the replay."""
    kept, dropped = check(con, sess, asked, known_before=known_before)
    saved = None
    if kept and moment_id and not dry_run:
        saved = save(con, moment_id, sess, kept, model)
    if not dry_run:
        _log(sess, moment_id, model, kept, dropped, saved)
    return {"asked": asked, "kept": kept, "dropped": [{"fact": f, "why": w} for f, w in dropped], "saved": saved}


def _log(sess: Session, moment_id: str | None, model: str | None, kept, dropped, saved) -> None:
    """One line for a stretch: each fact the call wrote with its quote, kept or dropped (and why), and whether
    the kept ones were saved (not when the same set was saved or undone before). A log that can't be written
    never fails the stretch: its facts are saved by then."""
    def fact(f, **more):
        return {"text": f.get("text", ""), "who": f.get("who", ""), "status": f.get("status", ""),
                "quote": f.get("quote", ""), **more}
    entry = {"at": memory.now(), "session": sess.session_id, "moment": moment_id or "", "model": model or "",
             "kept": [fact(f) for f in kept], "dropped": [fact(f, why=why) for f, why in dropped],
             "saved": saved is not None}
    try:
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass
