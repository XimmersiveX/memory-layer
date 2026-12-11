"""Exact words from an archived transcript: the `passages` tool (docs/service.md, "Transcripts").

A moment keeps the gist of a session; its transcript keeps everything said. When the gist says "we did
this" and the detail is missing (a number, a quote, how a decision was reached), `passages` reads that
session's transcript and returns the few places that best match a question, with the turns either side.

What is searched is the dialogue only (what the user typed and what Claude wrote back, as transcript.py
reads it), not tool calls or their output. Each turn is split into pieces of PASSAGE_CHUNK_CHARS, every
piece is embedded on the spot and ranked against the query. Nothing is stored: a long session costs a
few seconds per call (measured: 259 turns, 9.5 s), most far less.
"""

import re
from dataclasses import dataclass

import numpy as np

from memory_layer import memory
from memory_layer.config import PASSAGE_CHUNK_CHARS, PASSAGE_MAX, PASSAGE_NEIGHBOR_CHARS, SHORT_ID
from memory_layer.ingest import archived
from memory_layer.transcript import Session, Turn, load

SESSION_ID = re.compile(r"^[0-9a-f-]{6,}$")


@dataclass
class Piece:
    turn: int   # index into Session.turns
    start: int  # where the piece starts in that turn's text...
    end: int    # ...and ends
    text: str


def find_session(con, ref: str) -> tuple[str, str]:
    """(session id, what it is) for a moment or fact id, or a session id (6+ characters). ValueError with
    a plain reason."""
    ref = (ref or "").strip().lower()
    try:
        r = memory.resolve_memory(con, ref, live=False)
    except ValueError:
        found = archived(ref) if SESSION_ID.match(ref) else {}
        if len(found) > 1:
            raise ValueError(f"{ref} matches {len(found)} sessions; use more characters.") from None
        if not found:
            raise
        sid = next(iter(found))
        m = memory.get_moment(con, sid)
        return sid, f"\"{m['title']}\"" if m else "that session"
    what = f"\"{r['title']}\"" if r["kind"] == "moment" else f"the fact \"{memory.gist(r['text'], 80)}\""
    sid = memory.conversation(con, r)
    if not sid or sid.startswith("chat-"):
        why = "is from the old chat tab, which" if sid else "records no session, so it"
        raise ValueError(f"{what[0].upper() + what[1:]} {why} kept no transcript.")
    return sid, what


def pieces(s: Session, size: int = PASSAGE_CHUNK_CHARS) -> list[Piece]:
    """Every turn's text in pieces of about `size` characters, cut at a paragraph or line break when there
    is one in the second half of the piece."""
    out = []
    for i, t in enumerate(s.turns):
        text, pos = t.text, 0
        while pos < len(text):
            end = min(pos + size, len(text))
            if end < len(text):
                cut = max(text.rfind("\n\n", pos, end), text.rfind("\n", pos, end))
                if cut > pos + size // 2:
                    end = cut
            if chunk := text[pos:end].strip():
                out.append(Piece(i, pos, end, chunk))
            pos = end
    return out


def _who(t: Turn) -> str:
    return "User" if t.role == "user" else "Claude"


def _trim(text: str, n: int, *, tail: bool = False) -> str:
    text = text.strip()
    if len(text) <= n:
        return text
    return "…" + text[-n:].lstrip() if tail else text[:n].rstrip() + "…"


def _when(t: Turn) -> str:
    return t.timestamp[:16].replace("T", " ") if t.timestamp else ""


def format_passage(s: Session, p: Piece, score: float, n: int) -> str:
    t, when = s.turns[p.turn], _when(s.turns[p.turn])
    lines = [f"### {n}. turn {p.turn + 1} of {len(s.turns)}{', ' + when if when else ''}, score {score:.2f}"]
    for i, label in ((p.turn - 1, "before"), (p.turn, ""), (p.turn + 1, "after")):
        if not 0 <= i < len(s.turns):
            continue
        u = s.turns[i]
        if label:
            lines.append(f"{_who(u)} ({label}): {_trim(u.text, PASSAGE_NEIGHBOR_CHARS, tail=label == 'before')}")
        else:
            cut_before = "…" if t.text[:p.start].strip() else ""
            cut_after = "…" if t.text[p.end:].strip() else ""
            lines.append(f"{_who(t)}: {cut_before}{p.text}{cut_after}")
    return "\n".join(lines)


def best(s: Session, query: str, limit: int) -> list[tuple[float, Piece]]:
    """The `limit` pieces closest to the query, at most one per turn, best first. A turn shown trimmed as
    another hit's neighbour can still be a hit itself: a short question often ranks first, and the detail
    is further into the long answer after it."""
    ps = pieces(s)
    if not ps:
        return []
    scores = memory.embed_many([p.text for p in ps]) @ memory.embed(query, query=True)
    taken: set[int] = set()
    out = []
    for i in np.argsort(-scores):
        p = ps[i]
        if p.turn in taken:
            continue
        out.append((float(scores[i]), p))
        taken.add(p.turn)
        if len(out) >= limit:
            break
    return out


def passages(con, ref: str, query: str, limit: int = 3) -> str:
    """The tool's reply: the best-matching passages of one session's transcript."""
    if not query.strip():
        return "Give a query: what to look for in that session (e.g. \"the METR numbers\")."
    try:
        sid, what = find_session(con, ref)
    except ValueError as e:
        return str(e)
    path = archived(sid).get(sid)
    if path is None:
        return f"No archived transcript for {what} (session {sid[:SHORT_ID]})."
    s = load(path)
    hits = best(s, query, max(1, min(limit, PASSAGE_MAX)))
    if not hits:
        return f"The transcript of {what} has no dialogue to search."
    when = f"{_when(s.turns[0])} to {_when(s.turns[-1])}" if _when(s.turns[0]) else ""
    head = f"Passages from {what} (session {sid[:SHORT_ID]}, {s.cwd or s.project}{', ' + when if when else ''}), best first:"
    return "\n\n".join([head] + [format_passage(s, p, sc, n) for n, (sc, p) in enumerate(hits, 1)])
