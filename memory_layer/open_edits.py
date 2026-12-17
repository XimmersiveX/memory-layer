"""A stretch's Open-list edits: the stretch call keeps the project's start-here note current.

A stretch that closes with no wrap-up used to leave its project's start-here note as it was: the next session
got the open items in its hand-over, but the next wrap-up then left about 1 in 4 of them out of the note.
So, for a project with a start-here note, the same call that writes the stretch's moment and facts also sees
the note and returns "open_edits": items to add, close or change in its "## Open" section (summarize; one read
of the transcript). This module applies them at once, as one note revision and one change per stretch, logged
and undoable (docs/changes.md, "A stretch's Open-list edits"). On a replay of 20 such stretches, two runs:
11 edits each, 8-9 useful, 1-2 noise, none wrong.

The code, not the model, finds the item: an "old" names a part of one item's text, and the edit touches that
whole item (a bullet or numbered line and its indented continuation lines). An edit that matches no item or
more than one is skipped, and so is everything once MAX_EDITS are made. Every stretch with edits leaves one line in
system/open_edits.jsonl (LOG).
"""

import json
import re

from memory_layer import memory, notes
from memory_layer.config import SYSTEM_DIR

LOG = SYSTEM_DIR / "open_edits.jsonl"
MAX_EDITS = 5  # the call is asked for 0 to 3; more is a runaway answer, not a busier stretch

PROMPT = """
Also "open_edits": changes to this project's start-here note, shown after the transcript as it stands now. A
later session in this project opens with that note, often with no wrap-up between, so its Open list must show
what is open. Edit only the Open list (its "## Open" section), and only for this project's own work that a
later session needs in order to pick it up:
- "add": a new open item this part left (what, waiting on whom, how to check), in the note's own style.
- "close": an item on the list that this part finished or settled, so it should go.
- "change": an item whose next step or state this part changed.
Never: figures or how things stand now (that lives in the thing itself: git, the logs, the code); dated
reminders, other projects or the user's life (memory threads hold those); a retelling of the session; an item
the session already wrote into the note. Usually 0 to 3 edits; none is a fine answer.
"old" copies a unique part of the existing item word for word ("" for add). "new" is the item as it should
read ("" for close). "why": a few words."""

EDIT_ITEM = {"type": "object", "properties": {
    "op": {"type": "string", "enum": ["add", "close", "change"]}, "old": {"type": "string"},
    "new": {"type": "string"}, "why": {"type": "string"}},
    "required": ["op", "old", "new", "why"], "additionalProperties": False}

_ITEM = re.compile(r"^(?:[-*]|(\d+)\.)\s+")


def path_for(project: str) -> str:
    return f"{project}/start-here.md"


def _section(body: str) -> tuple[int, int] | None:
    """(start, end) of the Open section's text, after its heading line, its subsections included; None if the
    note has none. Headings as search reads them (notes._spans: not inside ``` fences, front matter left out)."""
    starts = [0]
    for line in body.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    spans = notes._spans(body)
    i = next((i for i, sp in enumerate(spans) if sp.has_heading and sp.heading.lower() == "open"), None)
    if i is None:
        return None
    nxt = next((sp for sp in spans[i + 1:] if not sp.heading.lower().startswith("open > ")), None)
    line = lambda n: starts[min(n - 1, len(starts) - 1)]  # noqa: E731  a 1-based line number's offset
    return line(spans[i].start + 1), line(nxt.start) if nxt else len(body)


def _items(body: str, start: int, end: int) -> list[tuple[int, int]]:
    """Each top-level item of the section as (start, end) in `body`, end at its last line's newline (excluded)."""
    spans, pos, cur = [], start, None
    for line in body[start:end].splitlines(keepends=True):
        if _ITEM.match(line):
            if cur:
                spans.append(cur)
            cur = [pos, pos + len(line.rstrip("\n"))]
        elif cur and line.strip() and line[0] in " \t":
            cur[1] = pos + len(line.rstrip("\n"))
        elif cur:
            spans.append(cur)
            cur = None
        pos += len(line)
    if cur:
        spans.append(cur)
    return [tuple(s) for s in spans]


def _marker(body: str, spans) -> str:
    """The marker a new item gets: the next number when the list is numbered, else '- '."""
    if spans:
        m = _ITEM.match(body[spans[-1][0]:])
        if m and m.group(1):
            return f"{int(m.group(1)) + 1}. "
    return "- "


def _as_item(text: str, marker: str) -> str:
    return marker + _ITEM.sub("", text.strip(), count=1)


def apply(body: str, edits: list[dict]) -> tuple[str, list[dict], list[dict]]:
    """The note with the edits made, the steps made ({op, was, now}: the whole item before and after, '' for
    none) and the edits skipped (with why). Each edit sees the note as the ones before it left it."""
    made, skipped = [], []
    for e in edits:
        op, old, new = e.get("op"), str(e.get("old") or "").strip(), str(e.get("new") or "").strip()
        sec = _section(body)
        why = ""
        if op not in ("add", "close", "change"):
            why = f"unknown op {op!r}"
        elif (new if op == "add" else old) == "":
            why = "nothing to add" if op == "add" else "no old text"
        elif sec is None:
            why = "no Open section"
        elif len(made) >= MAX_EDITS:
            why = "past the limit"
        if why:
            skipped.append({**e, "skipped": why})
            continue
        spans = _items(body, *sec)
        if op == "add":
            if _ITEM.sub("", new, count=1) in body:
                skipped.append({**e, "skipped": "already in the note"})
                continue
            item = _as_item(new, _marker(body, spans))
            body = _insert(body, sec, spans, item)
            made.append({"op": op, "was": "", "now": item})
            continue
        hits = [s for s in spans if _ITEM.sub("", old, count=1) in body[s[0]:s[1]]]
        if len(hits) != 1:
            skipped.append({**e, "skipped": f"old matches {len(hits)} items"})
            continue
        a, b = hits[0]
        was = body[a:b]
        if op == "close" or not new:  # a change to nothing is a close
            k = spans.index(hits[0])
            cut_end = b + 1 if body[b:b + 1] == "\n" else b
            body = body[:a] + body[cut_end:]
            # where an undo puts it back: after the item that came before it ("" for first)
            made.append({"op": "close", "was": was, "now": "", "after": body[spans[k - 1][0]:spans[k - 1][1]] if k else ""})
        else:
            item = _as_item(new, _ITEM.match(was).group(0))
            if item == was:
                skipped.append({**e, "skipped": "no change"})
                continue
            body = body[:a] + item + body[b:]
            made.append({"op": op, "was": was, "now": item})
    return body, made, skipped


def undo(body: str, step: dict) -> str:
    """The note with one applied step taken back. ValueError if the item it made was changed since."""
    was, now = step["was"], step["now"]
    if now:
        if body.count(now) != 1:
            raise ValueError("the item it wrote was changed since; edit the note by hand (`notes_history` shows it).")
        if was:
            return body.replace(now, was, 1)
        i = body.index(now)
        return body[:i - 1] + body[i + len(now):] if body[i - 1:i] == "\n" else body[:i] + body[i + len(now) + 1:]
    if was in body:
        return body
    sec = _section(body)
    if sec is None:
        raise ValueError("the note has no Open section any more; edit it by hand (`notes_history` shows it).")
    spans = _items(body, *sec)
    after = step.get("after")
    if after == "" and spans:  # it was the first item
        return body[:spans[0][0]] + was + "\n" + body[spans[0][0]:]
    prev = next((s for s in spans if body[s[0]:s[1]] == after), None) if after else None
    return _insert(body, sec, [prev] if prev else spans, was)  # after the item before it, else at the end


def _insert(body: str, sec: tuple[int, int], spans, item: str) -> str:
    """`item` after the last of `spans`, or, in an empty list, after the blank lines under the heading."""
    if spans:
        return body[:spans[-1][1]] + "\n" + item + body[spans[-1][1]:]
    at = sec[0]
    while body[at:at + 1] == "\n" and at < sec[1]:
        at += 1
    return body[:at] + item + "\n" + ("\n" if body[at:at + 1] not in ("", "\n") else "") + body[at:]


def save(con, project: str, edits: list[dict], *, session_id: str, model: str | None, moment_id: str,
         at=None) -> dict:
    """Apply a stretch's edits to its project's start-here note: one revision and one change (`open_edits` in
    `changes`, its undo the steps in reverse) in one transaction, the note embedded before it. Returns what
    happened and logs it; raises, logged, if the note moved meanwhile or can't be embedded."""
    at = at or memory.now()
    path = path_for(project)
    out = {"made": [], "skipped": [], "change": None, "rev": None}
    if not edits:
        return out
    r, made = notes.get(con, path), []
    # A stretch read again (`--force`, or a crash before it was marked read) makes its edits once.
    done = con.execute("SELECT 1 FROM changes c WHERE action='open_edits' AND EXISTS (SELECT 1 FROM json_each(c.undo) "
                       "WHERE json_extract(value, '$.moment')=?)", (moment_id,)).fetchone()
    try:
        if done:
            out["skipped"] = [{**e, "skipped": "already made for this stretch"} for e in edits]
        elif r is None or r["removed"]:
            out["skipped"] = [{**e, "skipped": "no start-here note"} for e in edits]
        else:
            body, made, out["skipped"] = apply(r["body"], edits)
            if made:
                reason = f"open items from a stretch with no wrap-up (session {session_id[:8]})"
                rows = notes.prepare(con, r, body)  # embedded outside the write lock
                with memory._locked(con):
                    note = notes.rewrite(con, path, body, rev=r["rev"], who="claude", model=model,
                                         session_id=session_id, reason=reason, at=at, rows=rows)
                    what = f"{path} rev {note['rev']}: " + "; ".join(
                        f"{s['op']} {(s['now'] or s['was'])[:80]}" for s in made)
                    steps = [{"note_item": path, "moment": moment_id, **s} for s in reversed(made)]
                    out["change"] = memory._log_change(con, at, "", "open_edits", what, reason, model, steps)
                out["made"], out["rev"] = made, note["rev"]
    except Exception as e:
        out["skipped"] += [{**s, "skipped": f"not saved: {type(e).__name__}: {e}"} for s in made]
        raise
    finally:
        _log(at, session_id, moment_id, model, path, out)
    return out


def _log(at, session_id, moment_id, model, path, out) -> None:
    entry = {"at": at, "session": session_id, "moment": moment_id, "model": model or "", "note": path,
             "rev": out["rev"], "change": out["change"], "made": out["made"], "skipped": out["skipped"]}
    try:
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass
