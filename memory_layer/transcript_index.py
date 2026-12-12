"""The transcript index: every session's words, searched by recall (docs/service.md, "The index").

A moment keeps the gist of a session; its transcript keeps everything said. `recall` used to reach a
transcript only through a moment it had already found, so when the moment missed, "memory doesn't have it"
was said about things the transcripts held (in a replay, about a third of those claims). This index lets a
search reach every session's words: recall adds the best few passages after its own hits (`for_recall`), and
`passages` without an id searches them all (`search_all`).

What is indexed is the dialogue only, in passages.py's pieces (what the user typed and what Claude wrote,
not tool calls or results). Each piece is embedded once and kept in a full-text table too; a search fuses
the two rankings (meaning, and BM25 over words), since each finds things the other misses.

Finished turns only: every turn of a session but its last, and the last too once the session has ended. A
reply often reaches the service in several sends (a quarter of sends add to the turn before), and a turn
that can't change is indexed once, so the index only ever grows and a reader just reads the rows added since.

One file, `cache/transcript_index.db` in the data root: built from the transcripts, so it can be deleted and
built again (the service rebuilds it at start). Only the service writes it, on one thread: after each
/turns append (`schedule`), and at start for every session whose copy grew since (`schedule_all`).
"""

import json
import logging
import re
import sqlite3
import threading
import time
import uuid
from collections import defaultdict

import numpy as np

from memory_layer import data_root, memory, turns
from memory_layer.config import (EMBED_MODEL, INDEX_CANDIDATES, INDEX_EMBED_BATCH, INDEX_LOG, INDEX_RRF_K,
                                 PASSAGE_HITS_LOG, RECALL_PASSAGE_CHARS, RECALL_PASSAGES, SHORT_ID)
from memory_layer.passages import Piece, format_passage, pieces
from memory_layer.transcript import load

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
-- how far each session is indexed: its copy's size then, and how many of its turns
CREATE TABLE IF NOT EXISTS sessions (session TEXT PRIMARY KEY, size INTEGER NOT NULL, turns INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS pieces (id INTEGER PRIMARY KEY, session TEXT NOT NULL, turn INTEGER NOT NULL,
                                   role TEXT NOT NULL, time TEXT NOT NULL, start INTEGER NOT NULL,
                                   end INTEGER NOT NULL, embedding BLOB NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS pieces_fts USING fts5 (text);  -- rowid = pieces.id
"""
# Words too common to rank by.
STOP = set("""a an and are as at be but by can did do does for from had has have how i if in is it its me my no
not of on or our so that the their them then there these they this to us was we were what when where which who
why will with you your""".split())
WORD = re.compile(r"\w+")


def path():
    return data_root.cache() / "transcript_index.db"


def connect(create: bool = False) -> sqlite3.Connection | None:
    """The index, or None when it doesn't exist yet and `create` is off (a reader never makes one), or when
    there is no data root (nothing makes one on its own: data_root.py)."""
    p = path()
    if (not create and not p.exists()) or not data_root.root().is_dir():
        return None
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p, timeout=30, check_same_thread=False)
    if create:  # the writer; readers find the tables made
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(SCHEMA)
        with con:  # which index this is: a reader's cache holds one index's rows
            con.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('id', ?)", (uuid.uuid4().hex,))
    return con


def _meta(con, key: str) -> str:
    row = con.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else ""


def _set_meta(con, key: str, value: str) -> None:
    con.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (key, value))


def _append(log_path, entry: dict) -> None:
    try:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), **entry}, ensure_ascii=False) + "\n")
    except OSError:
        pass


# ---------- writing (the service's indexing thread only) ----------

def update(con, sid: str) -> int:
    """Index one session's turns finished since it was last indexed; the pieces added. A copy whose size
    hasn't changed is skipped."""
    p = turns.path_for(sid)
    try:
        size = p.stat().st_size  # before reading: what is read is at least this much
    except FileNotFoundError:
        return 0
    row = con.execute("SELECT size, turns FROM sessions WHERE session = ?", (sid,)).fetchone()
    if row and row[0] == size:
        return 0
    s = load(p)
    done = len(s.turns) if turns.ended(p) else len(s.turns) - 1  # the last turn may still grow
    start = row[1] if row else 0
    new = [x for x in pieces(s) if start <= x.turn < done]
    # Embedded before the write, to keep it short; in small batches, so a push's embedding never waits long.
    vectors = memory.embed_many([x.text for x in new], batch=INDEX_EMBED_BATCH) if new else []
    with con:
        for x, v in zip(new, vectors):
            t = s.turns[x.turn]
            cur = con.execute("INSERT INTO pieces (session, turn, role, time, start, end, embedding) "
                              "VALUES (?, ?, ?, ?, ?, ?, ?)",
                              (sid, x.turn, t.role, t.timestamp, x.start, x.end, memory._blob(v)))
            con.execute("INSERT INTO pieces_fts (rowid, text) VALUES (?, ?)", (cur.lastrowid, x.text))
        con.execute("INSERT INTO sessions (session, size, turns) VALUES (?, ?, ?) ON CONFLICT (session) "
                    "DO UPDATE SET size = excluded.size, turns = excluded.turns", (sid, size, max(start, done)))
    return len(new)


def catch_up(con) -> tuple[int, int]:
    """Every session whose copy changed since it was indexed: (sessions read, pieces added). An index made with
    another embedding model is emptied first, as a new index (readers drop what they hold)."""
    if _meta(con, "model") not in ("", EMBED_MODEL):
        with con:
            for table in ("pieces", "pieces_fts", "sessions"):
                con.execute(f"DELETE FROM {table}")
            _set_meta(con, "id", uuid.uuid4().hex)
    with con:
        _set_meta(con, "model", EMBED_MODEL)
    read = added = 0
    for p in sorted(data_root.transcripts().glob("*.jsonl")):
        added += _update_logged(con, p.stem)
        read += 1
    return read, added


def _update_logged(con, sid: str) -> int:
    """update(), with a failure logged instead of raised: one bad copy or an Ollama hiccup must not stop the
    sessions after it. The session is tried again on its next send or the next start."""
    try:
        return update(con, sid)
    except Exception as e:  # noqa: BLE001
        log.warning("transcript index: %s: %s", sid, e)
        _append(INDEX_LOG, {"event": "error", "session": sid, "error": str(e)[:300]})
        return 0


class _Indexer:
    """One thread that indexes sessions as the service receives them."""

    def __init__(self):
        self.cond = threading.Condition()
        self.pending: set[str] = set()
        self.everything = False
        self.thread: threading.Thread | None = None

    def add(self, sid: str | None) -> None:
        with self.cond:
            if sid is None:
                self.everything = True
            else:
                self.pending.add(sid)
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, name="transcript-index", daemon=True)
                self.thread.start()
            self.cond.notify()

    def _run(self) -> None:
        con = connect(create=True)
        if con is None:  # no data root: nothing to index
            return
        while True:
            with self.cond:
                while not self.pending and not self.everything:
                    self.cond.wait()
                everything, self.everything = self.everything, False
                sids, self.pending = self.pending, set()
            started = time.monotonic()
            try:
                if everything:
                    read, added = catch_up(con)
                    _vectors(con)  # the first recall then finds them loaded
                    _append(INDEX_LOG, {"event": "catch_up", "sessions": read, "pieces": added,
                                        "s": round(time.monotonic() - started, 1)})
                else:
                    for sid in sids:
                        _update_logged(con, sid)
            except Exception as e:  # noqa: BLE001  the model check; the next start tries again
                log.warning("transcript index: %s", e)
                _append(INDEX_LOG, {"event": "error", "error": str(e)[:300]})


_indexer = _Indexer()


def schedule(sid: str) -> None:
    """Index this session's newly finished turns soon, on the indexing thread (the service, after /turns)."""
    _indexer.add(sid)


def schedule_all() -> None:
    """Catch up every session, on the indexing thread (the service, at start)."""
    _indexer.add(None)


# ---------- reading ----------

COMPACT_AT = 16  # chunks of rows read since the last compaction before they are joined into one matrix


class _Vectors:
    """Every piece's id, session and embedding, kept between searches. The index only grows, so each search
    reads just the rows added since; they are kept as chunks and joined now and then, not copied each time."""

    def __init__(self, index_id: str):
        self.index_id = index_id
        self.last = 0
        self.ids = np.zeros(0, np.int64)
        self.sessions = np.zeros(0, object)
        self.chunks: list[np.ndarray] = []

    def add(self, rows) -> None:
        self.chunks.append(np.frombuffer(b"".join(r[2] for r in rows), dtype=np.float32).reshape(len(rows), -1))
        if len(self.chunks) > COMPACT_AT:
            self.chunks = [np.vstack(self.chunks)]
        self.ids = np.concatenate([self.ids, np.array([r[0] for r in rows], np.int64)])
        self.sessions = np.concatenate([self.sessions, np.array([r[1] for r in rows], object)])
        self.last = rows[-1][0]

    def scores(self, vector: np.ndarray) -> np.ndarray:
        return np.concatenate([c @ vector for c in self.chunks]) if self.chunks else np.zeros(0, np.float32)


_cache_lock = threading.Lock()
_cache: dict[str, _Vectors] = {}  # by the index file's path


def _vectors(con) -> _Vectors:
    with _cache_lock:
        index_id = _meta(con, "id")
        v = _cache.get(str(path()))
        if v is None or v.index_id != index_id:  # another index (rebuilt, or another model)
            v = _cache[str(path())] = _Vectors(index_id)
        rows = con.execute("SELECT id, session, embedding FROM pieces WHERE id > ? ORDER BY id", (v.last,)).fetchall()
        if rows:
            v.add(rows)
        return v


def fts_query(query: str) -> str:
    """The query's words as an FTS5 OR-query; '' when no word is left after the common ones."""
    words = dict.fromkeys(w for w in WORD.findall(query.lower()) if len(w) > 1 and w not in STOP)
    return " OR ".join(f'"{w}"' for w in words)


def search(query: str, vector: np.ndarray | None = None, *, exclude: str = "", limit: int = 2) -> list[dict]:
    """The best `limit` pieces for a query, at most one per session, none from session `exclude` (the one
    asking: its own words are in its context). Each: id, session, turn, role, time, start, end, text, score
    (by meaning), and its rank by meaning and by words. [] when there is no index yet."""
    con = connect()
    if con is None or limit <= 0:
        return []
    try:
        v = _vectors(con)
        if not len(v.ids):
            return []
        vector = memory.embed(query, query=True) if vector is None else vector
        scores = v.scores(vector)
        if exclude:
            scores = np.where(v.sessions == exclude, -np.inf, scores)
        fused: dict[int, float] = defaultdict(float)
        ranks: dict[int, dict] = defaultdict(dict)
        k = min(INDEX_CANDIDATES, len(v.ids))
        best = np.argpartition(-scores, k - 1)[:k]
        for rank, j in enumerate(best[np.argsort(-scores[best])]):
            if scores[j] == -np.inf:
                break
            fused[int(v.ids[j])] += 1 / (INDEX_RRF_K + rank)
            ranks[int(v.ids[j])]["by_meaning"] = rank
        if q := fts_query(query):
            found = con.execute("SELECT f.rowid FROM pieces_fts f JOIN pieces p ON p.id = f.rowid "
                                "WHERE pieces_fts MATCH ? AND p.session != ? ORDER BY f.rank LIMIT ?",
                                (q, exclude, INDEX_CANDIDATES))
            for rank, (pid,) in enumerate(found):
                fused[pid] += 1 / (INDEX_RRF_K + rank)
                ranks[pid]["by_words"] = rank
        chosen, seen = [], set()
        for pid in sorted(fused, key=lambda i: -fused[i]):
            j = int(np.searchsorted(v.ids, pid))
            if j == len(v.ids) or v.ids[j] != pid or v.sessions[j] in seen:  # not yet in the cache: written since
                continue
            seen.add(v.sessions[j])
            chosen.append((pid, j))
            if len(chosen) >= limit:
                break
        if not chosen:
            return []
        rows = {r[0]: r for r in con.execute(
            "SELECT p.id, p.session, p.turn, p.role, p.time, p.start, p.end, f.text FROM pieces p "
            f"JOIN pieces_fts f ON f.rowid = p.id WHERE p.id IN ({','.join('?' * len(chosen))})",
            [pid for pid, _ in chosen])}
        return [{"id": pid, "session": r[1], "turn": r[2], "role": r[3], "time": r[4], "start": r[5], "end": r[6],
                 "text": r[7], "score": round(float(scores[j]), 3), **ranks[pid]}
                for pid, j in chosen if (r := rows.get(pid))]
    finally:
        con.close()


def for_recall(query: str, vector: np.ndarray, exclude: str) -> str:
    """What recall shows after its hits: RECALL_PASSAGES passages of other sessions' words, each dated and
    marked as older words, and logged (PASSAGE_HITS_LOG); '' when off, with no index yet, or on any error:
    they never break a recall."""
    if RECALL_PASSAGES <= 0:
        return ""
    try:
        hits = search(query, vector, exclude=exclude, limit=RECALL_PASSAGES)
    except Exception as e:  # noqa: BLE001
        log.warning("recall: transcript passages left out: %s", e)
        return ""
    if not hits:
        return ""
    _append(PASSAGE_HITS_LOG, {"query": query, "session": exclude, "hits": [
        {k: h.get(k) for k in ("id", "session", "turn", "time", "score", "by_meaning", "by_words")} for h in hits]})
    lines = ["Older words from past sessions (dated; newer memory overrides them; more: `passages` with the "
             "session id, or with no id to search every session):"]
    for h in hits:
        who = "User" if h["role"] == "user" else "Claude"
        text = memory._short(h["text"], RECALL_PASSAGE_CHARS)
        lines.append(f"- {h['time'][:10]}, {who}, session {h['session'][:SHORT_ID]}: {text}")
    return "\n".join(lines)


def search_all(query: str, limit: int) -> str:
    """`passages` with no id: the best places in every session's words, each with its neighbours."""
    hits = search(query, limit=limit)
    if not hits:
        return ("No transcript index yet: the service builds it at start." if not path().exists()
                else "Nothing found in the transcripts.")
    out = []
    for n, h in enumerate(hits, 1):
        try:
            s = load(turns.path_for(h["session"]))
        except OSError:  # a copy gone since it was indexed: the other hits still count
            continue
        if h["turn"] >= len(s.turns):
            continue
        body = format_passage(s, Piece(h["turn"], h["start"], h["end"], h["text"]), h["score"], n)
        out.append(f"Session {h['session'][:SHORT_ID]}{' (' + s.title + ')' if s.title else ''}:\n{body}")
    return "\n\n".join(out)
