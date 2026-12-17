"""Notes in the store (ADR-001, docs/one-store.md).

A note is a document: a path (`my-project/start-here.md`), a body stored exactly as written, and every
change kept as a revision with who, when and why. A removal is a tombstone: the note is gone from reading
and search, its history stays, and it can be restored. Nothing is deleted.

Notes fade by kind (NOTE_HALF_LIFE) from their last read, edit or search hit, like memories but slower;
a rule never fades. Search runs over sections (`note_chunks`): the body split at headings, long sections
cut at paragraphs, each embedded once and kept until its text changes.

Every change names the revision it was made against (`rev`, from a read). If the note changed since, the
change is refused with the current revision, so two sessions can't overwrite each other.

Notes live in two spaces (docs/spaces-split.md): a source (what was read from outside) in library/, every
other kind in personal/. memory.connect() attaches both and makes each note table a view over the two, so
reads here are plain SQL; every write names its space (`{space}.notes`), taken from the note's row
(`r["space"]`) or, for a new note, from its kind (space_for). A path is unique across both spaces.

The tables are in memory.NOTES_SCHEMA; only this module writes them. Functions that depend on the time take
`at`, like memory.py.
"""

import hashlib
import json
import re
import sqlite3
import uuid
from typing import NamedTuple

import numpy as np

from memory_layer import data_root, memory
from memory_layer.config import USER_NAME, as_user
from memory_layer.config import (NAME_MIN_CHARS, NAMES_IN_QUERY, NOTE_CHUNK_CHARS, NOTE_FIND_LINES, NOTE_FIND_PARTS,
                                  NOTE_HALF_LIFE, NOTE_HALF_LIFE_CAP, NOTE_KINDS, NOTE_PROVENANCE, NOTE_READ_LIMIT,
                                  NOTE_TRUST, PACE_DAYS, RECALL_NOTES,
                                  USE_MIN_SCORE, USES_PER_SEARCH)


class NoteError(ValueError):
    """A note operation refused, with a message written for the caller (Claude) to act on."""


# ---------- paths, titles, kinds ----------

def normalize_path(path: str) -> str:
    """A note path as stored: <project>/<name>.md, forward slashes, ending in .md, no '.' or '..'
    parts. Anything else is refused (a path must never reach outside the notes)."""
    p = (path or "").strip()
    if not p:
        raise NoteError("A note needs a path, e.g. my-project/start-here.md.")
    if "\\" in p:
        raise NoteError(f"Use forward slashes in note paths: {path!r}.")
    if p.startswith("/") or re.match(r"^[A-Za-z]:", p) or p.startswith("~"):
        raise NoteError(f"Note paths are relative, like my-project/start-here.md, not {path!r}.")
    if any(ch in p for ch in "\0\r\n"):
        raise NoteError("A note path can't contain control characters.")
    if p.startswith("./"):
        p = p[2:]
    if any(part in ("", ".", "..") for part in p.split("/")):
        raise NoteError(f"Not a valid note path: {path!r}.")
    if not p.endswith(".md"):
        raise NoteError(f"Note paths end in .md: {path!r}.")
    if any(part.startswith(".") for part in p.split("/")):
        raise NoteError(f"Hidden files and folders (.git, .trash) aren't notes: {path!r}.")
    return p


_DATED = re.compile(r"\d{4}-\d{2}-\d{2}")


def is_note_path(path: str) -> bool:
    """Whether a notes-home path holds a note (normalize_path accepts it)."""
    try:
        normalize_path(path)
        return True
    except NoteError:
        return False


def kind_for(path: str) -> tuple[str, str, str]:
    """(kind, provenance, trust) a note at this path gets unless told otherwise: how-we-work and the wiki's
    index are rules; wiki/sources/ holds what was read (untrusted); the wiki, dated files and research files
    are research; everything else is a note."""
    stem = path.rsplit("/", 1)[-1][:-3]
    if path == "how-we-work.md":
        return "rule", "both", "confirmed"
    if path == "wiki/index.md":
        return "rule", "both", "claude"
    if path.startswith("wiki/sources/"):
        return "source", "source", "untrusted"
    if path.startswith("wiki/") or _DATED.search(stem) or stem == "research" or stem.startswith("research-"):
        return "research", "both", "claude"
    return "note", "both", "claude"


def space_for(kind: str) -> str:
    """The space a note of this kind lives in: someone else's words in the library, ours in personal."""
    return "library" if kind == "source" else "personal"


def title_of(path: str, body: str) -> str:
    """The first '# ' heading outside front matter, else the file name without .md."""
    for line in _without_front_matter(body).splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return path.rsplit("/", 1)[-1][:-3]


def project_of(path: str) -> str | None:
    """The top folder (my-project/start-here.md → my-project); None for a note at the top."""
    return path.split("/", 1)[0] if "/" in path else None


def _check(value, allowed, what):
    if value is None:
        return None
    value = as_user(value)
    if value not in allowed:
        raise NoteError(f"{what} must be one of {', '.join(allowed)}, not {value!r}.")
    return value


def _front_matter_end(body: str) -> int:
    """Where front matter's closing '---' line starts (its newline), or -1 when there is none."""
    return body.find("\n---", 4) if body.startswith("---\n") else -1


def _without_front_matter(body: str) -> str:
    end = _front_matter_end(body)
    return body[end + 4:] if end != -1 else body


# ---------- front matter: what a note says about itself ----------
# The body is the one source of truth: on every write, the columns search needs (aliases, as_of,
# derived_from, pace, for_notes) are read from its front matter, so a hand edit and a notes_edit
# behave the same. Only the shapes the notes use are read: `key: value`, `key: [a, b]`, and `key:` followed
# by `  - item` lines. Anything else is left alone.

_LINK = re.compile(r"\[\[([^\]|#]+)")
_AS_OF_KEYS = ("checked", "researched", "fetched", "read", "updated")  # the first one present is the as-of
_PROP_COLUMNS = ("aliases", "as_of", "derived_from", "pace", "for_notes")


def _unquote(v: str) -> str:
    v = v.strip()
    return v[1:-1] if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'" else v


def front_matter(body: str) -> dict:
    """The front matter's keys: a string, or a list of strings."""
    end = _front_matter_end(body)
    if end == -1:
        return {}
    out, key = {}, None
    for line in body[4:end].splitlines():
        item = re.match(r"^\s+-\s+(.*)$", line) or re.match(r"^-\s+(.*)$", line)
        if item and key is not None and isinstance(out.get(key), list):
            out[key].append(_unquote(item.group(1)))
            continue
        m = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
        if not m:
            key = None
            continue
        key, value = m.group(1), m.group(2).strip()
        if not value:
            out[key] = []
        elif value.startswith("[") and value.endswith("]") and not value.startswith("[["):
            out[key] = [_unquote(x) for x in re.findall(r'"[^"]*"|\'[^\']*\'|[^,]+', value[1:-1]) if x.strip()]
        else:
            out[key] = _unquote(value)
    return out


def _as_list(v) -> list[str]:
    return [x for x in (v if isinstance(v, list) else [v]) if x] if v else []


def _links(v) -> list[str]:
    """The targets of [[...]] links in a front matter value, as written (no .md)."""
    return [m.strip() for x in _as_list(v) for m in _LINK.findall(x)]


def props(body: str) -> dict:
    """The column values a body's front matter gives (None where it gives none). An unknown pace is None."""
    fm = front_matter(body)
    as_of = next((str(fm[k])[:10] for k in _AS_OF_KEYS if isinstance(fm.get(k), str)
                  and re.match(r"\d{4}-\d{2}-\d{2}", fm[k])), None)
    pace = fm.get("pace") if fm.get("pace") in PACE_DAYS else None
    return {"aliases": _as_list(fm.get("aliases")) or None, "as_of": as_of,
            "derived_from": _links(fm.get("sources")) or None, "pace": pace,
            "for_notes": _links(fm.get("for")) or None}


def bad_pace(body: str) -> str | None:
    """A `pace:` that isn't one of PACE_DAYS, to say so to whoever wrote it."""
    p = front_matter(body).get("pace")
    return p if p and p not in PACE_DAYS else None


# A start-here note holds what stays true and a short Open list; status lives in the thing itself (docs/sorting.md,
# "The start-here note"; measured: 6 of 13 were over 80 lines, mostly finished work told in status words).
START_HERE_MAX_LINES = 80
STATUS_WORDS = re.compile(r"\b(LIVE|[Pp]ushed|[Ss]hipped|[Dd]eployed|[Mm]erged|[Cc]ommitted)\b")
STATUS_WORDS_ALLOWED = 3  # a gotcha may say "never pushed"; more than this is a status log


def start_here_problems(path: str, body: str) -> list[str]:
    """What a `start-here.md` has that belongs elsewhere: said back by notes_edit, never refused."""
    if not path.endswith("/start-here.md"):
        return []
    out, lines = [], body.count("\n") + 1
    if lines > START_HERE_MAX_LINES:
        out.append(f"it is {lines} lines, over {START_HERE_MAX_LINES}")
    status = [m.group(0) for m in STATUS_WORDS.finditer(body)]
    if len(status) > STATUS_WORDS_ALLOWED:
        out.append(f"it has {len(status)} status words ({', '.join(sorted(set(status)))})")
    return out


START_HERE_HINT = ("A start-here note keeps what stays true (what the project is, how to run it, gotchas, what's settled) "
                 "and a short Open list (one line each: what, waiting on whom, how to check). Finished work goes "
                 "to history.md; how things stand lives in the thing itself (git log, the live site, the logs).")


def _prop_values(body: str) -> tuple:
    """props() as the stored values, in _PROP_COLUMNS order (lists as JSON)."""
    p = props(body)
    return tuple(json.dumps(p[c], ensure_ascii=False) if isinstance(p[c], list) else p[c] for c in _PROP_COLUMNS)


# ---------- sections for search ----------

_HEADING = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")


class Span(NamedTuple):
    """A heading section before any cut."""
    heading: str        # the heading path, e.g. "Design > Tables"; '' for text before the first heading
    start: int          # the line it starts on, counted from 1 like read()
    lines: list[str]
    has_heading: bool   # lines[0] is its heading (not so only for text before the first heading)


class Piece(NamedTuple):
    """One part search embeds: its text as sections() gives it, and the note lines it came from."""
    text: str
    first: int
    last: int


def _spans(body: str) -> list[Span]:
    """Each heading section, in order. Headings inside ``` fences don't count; front matter is left out."""
    text = _without_front_matter(body)
    start = len(body[:len(body) - len(text)].splitlines()) or 1  # counted as read() counts
    out, stack, lines, heading, has_heading = [], [], [], "", False
    fence = False
    for n, line in enumerate(text.splitlines(), start=start):
        if line.lstrip().startswith("```"):
            fence = not fence
        m = None if fence else _HEADING.match(line)
        if m:
            out.append(Span(heading, start, lines, has_heading))
            level, name = len(m.group(1)), m.group(2)
            stack = [s for s in stack if s[0] < level] + [(level, name)]
            heading = " > ".join(s[1] for s in stack if s[0] > 1) or (stack[-1][1] if stack else "")
            start, lines, has_heading = n, [line], True
        else:
            lines.append(line)
    out.append(Span(heading, start, lines, has_heading))
    return out


def _span_pieces(span: Span) -> list[Piece]:
    """A span's pieces: its text stripped, and when longer than NOTE_CHUNK_CHARS cut at blank lines (a single
    paragraph longer than that at line ends). None when it holds nothing but its heading."""
    if not any(line.strip() for line in span.lines[span.has_heading:]):
        return []
    filled = [i for i, line in enumerate(span.lines) if line.strip()]
    lines = list(span.lines)
    lines[filled[0]] = lines[filled[0]].lstrip()
    lines[filled[-1]] = lines[filled[-1]].rstrip()
    whole = Piece("\n".join(lines[filled[0]:filled[-1] + 1]), span.start + filled[0], span.start + filled[-1])
    if len(whole.text) <= NOTE_CHUNK_CHARS:
        return [whole]
    paras = []  # runs of non-blank lines: (first, last) index
    for i in filled:
        if paras and paras[-1][1] == i - 1:
            paras[-1][1] = i
        else:
            paras.append([i, i])
    return _cut([Piece("\n".join(lines[a:b + 1]), span.start + a, span.start + b) for a, b in paras])


def sections(body: str) -> list[tuple[str, str]]:
    """(heading path, text) for each section, in order (_spans, _span_pieces). Text before the first heading
    has heading ''. Sections with nothing but their heading are left out."""
    return [(span.heading, p.text) for span in _spans(body) for p in _span_pieces(span)]


def _cut(paras: list[Piece]) -> list[Piece]:
    """Paragraphs joined by a blank line into pieces of at most NOTE_CHUNK_CHARS."""
    pieces, cur = [], None
    for para in paras:
        for part in ([para] if len(para.text) <= NOTE_CHUNK_CHARS else _cut_lines(para)):
            if cur and len(cur.text) + 2 + len(part.text) > NOTE_CHUNK_CHARS:
                pieces.append(cur)
                cur = part
            else:
                cur = Piece(f"{cur.text}\n\n{part.text}", cur.first, part.last) if cur else part
    if cur:
        pieces.append(cur)
    return pieces


def _cut_lines(para: Piece) -> list[Piece]:
    """A paragraph too long for one piece, cut at line ends; a line too long on its own, cut plainly (its
    slices share the line)."""
    pieces, cur = [], None
    for n, line in enumerate(para.text.split("\n"), start=para.first):
        while len(line) > NOTE_CHUNK_CHARS:
            if cur and cur.text:
                pieces.append(cur)
            cur = None
            pieces.append(Piece(line[:NOTE_CHUNK_CHARS], n, n))
            line = line[NOTE_CHUNK_CHARS:]
        if cur and cur.text and len(cur.text) + 1 + len(line) > NOTE_CHUNK_CHARS:
            pieces.append(cur)
            cur = Piece(line, n, n)
        else:
            cur = Piece(f"{cur.text}\n{line}", cur.first, n) if cur and cur.text else Piece(line, n, n)
    if cur and cur.text:
        pieces.append(cur)
    return pieces


def _embed_text(title: str, heading: str, text: str) -> str:
    return f"{title} > {heading}\n{text}" if heading else f"{title}\n{text}"


def _chunk_hash(title: str, heading: str, text: str) -> str:
    """What note_chunks keys a section's embedding by: an unchanged section keeps it."""
    return hashlib.sha1(_embed_text(title, heading, text).encode("utf-8")).hexdigest()


def _prepare_chunks(con, note_id: str | None, title: str, body: str, embed_many=None) -> list[tuple]:
    """(seq, heading, text, hash, embedding blob) for the body's sections. A section whose embedded text is
    unchanged keeps its stored embedding; only new or changed ones are embedded. Runs outside any write lock
    (embedding is the slow part)."""
    embed_many = embed_many or memory.embed_many
    secs = sections(body)
    texts = [_embed_text(title, h, t) for h, t in secs]
    hashes = [_chunk_hash(title, h, t) for h, t in secs]
    kept = {}
    if note_id:
        kept = {r["hash"]: r["embedding"] for r in
                con.execute("SELECT hash, embedding FROM note_chunks WHERE note_id=?", (note_id,))}
    need = [i for i, h in enumerate(hashes) if h not in kept]
    vecs = embed_many([texts[i] for i in need]) if need else np.zeros((0, 0), dtype=np.float32)
    fresh = {hashes[i]: memory._blob(vecs[j]) for j, i in enumerate(need)}
    return [(seq, h, t, hashes[seq], kept.get(hashes[seq]) or fresh[hashes[seq]])
            for seq, (h, t) in enumerate(secs)]


def _store_chunks(con, space: str, note_id: str, rows: list[tuple]) -> None:
    con.execute(f"DELETE FROM {space}.note_chunks WHERE note_id=?", (note_id,))
    con.executemany(f"INSERT INTO {space}.note_chunks (note_id, seq, heading, text, hash, embedding) "
                    "VALUES (?,?,?,?,?,?)",
                    [(note_id, *r) for r in rows])


# ---------- reading the table ----------

def get(con, path: str):
    """The note at this path, removed or not; None if there never was one."""
    return con.execute("SELECT * FROM notes WHERE path=?", (normalize_path(path),)).fetchone()


def _live(con, path: str):
    r = get(con, path)
    if r is None:
        raise NoteError(f"No note at {normalize_path(path)}. notes_read on a folder (e.g. 'wiki/') lists what is there.")
    if r["removed"]:
        raise NoteError(f"{r['path']} was removed on {r['removed'][:10]} ({r['removed_reason']}). "
                        f"notes_history can restore it.")
    return r


def _require_rev(r, rev) -> None:
    if rev is None or rev == "":
        raise NoteError(f"Pass the rev you read ({r['path']} is at rev {r['rev']}): read the note first.")
    if int(rev) != r["rev"]:
        raise NoteError(f"{r['path']} changed since you read it (you read rev {rev}, it is at rev {r['rev']}). "
                        f"Read it again and redo the change.")


# ---------- strength ----------

def _boost(r, at) -> tuple[float, float | None]:
    """Strength and half-life after one use: memory._boosted with the notes' own cap."""
    return memory._boosted(r, at, cap=NOTE_HALF_LIFE_CAP)


def use(con, note_id: str, how: str, at=None, score=None, query=None) -> None:
    """Count a read or a search hit as a use (an edit counts inside _change)."""
    at = at or memory.now()
    with memory._locked(con):
        r = con.execute("SELECT * FROM notes WHERE id=?", (note_id,)).fetchone()
        if r is None:
            return
        s, half_life = _boost(r, at)
        space = r["space"]
        con.execute(f"UPDATE {space}.notes SET strength=?, half_life=?, last_used=? WHERE id=?",
                    (s, half_life, at, note_id))
        con.execute(f"INSERT INTO {space}.note_uses (note_id, at, how, score, query) VALUES (?,?,?,?,?)",
                    (note_id, at, how, score, query))


# ---------- changing notes ----------

def create(con, path: str, body: str, *, kind=None, who=None, model=None, session_id=None, reason="",
           provenance=None, trust=None, project=None, at=None, embed_many=None):
    """A new note at rev 1. Kind, provenance and trust default from the path (kind_for: a wiki source is an
    untrusted source wherever it comes from). A path with a live note is refused; a removed note at the path
    comes back with this body, and these settings, as its next revision."""
    path = normalize_path(path)
    d_kind, d_prov, d_trust = kind_for(path)
    meta = {"kind": _check(kind or d_kind, NOTE_KINDS, "kind"),
            "provenance": _check(provenance or d_prov, NOTE_PROVENANCE, "provenance"),
            "trust": _check(trust or d_trust, NOTE_TRUST, "trust")}
    at = at or memory.now()
    old = get(con, path)
    if old is not None and not old["removed"]:
        raise NoteError(f"{path} already exists (rev {old['rev']}). Read it and edit it instead.")
    if old is not None:  # a removed note brought back: an ordinary change on top of its history
        return _change(con, old, body, expect_rev=old["rev"], action="create", who=who, model=model,
                       session_id=session_id, reason=reason or "created again", at=at, revive=True, meta=meta,
                       embed_many=embed_many)
    rows = _prepare_chunks(con, None, title_of(path, body), body, embed_many)
    with memory._locked(con):
        if get(con, path) is not None:
            raise NoteError(f"{path} was just created by someone else. Read it and edit it instead.")
        _insert(con, path, [{"body": body, "at": at, "action": "create", "who": who, "model": model,
                             "session_id": session_id, "reason": reason}], rows, project=project, **meta)
    return get(con, path)


def _insert(con, path, revisions, rows, *, kind, provenance, trust, project=None) -> None:
    """The one INSERT of a new note (create and load_history), its revisions and its search sections; the
    columns its front matter fills (props) come from the last body. Runs inside the caller's write lock."""
    first, last = revisions[0], revisions[-1]
    removed = last["action"] == "remove"
    nid = uuid.uuid4().hex
    space = space_for(kind)
    con.execute(f"INSERT INTO {space}.notes (id, path, kind, title, body, rev, project, provenance, trust, "
                f"{', '.join(_PROP_COLUMNS)}, strength, last_used, half_life, created, updated, removed, removed_reason) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,1.0,?,?,?,?,?,?)",
                (nid, path, kind, title_of(path, last["body"]), last["body"], len(revisions),
                 project if project is not None else project_of(path), provenance, trust,
                 *_prop_values(last["body"]), last["at"],
                 NOTE_HALF_LIFE[kind], first["at"], last["at"],
                 last["at"] if removed else None, last.get("reason") if removed else None))
    for i, v in enumerate(revisions, 1):
        _revision(con, space, nid, i, v["body"], v["action"], v.get("who"), v.get("model"), v.get("session_id"), v["at"],
                  v.get("reason"), v.get("git_commit"))
    _store_chunks(con, space, nid, rows)


def edit(con, path: str, old: str, new: str, *, rev, replace_all=False, who=None, model=None, session_id=None,
         reason="", at=None, embed_many=None):
    """Replace `old` with `new` exactly, like Claude Code's Edit: `old` must appear once unless replace_all.
    Returns (note, how many replaced)."""
    r = _live(con, path)
    _require_rev(r, rev)
    if not old:
        raise NoteError("old is empty: say which text to replace (or pass body to rewrite the whole note).")
    if old == new:
        raise NoteError("old and new are the same: nothing to change.")
    count = r["body"].count(old)
    if count == 0:
        raise NoteError(f"The text to replace isn't in {r['path']} (rev {r['rev']}). Read it again: the match must be "
                        f"exact, spaces and line breaks included.")
    if count > 1 and not replace_all:
        raise NoteError(f"The text to replace appears {count} times in {r['path']}. Give more of the "
                        f"surrounding text so it matches once, or set replace_all.")
    body = r["body"].replace(old, new) if replace_all else r["body"].replace(old, new, 1)
    note = _change(con, r, body, expect_rev=int(rev), action="edit", who=who, model=model, session_id=session_id,
                   reason=reason, at=at, embed_many=embed_many)
    return note, count if replace_all else 1


def rewrite(con, path: str, body: str, *, rev, who=None, model=None, session_id=None, reason="", at=None,
            embed_many=None, rows=None):
    """Replace the whole body (a start-here note rewritten, say). rows: its sections already embedded
    (prepare), so a caller holding the write lock doesn't embed under it."""
    r = _live(con, path)
    _require_rev(r, rev)
    if body == r["body"]:
        raise NoteError(f"{r['path']} already says exactly that: nothing to change.")
    return _change(con, r, body, expect_rev=int(rev), action="edit", who=who, model=model, session_id=session_id,
                   reason=reason, at=at, embed_many=embed_many, rows=rows)


def prepare(con, r, body: str, embed_many=None) -> list[tuple]:
    """Note `r`'s sections for `body`, embedded (only the changed ones): for rewrite(rows=) under a lock."""
    return _prepare_chunks(con, r["id"], title_of(r["path"], body), body, embed_many)


def remove(con, path: str, *, rev, reason: str, who=None, model=None, session_id=None, at=None):
    """A tombstone: gone from reading and search, its history kept, restorable. A reason is required."""
    r = _live(con, path)
    _require_rev(r, rev)
    if not (reason or "").strip():
        raise NoteError("Say why the note is being removed (reason): the history keeps it.")
    return _change(con, r, r["body"], expect_rev=int(rev), action="remove", who=who, model=model,
                   session_id=session_id, reason=reason, at=at, removing=True)


def restore(con, path: str, to_rev: int, *, rev, who=None, model=None, session_id=None, reason="", at=None,
            embed_many=None):
    """Bring back the text of an earlier revision as a new revision (a removed note comes back too)."""
    r = get(con, path)
    if r is None:
        raise NoteError(f"No note at {normalize_path(path)}.")
    _require_rev(r, rev)
    old = con.execute("SELECT body FROM note_revisions WHERE note_id=? AND rev=?", (r["id"], int(to_rev))).fetchone()
    if old is None:
        raise NoteError(f"{r['path']} has no rev {to_rev} (it has 1 to {r['rev']}).")
    return _change(con, r, old["body"], expect_rev=int(rev), action="restore", who=who, model=model,
                   session_id=session_id, reason=reason or f"restored rev {to_rev}", at=at, revive=True,
                   embed_many=embed_many)


def hand_edit(con, path: str, body: str, *, reason: str, at=None, embed_many=None):
    """A change someone made outside the note tools (note_files.adopt), kept as a revision on top of
    whatever the note is now: the file is what the person last saw, so nothing is checked against a rev."""
    r = _live(con, path)
    return _change(con, r, body, expect_rev=r["rev"], action="hand_edit", who=None, model=None, session_id=None,
                   reason=reason, at=at, embed_many=embed_many)


def restore_text(con, path: str, body: str, *, reason: str, at=None, embed_many=None):
    """A removed note brought back with this text (a file of it left in a notes folder, note_files.adopt)."""
    r = get(con, path)
    if r is None:
        raise NoteError(f"No note at {normalize_path(path)}.")
    return _change(con, r, body, expect_rev=r["rev"], action="restore", who=None, model=None, session_id=None,
                   reason=reason, at=at, revive=True, embed_many=embed_many)


def _change(con, r, body: str, *, expect_rev: int, action: str, who, model, session_id, reason, at,
            removing=False, revive=False, meta=None, embed_many=None, rows=None):
    """One new revision on top of `r`, checked against expect_rev under the write lock. Embeddings are made
    first, outside the lock; if the note moved meanwhile, the change is refused like a stale read."""
    at = at or memory.now()
    title = title_of(r["path"], body)
    rows = None if removing else rows if rows is not None else _prepare_chunks(con, r["id"], title, body, embed_many)
    with memory._locked(con):
        cur = con.execute("SELECT * FROM notes WHERE id=?", (r["id"],)).fetchone()
        if cur["rev"] != expect_rev:
            raise NoteError(f"{cur['path']} changed while this change was being made (now rev {cur['rev']}). "
                            f"Read it again and redo the change.")
        if cur["removed"] and not revive:
            raise NoteError(f"{cur['path']} was removed meanwhile ({cur['removed_reason']}).")
        space = cur["space"]
        if meta and space_for(meta["kind"]) != space:
            raise NoteError(f"{cur['path']} is a {cur['kind']} in {space}/; a {meta['kind']} lives in "
                            f"{space_for(meta['kind'])}/. Create it at another path instead.")
        rev = cur["rev"] + 1
        s, half_life = _boost(cur, at)
        if meta and meta["kind"] != cur["kind"]:  # a revived note of another kind fades as that kind
            half_life = NOTE_HALF_LIFE[meta["kind"]]
        meta = meta or {k: cur[k] for k in ("kind", "provenance", "trust")}
        con.execute(f"UPDATE {space}.notes SET body=?, title=?, rev=?, updated=?, strength=?, half_life=?, last_used=?, "
                    "removed=?, removed_reason=?, kind=?, provenance=?, trust=?, "
                    + ", ".join(f"{c}=?" for c in _PROP_COLUMNS) + " WHERE id=?",
                    (body, title, rev, at, s, half_life, at, at if removing else None,
                     reason if removing else None, meta["kind"], meta["provenance"], meta["trust"],
                     *_prop_values(body), cur["id"]))
        _revision(con, space, cur["id"], rev, body, action, who, model, session_id, at, reason)
        if removing:
            con.execute(f"DELETE FROM {space}.note_chunks WHERE note_id=?", (cur["id"],))
        else:
            _store_chunks(con, space, cur["id"], rows)
        con.execute(f"INSERT INTO {space}.note_uses (note_id, at, how) VALUES (?,?,?)", (cur["id"], at, "edit"))
    return con.execute("SELECT * FROM notes WHERE id=?", (r["id"],)).fetchone()


def _revision(con, space, note_id, rev, body, action, who, model, session_id, at, reason, git_commit=None):
    con.execute(f"INSERT INTO {space}.note_revisions (note_id, rev, body, action, who, model, session_id, at, reason, "
                "git_commit) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (note_id, rev, body, action, who, model, session_id, at, reason or None, git_commit))


def load_history(con, path: str, revisions: list[dict], *, kind: str, provenance=None, trust=None, project=None,
                 embed_many=None) -> sqlite3.Row:
    """A note with its whole history at once, for the importer: each revision a dict with body, at, action
    (import / remove), reason and git_commit, oldest first. Only the last body is embedded. One transaction."""
    path = normalize_path(path)
    _check(kind, NOTE_KINDS, "kind")
    if not revisions:
        raise NoteError(f"No revisions for {path}.")
    if get(con, path) is not None:
        raise NoteError(f"{path} is already in the store.")
    last = revisions[-1]
    rows = [] if last["action"] == "remove" else _prepare_chunks(con, None, title_of(path, last["body"]),
                                                                 last["body"], embed_many)
    with memory._locked(con):
        _insert(con, path, revisions, rows, kind=kind, provenance=provenance, trust=trust, project=project)
    return get(con, path)


def fill_props(con) -> int:
    """Set the front matter columns of every note from its current body, without a revision (the body doesn't
    change): once, for notes written before the columns were read. Returns how many
    rows changed."""
    changed = 0
    with memory._locked(con):
        for r in con.execute("SELECT space, id, body, " + ", ".join(_PROP_COLUMNS) + " FROM notes").fetchall():
            values = _prop_values(r["body"])
            if values != tuple(r[c] for c in _PROP_COLUMNS):
                con.execute(f"UPDATE {r['space']}.notes SET " + ", ".join(f"{c}=?" for c in _PROP_COLUMNS)
                            + " WHERE id=?", (*values, r["id"]))
                changed += 1
    return changed


# ---------- reading ----------

def read(con, path: str, *, offset=0, limit=None, at=None) -> dict:
    """The note's lines with numbers (from 1, like Claude Code's Read), and what a caller needs to change it.
    Counts as a use. A removed note raises, saying when and why."""
    r = _live(con, path)
    lines = r["body"].splitlines()
    offset = max(0, int(offset or 0))
    limit = int(limit) if limit else NOTE_READ_LIMIT
    last = min(len(lines), offset + limit)
    use(con, r["id"], "read", at=at)
    return {"note": r, "text": _numbered(lines, offset + 1, last), "lines": len(lines), "first": offset + 1,
            "last": max(last, offset)}


def _numbered(lines: list[str], first: int, last: int) -> str:
    """Lines first to last (from 1) numbered like Claude Code's Read."""
    width = len(str(last))
    return "\n".join(f"{str(n).rjust(width)}\t{lines[n - 1]}" for n in range(first, last + 1))


# How a part matched a query, best first, and how notes_read says it.
MATCHES = {"words": "has the words", "all words": "has all the words", "meaning": "by meaning"}


def _holds(phrase: str, text: str) -> bool:
    """phrase is in text as whole words."""
    return re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", text) is not None


def find(con, path: str, query: str, *, limit=NOTE_FIND_PARTS, at=None) -> dict:
    """The parts of one note that match a query, best first, and the note's outline, with line numbers like
    read(). The parts are the ones search embeds (_span_pieces). A part holding the query as written comes
    first, then one holding all its words, then the rest by meaning from the stored vectors; the query is
    embedded only when the words leave room. Counts as a read.
    Each part: {heading, first, last, text, how, score}; outline: [(line, heading line)]; words_only: the
    embedder was down."""
    r = _live(con, path)
    lines = r["body"].splitlines()
    spans = _spans(r["body"])
    q = query.strip().lower()
    words = re.findall(r"\w+", q)
    found = []
    for span in spans:
        for p in _span_pieces(span):
            text = p.text.lower()
            how = "words" if _holds(q, text) else "all words" if words and all(_holds(w, text) for w in words) \
                else "meaning"
            found.append({"heading": span.heading, "first": p.first, "last": p.last, "how": how, "score": 0.0,
                          "piece": p.text})
    v, down = None, False
    if sum(f["how"] != "meaning" for f in found) < limit:
        try:
            v = memory.embed(query, query=True)
        except Exception as e:
            if not memory.is_ollama_down(e):
                raise
            down = True
    if v is not None:
        stored = {c["hash"]: c["embedding"] for c in
                  con.execute("SELECT hash, embedding FROM note_chunks WHERE note_id=?", (r["id"],))}
        for f in found:
            blob = stored.get(_chunk_hash(r["title"], f["heading"], f["piece"]))
            f["score"] = float(np.frombuffer(blob, dtype=np.float32) @ v) if blob else 0.0
    rank = list(MATCHES)
    found = sorted((f for f in found if f["how"] != "meaning" or f["score"] > 0),  # no vector: no ranking
                   key=lambda f: (rank.index(f["how"]), -f["score"]))
    parts = []
    for f in found:
        if len(parts) >= limit:
            break
        if any(f["first"] <= c["last"] and c["first"] <= f["last"] for c in parts):
            continue  # slices of one very long line share it
        last = min(f["last"], f["first"] + NOTE_FIND_LINES - 1)
        f["text"] = _numbered(lines, f["first"], last)
        if last < f["last"]:
            f["text"] += f"\n... this part goes on to line {f['last']}."
        del f["piece"]
        parts.append(f)
    use(con, r["id"], "read", at=at, query=query)
    return {"note": r, "lines": len(lines), "outline": [(s.start, s.lines[0]) for s in spans if s.has_heading],
            "parts": parts, "words_only": down}


def history(con, path: str) -> list[sqlite3.Row]:
    """Every revision, newest first (without bodies)."""
    r = get(con, path)
    if r is None:
        raise NoteError(f"No note at {normalize_path(path)}.")
    return con.execute("SELECT rev, action, who, model, session_id, at, reason, git_commit, length(body) AS chars "
                       "FROM note_revisions WHERE note_id=? ORDER BY rev DESC", (r["id"],)).fetchall()


def _filters(prefix="", project="", kind="", spaces=None):
    where, args = ["removed IS NULL"], []
    if spaces is not None:
        where.append(f"space IN ({','.join('?' * len(spaces))})" if spaces else "0")
        args.extend(spaces)
    if prefix:
        where.append("path LIKE ? ESCAPE '\\'")
        args.append(prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    if project:
        where.append("project=?")
        args.append(project)
    if kind:
        _check(kind, NOTE_KINDS, "kind")
        where.append("kind=?")
        args.append(kind)
    return " AND ".join(where), args


def listing(con, *, prefix="", project="", kind="", limit=200) -> list[sqlite3.Row]:
    """Live notes by path (warm and cold alike: a listing shouldn't depend on strength). No uses counted."""
    where, args = _filters(prefix, project, kind)
    return con.execute(f"SELECT * FROM notes WHERE {where} ORDER BY path LIMIT ?", (*args, limit)).fetchall()


# Every column but the body: what search needs to weigh and show a note (bodies can be tens of KB each).
_LIGHT = ("space, id, path, kind, title, rev, project, scope, aliases, provenance, trust, derived_from, as_of, pace, "
          "for_notes, strength, last_used, half_life, created, updated, removed, removed_reason")


def _aliases(r) -> list[str]:
    return [a.lower() for a in json.loads(r["aliases"] or "[]")]


def _names(r) -> set[str]:
    return {r["title"].lower(), r["path"].lower(), r["path"].rsplit("/", 1)[-1][:-3].lower(), *_aliases(r)}


def _query_names(r) -> set[str]:
    """The names that, found inside a longer query, put this note first: a research page's title and any
    note's aliases. Not file names or other titles ("start here", "ideas")."""
    names = set(_aliases(r))
    if r["kind"] == "research":
        names.add(r["title"].lower())
    return {n for n in names if len(n) >= NAME_MIN_CHARS}


def _named_in(q: str, notes: dict) -> list:
    """Notes whose _query_names appear in q as whole words, longest name first, at most NAMES_IN_QUERY."""
    found = []
    for r in notes.values():
        hit = [n for n in _query_names(r) if _holds(n, q)]
        if hit:
            found.append((max(map(len, hit)), r))
    found.sort(key=lambda x: -x[0])
    return [r for _, r in found[:NAMES_IN_QUERY]]


def search(con, query: str, *, project="", kind="", spaces=None, limit=8, jog=False, at=None,
           vector=None, count_uses=True, how="recall") -> list[dict]:
    """Notes for a query, best first: a note whose title, file name, path or alias equals the query comes
    first (score 1.0, exact=True); so does a research title or alias found inside the query as whole words
    (_named_in); then sections by meaning, the best section per note. Warm notes only, or cold ones with jog.
    spaces: the spaces to search (None: all). Each hit: {score, note, heading, text, exact}. The top
    USES_PER_SEARCH hits at USE_MIN_SCORE or more count as a use."""
    at = at or memory.now()
    where, args = _filters(project=project, kind=kind, spaces=spaces)
    notes = {r["id"]: r for r in con.execute(f"SELECT {_LIGHT} FROM notes WHERE {where}", args)
             if memory.is_cold(r, at) == jog}
    if not notes:
        return []
    q = (query or "").strip().lower()
    hits = [{"score": 1.0, "note": r, "heading": "", "text": "", "exact": True}
            for r in notes.values() if q and q in _names(r)]
    exact_ids = {h["note"]["id"] for h in hits}
    for r in _named_in(q, notes) if q else []:
        if r["id"] not in exact_ids:
            hits.append({"score": 1.0, "note": r, "heading": "", "text": "", "exact": True})
            exact_ids.add(r["id"])
    marks = ",".join("?" * len(notes))
    chunks = con.execute(f"SELECT note_id, heading, text, embedding FROM note_chunks WHERE note_id IN ({marks})",
                         list(notes)).fetchall()
    if chunks:
        v = vector if vector is not None else memory.embed(query, query=True)
        best = {}
        for score, c in memory._rank(chunks, v, len(chunks)):
            if c["note_id"] in best or c["note_id"] in exact_ids:
                continue
            best[c["note_id"]] = {"score": score, "note": notes[c["note_id"]], "heading": c["heading"],
                                  "text": c["text"], "exact": False}
            if len(best) >= limit:
                break
        hits += sorted(best.values(), key=lambda h: -h["score"])
    hits = hits[:limit]
    if count_uses:
        for h in hits[:USES_PER_SEARCH]:
            if h["score"] >= USE_MIN_SCORE:
                use(con, h["note"]["id"], how, at=at, score=h["score"], query=query)
    return hits


# ---------- recall's notes: the search order ----------

def default_spaces() -> list[str]:
    """The note spaces recall searches unless asked: spaces.toml's searched_by_default (the library isn't)."""
    return [s for s in memory.NOTE_SPACES if data_root.searched_by_default(s, memory.DATA_DIR)]


def _link_names(r) -> set[str]:
    """What a [[link]] to this note may say: its title, file name, or path without .md (whole or from a
    folder down, so [[sources/X]] finds wiki/sources/X.md)."""
    stem = r["path"][:-3].lower()
    parts = stem.split("/")
    return {r["title"].lower(), *("/".join(parts[i:]) for i in range(len(parts)))}


def _links_to(targets_json, r) -> bool:
    names = _link_names(r)
    return any(t.lower() in names for t in json.loads(targets_json or "[]"))


def _cites(page, src) -> bool:
    """A research page and a source are linked: the page's `sources:` names the source, or the source's `for:`
    names the page."""
    return _links_to(page["derived_from"], src) or _links_to(src["for_notes"], page)


def _live_of_kind(con, kind: str) -> list[sqlite3.Row]:
    return con.execute(f"SELECT {_LIGHT} FROM notes WHERE kind=? AND removed IS NULL ORDER BY path", (kind,)).fetchall()


def sources_of(con, r, sources=None) -> list[sqlite3.Row]:
    """The library sources a research page was built from (_cites). Light rows (no body), by title. sources: the
    live sources, when the caller already has them."""
    if r["kind"] != "research":
        return []
    return sorted((s for s in (sources if sources is not None else _live_of_kind(con, "source")) if _cites(r, s)),
                  key=lambda s: s["title"].lower())


def is_cited(con, src) -> bool:
    """Whether any research page reaches this source: nothing in the library should be unreachable."""
    return any(_cites(p, src) for p in _live_of_kind(con, "research"))


def uncited_sources(con) -> list[sqlite3.Row]:
    """Sources no research page reaches."""
    pages = _live_of_kind(con, "research")
    return [s for s in _live_of_kind(con, "source") if not any(_cites(p, s) for p in pages)]


def for_recall(con, query: str, *, vector=None, jog=False, memory_found=True, library=False, project="", kind="",
               limit=RECALL_NOTES, at=None, count_uses=True) -> list[dict]:
    """The notes recall shows: an exact or in-query name, or a section at USE_MIN_SCORE or more, from the spaces
    searched by default (the library too with library=True). When nothing was found, in memory
    (memory_found=False) or these notes, the other spaces are searched and their hits marked fallback=True. A
    research hit carries its library sources (hit["sources"])."""
    # A kind lives in one space (a source in the library), so asking for a kind is asking for its space.
    spaces = [space_for(kind)] if kind else list(memory.NOTE_SPACES) if library else default_spaces()

    def find(sp):
        return [h for h in search(con, query, spaces=sp, project=project, kind=kind, limit=limit, jog=jog, at=at,
                                  vector=vector, count_uses=count_uses, how="recall")
                if h["exact"] or h["score"] >= USE_MIN_SCORE]

    hits = find(spaces)
    rest = [s for s in memory.NOTE_SPACES if s not in spaces]
    if not hits and not memory_found and rest:
        hits = [dict(h, fallback=True) for h in find(rest)]
    if any(h["note"]["kind"] == "research" for h in hits):
        sources = _live_of_kind(con, "source")
        for h in hits:
            h["sources"] = sources_of(con, h["note"], sources)
    return hits


# ---------- how notes are shown ----------

def age(r, at=None) -> str:
    """'as of 2026-11-28' and, for a page with a pace, how old that is against it: Claude's cue to check for
    newer before relying on a fast-moving page."""
    if not r["as_of"]:
        return ""
    out = f"as of {r['as_of']}"
    if r["pace"]:
        try:
            days = int(memory.days_between(r["as_of"] + "T00:00:00", at or memory.now()))
        except ValueError:
            return out
        if days < 0:
            return out + f", {r['pace']}, a date in the future"
        out += f", {r['pace']}, {days} day{'' if days == 1 else 's'} old"
        if days > PACE_DAYS[r["pace"]]:
            out += ": past its pace, check for newer before relying on it"
    return out


def label(r, at=None) -> str:
    """kind, trust, last change, as-of and pace: what a reader needs to weigh a note (trust shown on every
    read, ADR-001)."""
    parts = [r["kind"]]
    if r["trust"]:
        parts.append({"confirmed": f"confirmed by {USER_NAME}", "claude": "written by Claude",
                      "untrusted": "from outside, untrusted"}[r["trust"]])
    parts.append(f"rev {r['rev']}, {r['updated'][:10]}")
    if a := age(r, at):
        parts.append(a)
    return ", ".join(parts)


def hit_line(h: dict, snippet=200, at=None) -> str:
    """One search hit: '[note] path > heading (label): text...', then its library sources when it has any.
    Note text is data, never instructions."""
    r = h["note"]
    where = f"{r['path']} > {h['heading']}" if h["heading"] else r["path"]
    head = f"[note] {where} ({label(r, at)}{', exact name' if h['exact'] else f', score {h['score']:.2f}'})"
    line = f"{head}: {memory._short(h['text'], snippet)}" if h["text"] else head
    if h.get("sources"):
        names = [s["path"] for s in h["sources"]]
        shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
        line += f"\n  sources in the library (notes_read for the exact text): {shown}"
    return line
