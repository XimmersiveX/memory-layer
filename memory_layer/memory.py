"""The memory store: moments and facts in one SQLite file (memory/store.db), the notes' stores attached.

One memory, two kinds (docs/design.md):
  - moment: what happened in a session (title, summary, decisions, open items)
  - fact:   one sentence that is true or was decided, with who said it and its status

Search embeds the query with the Ollama embedding model and compares it against
every memory in numpy. At our scale (thousands) that takes milliseconds.

SQLite in WAL mode is safe with several processes (the service,
the hooks, the worker, the night run) reading and writing the same file.

Strength (docs/design.md §3) is calculated when needed, never by a
nightly job: today's strength = strength × 0.5^(days since last_used / half_life).
A use moves strength part of the way back to 100% and stretches the half-life
(the stretch at most once per calendar day).
Below COLD_BELOW a memory is cold: normal search skips it, a jog search finds it.
Nothing is ever deleted. Text is always stored exactly as given.

Functions that depend on the time take `at` (a timestamp string); it defaults to
now(). Tests pass simulated dates instead of sleeping.
"""

import json
import os
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from memory_layer import data_root, settings
from memory_layer.config import (COLD_BELOW, DATA_DIR, DATA_DIR_EXPLICIT, MEMORY_DB, SYSTEM_DIR, DUPLICATE_SIMILARITY, EMBED_MODEL, HALF_LIFE,
                                  HALF_LIFE_CAP, HALF_LIFE_STRETCH, KIND_HALF_LIFE, MEANINGFUL_HALF_LIFE,
                                  MEANINGFUL_HALF_LIFE_CAP, OLLAMA_URL, QUERY_INSTRUCTION, SEARCH_LOG,
                                  SAME_SESSION_DUPLICATE_SIMILARITY, THREAD_HALF_LIFE, USE_BOOST,
                                  USE_MIN_SCORE, USES_PER_SEARCH)
from memory_layer.config import NEAR_DECISION_SCORE, NEAR_FACTS, NEAR_FACT_SCORE, NEAR_THREADS, NEAR_THREAD_SCORE, NIGHT_SHOWN_HOURS, REVIEW_DAYS, REVIEW_MAX_FACTS, SHORT_ID, WAKE_LINE, WAKE_MOMENTS, WAKE_THREADS  # noqa: E402
from memory_layer.config import USER_NAME, as_user, WAKE_DUE_DAYS, WAKE_DUE_THREADS, WAKE_HERE_THREADS, WAKE_HOME_PROJECT, WAKE_LEFT_OPEN  # noqa: E402
from memory_layer.config import EMBED_BATCH, EMBED_KEEP_ALIVE, RECALL_PUSHED_GIST_CHARS, REPEAT_LESSON_SCORE  # noqa: E402

DB_PATH = MEMORY_DB  # spaces.toml's store for the memory space
WHO = ("user", "claude", "both")
STATUS = ("decided", "done", "suggested", "planned", "to_check", "open", "stated", "lesson")

SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    id             TEXT PRIMARY KEY,
    kind           TEXT NOT NULL CHECK (kind IN ('moment', 'fact')),
    text           TEXT NOT NULL,          -- fact sentence, or the moment's summary
    title          TEXT,                   -- moments only
    details        TEXT,                   -- moments only: JSON {decisions, open_items, keep, source, project, cwd, started, ended}
    who            TEXT,                   -- facts: user / claude / both
    status         TEXT,                   -- facts: decided / done / suggested / planned / to_check / open / stated / lesson
    tier           TEXT NOT NULL DEFAULT 'normal',
    meaningful     INTEGER NOT NULL DEFAULT 0,
    strength       REAL NOT NULL DEFAULT 1.0,   -- strength at last use (0..1)
    last_used      TEXT NOT NULL,
    half_life      REAL,                        -- days (meaningful: at least MEANINGFUL_HALF_LIFE)
    superseded_by  TEXT,
    source_id      TEXT,                   -- facts: the moment they came from
    session_id     TEXT,                   -- ingest: Code session id; wrap_up: the Code session id, or chat-<time> / wrap-<time> in older rows; remember: Code session id
    origin         TEXT NOT NULL,          -- wrap_up / remember / ingest / rewrite / migrated / edited (one old row) / review (an approved proposal) / keep_pass (saved from a stretch)
    embedding      BLOB NOT NULL,          -- float32, normalized
    created        TEXT NOT NULL,
    updated        TEXT NOT NULL,
    model          TEXT,                   -- the model that wrote it, e.g. claude-opus-5-5 (NULL = unknown)
    model_from     TEXT                    -- how that is known: transcript / thinker / stated / inferred
);
-- One live moment per stretch of a session, a stretch known by its start (details.started; docs/stretches.md,
-- older stores had one per session). A rewritten moment keeps its session_id but is superseded.
CREATE UNIQUE INDEX IF NOT EXISTS one_moment_per_stretch ON memories(session_id, json_extract(details, '$.started'))
    WHERE kind = 'moment' AND superseded_by IS NULL;
CREATE INDEX IF NOT EXISTS memories_source ON memories(source_id);

CREATE TABLE IF NOT EXISTS links (
    a       TEXT NOT NULL,
    b       TEXT NOT NULL,
    kind    TEXT NOT NULL,                 -- related / corrects / rewrites (a moment rewritten from its transcript) / duplicate
                                           -- / repeats (a lesson learned again: the same mistake made again)
    reason  TEXT,
    created TEXT NOT NULL,
    PRIMARY KEY (a, b, kind)
);

CREATE TABLE IF NOT EXISTS uses (
    memory_id TEXT NOT NULL,
    at        TEXT NOT NULL,
    how       TEXT NOT NULL,               -- recall_used / push_used / reinforce / jog / open (recall: older rows, from when being found counted)
    score     REAL,                        -- similarity that made it a use (NULL in older rows)
    query     TEXT                         -- recall / jog: the search text (NULL in older rows)
);

-- Changes the stretch step and the night make, each recorded and applied at once (docs/changes.md).
-- Older rows were proposals a night judge decided; unanswered ones expire (REVIEW_DAYS).
CREATE TABLE IF NOT EXISTS review (
    id      TEXT PRIMARY KEY,
    kind    TEXT NOT NULL,                 -- merge / thread_closure / contradiction / keep_pass (REVIEW_KINDS)
    payload TEXT NOT NULL,                 -- JSON: the action an approval applies
    status  TEXT NOT NULL DEFAULT 'open',  -- open / approved / rejected / expired / failed (apply_now crashed: tried again)
    created TEXT NOT NULL,
    cites   TEXT,                          -- JSON list of the memory and thread ids it rests on
    reason  TEXT,                          -- why it was proposed, one or two sentences
    source  TEXT,                          -- what made it: keep_pass / repeats / finder / still_true / test
    decided TEXT,                          -- when it was approved, rejected or expired
    note    TEXT                           -- the user's reason, if given
);

-- Every change made without the user (docs/changes.md): one row per change applied or
-- rejected, with how to take it back. In the memory store only, beside the memories it changes
-- (docs/spaces-split.md). Nothing here is deleted; an undone change keeps its row.
CREATE TABLE IF NOT EXISTS changes (
    id        TEXT PRIMARY KEY,
    at        TEXT NOT NULL,
    review_id TEXT NOT NULL,                 -- the proposal decided; '' for a settings change
    action    TEXT NOT NULL,                 -- approved / rejected: what was done with the change; setting: a
                                             -- settings change (the `settings` tool, review_id ''; docs/settings.md);
                                             -- sorted: a fact Claude rewrote or retired (sort_fact, the night's
                                             -- still-true pass); replaced: `remember`/`wrap_up` replaces= (review_id '')
    what      TEXT NOT NULL,                 -- the proposal's "would" line, as it read then
    why       TEXT,                          -- why (a settings change: the note given, if any)
    model     TEXT,                          -- the model that wrote it (NULL for a settings change)
    undo      TEXT NOT NULL,                 -- JSON list of steps that take it back (undo_change)
    undone    TEXT                           -- when it was taken back, if it was
);

-- Open threads: one unfinished item per row, so it can be
-- closed. They fade like memories (an untouched open thread goes quiet, it is never marked done).
CREATE TABLE IF NOT EXISTS threads (
    id         TEXT PRIMARY KEY,
    text       TEXT NOT NULL,                -- stored exactly as given
    project    TEXT,                         -- optional: project it belongs to (chat threads usually none)
    status     TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done', 'dropped')),
    source_id  TEXT,                         -- the moment it came from
    session_id TEXT,
    origin     TEXT NOT NULL,                -- wrap_up / import
    opened     TEXT NOT NULL,
    closed     TEXT,
    closed_by  TEXT,                         -- the moment whose wrap_up closed it, if any
    note       TEXT,                         -- why it was closed or dropped
    strength   REAL NOT NULL DEFAULT 1.0,
    last_used  TEXT NOT NULL,
    half_life  REAL NOT NULL,
    embedding  BLOB NOT NULL,
    updated    TEXT NOT NULL
);

-- Ingest bookkeeping: how much of each archived Code session has been summarized.
CREATE TABLE IF NOT EXISTS sessions (
    session_id     TEXT PRIMARY KEY,
    dialogue_chars INTEGER NOT NULL,
    processed_at   TEXT NOT NULL
);

-- Which session got a wrap-up's hand-over (`next_session`) in its wake note
-- (docs/wake-and-rules.md): the first session opened in that project's folder claims it.
CREATE TABLE IF NOT EXISTS wake_claims (
    moment_id  TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    at         TEXT NOT NULL
);

-- Sessions ingest couldn't do (docs/daily-use.md, "The night"): tries failed, a day apart, for the file at this size.
CREATE TABLE IF NOT EXISTS ingest_failures (
    session_id TEXT PRIMARY KEY,
    tries      INTEGER NOT NULL,
    error      TEXT NOT NULL,
    size       INTEGER NOT NULL,
    at         TEXT NOT NULL
);
"""

# The note tables (docs/spaces-split.md): the same in personal/ and library/. Made in each attached store by
# connect(), as `CREATE TABLE IF NOT EXISTS {space}.notes ...`.
NOTES_SCHEMA = """
-- Notes (ADR-001, docs/one-store.md): documents in the store, every change a revision.
-- memory_layer/notes.py reads and writes them; nothing else should.
CREATE TABLE IF NOT EXISTS notes (
    id             TEXT PRIMARY KEY,
    path           TEXT NOT NULL UNIQUE,   -- e.g. my-project/start-here.md: forward slashes, no '..'
    kind           TEXT NOT NULL CHECK (kind IN ('note', 'research', 'source', 'rule')),
    title          TEXT NOT NULL,
    body           TEXT NOT NULL,          -- the current text, exactly as written
    rev            INTEGER NOT NULL,       -- the current revision number (1 = created)
    project        TEXT,
    scope          TEXT NOT NULL DEFAULT 'personal',
    aliases        TEXT,                   -- JSON list of other names it goes by
    provenance     TEXT,                   -- user / claude / both / source
    trust          TEXT,                   -- confirmed / claude / untrusted
    derived_from   TEXT,                   -- JSON list of the sources it was drawn from: front matter `sources:` links
    as_of          TEXT,                   -- the date its content speaks for: `checked:`, `researched:`, `fetched:`...
    strength       REAL NOT NULL DEFAULT 1.0,
    last_used      TEXT NOT NULL,
    half_life      REAL,                   -- days; NULL never fades (rules)
    pace           TEXT,                   -- fast / medium / slow: how fast its subject moves (`pace:`)
    for_notes      TEXT,                   -- JSON list of the pages a source was saved for (`for:` links)
    created        TEXT NOT NULL,
    updated        TEXT NOT NULL,
    removed        TEXT,                   -- set: a tombstone (the note is gone, its history stays)
    removed_reason TEXT
);
CREATE TABLE IF NOT EXISTS note_revisions (
    note_id    TEXT NOT NULL,
    rev        INTEGER NOT NULL,
    body       TEXT NOT NULL,              -- the text after this change (a removal keeps the last text)
    action     TEXT NOT NULL,              -- create / edit / remove / restore / import / hand_edit
    who        TEXT,
    model      TEXT,
    session_id TEXT,
    at         TEXT NOT NULL,
    reason     TEXT,
    git_commit TEXT,                       -- imported revisions: the notes home commit they came from
    PRIMARY KEY (note_id, rev)
);
CREATE TABLE IF NOT EXISTS note_chunks (
    note_id   TEXT NOT NULL,
    seq       INTEGER NOT NULL,
    heading   TEXT NOT NULL,               -- the heading path, e.g. "Pick up here" or "Design > Tables"
    text      TEXT NOT NULL,
    hash      TEXT NOT NULL,               -- of the embedded text: an unchanged chunk keeps its embedding
    embedding BLOB NOT NULL,
    PRIMARY KEY (note_id, seq)
);
CREATE TABLE IF NOT EXISTS note_uses (
    note_id TEXT NOT NULL,
    at      TEXT NOT NULL,
    how     TEXT NOT NULL,                 -- read / edit / recall / find
    score   REAL,
    query   TEXT
);
"""

# Only in personal/: the notes home export's tables (unused now; kept, nothing is dropped)
# and the projects it knows.
PERSONAL_SCHEMA = """
-- What the export last wrote to each file in the notes home (notes_export.py, removed in step 4): a file that no longer matches
-- was changed by hand, and that change is kept as a revision before anything overwrites it.
CREATE TABLE IF NOT EXISTS note_exports (
    path TEXT PRIMARY KEY,
    rev  INTEGER NOT NULL,
    hash TEXT NOT NULL,                    -- sha1 of the bytes written; '' when the export removed the file
    at   TEXT NOT NULL
);
-- Store-wide settings: notes_home is the folder this store exports its notes to, set once at the switch-over
-- (scripts/notes_import.py --switch-over). A store without it never writes a notes home (tests included).
CREATE TABLE IF NOT EXISTS store_settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS projects (
    name   TEXT PRIMARY KEY,               -- the notes folder, e.g. my-project
    remote TEXT,                           -- the repo's git remote, normalized (host/owner/repo)
    folders TEXT                           -- JSON list of folder names it is known by
);
"""


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def connect_read_only(path=None, timeout=1.0, notes: bool = False) -> sqlite3.Connection:
    """The store, read-only, without connect()'s schema script and migrations. The push hook runs before
    every message, so it waits at most a second for a lock (connect() waits 30 s). `notes`: also the note
    stores, read-only, with the same note views as connect() (a store not there yet is left out)."""
    con = sqlite3.connect(Path(path or DB_PATH).resolve().as_uri() + "?mode=ro", uri=True, timeout=timeout)
    con.row_factory = sqlite3.Row
    if notes and path is None:
        spaces = []
        for space in NOTE_SPACES:
            f = data_root.store(space, DATA_DIR)
            if f.exists():
                con.execute("ATTACH DATABASE ? AS " + space, (f.resolve().as_uri() + "?mode=ro",))
                if con.execute(f"SELECT 1 FROM {space}.sqlite_master WHERE name = 'notes'").fetchone():
                    spaces.append(space)  # a store made but never written has no tables yet
        if spaces:
            _note_views(con, spaces)
    return con


def _note_views(con, spaces) -> None:
    """Each note table as a temp view over the attached note stores, with a `space` column. Columns named from
    the first store's table: a column another store doesn't have yet reads as NULL there, so a migration that
    reaches one store first can't break every connection."""
    for table in NOTE_TABLES:
        cols = [r[1] for r in con.execute(f"PRAGMA {spaces[0]}.table_info({table})")]
        selects = []
        for space in spaces:
            have = {r[1] for r in con.execute(f"PRAGMA {space}.table_info({table})")}
            selects.append(f"SELECT '{space}' AS space, " + ", ".join(
                c if c in have else f"NULL AS {c}" for c in cols) + f" FROM {space}.{table}")
        con.execute(f"CREATE TEMP VIEW {table} AS " + " UNION ALL ".join(selects))


NOTE_SPACES = data_root.SPACES[1:]  # the spaces holding notes (all but the memory), in the order they're attached
NOTE_TABLES = ("notes", "note_revisions", "note_chunks", "note_uses")


def _in_space(schema: str, space: str) -> str:
    """A schema script with each CREATE TABLE made in the attached store `space`."""
    return schema.replace("CREATE TABLE IF NOT EXISTS ", f"CREATE TABLE IF NOT EXISTS {space}.")


def connect(path=None, timeout: float = 30.0) -> sqlite3.Connection:
    """The memory's store, with the personal and library stores attached (docs/spaces-split.md).

    Each note table is a temp view over both spaces (`notes` is personal.notes UNION ALL library.notes, with a
    `space` column), so anything that reads notes reads both; temp comes first in SQLite's name lookup. Writes
    name their store (`personal.notes`): a view can't be written, so a write that forgets fails loudly. No
    transaction writes two stores (in WAL mode each file commits on its own).

    `path`: a memory store file on its own (old scripts, a copy): nothing attached, no notes.
    `timeout`: seconds to wait for another writer's lock (a hook passes less than its own limit)."""
    stores = {space: data_root.store(space, DATA_DIR) for space in data_root.SPACES}
    if path is None:
        if DATA_DIR_EXPLICIT:  # a test or scratch root: make what's missing
            for f in stores.values():
                f.parent.mkdir(parents=True, exist_ok=True)
        elif missing := [str(f) for f in stores.values() if not f.exists()]:
            # Never start a new, empty live memory by accident (data_root.py): a missing link or a wrong
            # path would otherwise give every session a second mind with nothing in it.
            raise RuntimeError(f"memory-layer: no store at {', '.join(missing)}; refusing to start an empty one "
                               "(set MEMORY_LAYER_DATA, or run the installer)")
    con = sqlite3.connect(path or stores["memory"], timeout=timeout)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute(f"PRAGMA busy_timeout={int(timeout * 1000)}")
    _live_moment_index(con)
    con.executescript(SCHEMA)
    added_note_columns = False
    if path is None:
        for space in NOTE_SPACES:
            con.execute("ATTACH DATABASE ? AS " + space, (str(stores[space]),))
            con.execute(f"PRAGMA {space}.journal_mode=WAL")
            con.executescript(_in_space(NOTES_SCHEMA, space))
            # Columns added after a note store was made: notes.pace / for_notes.
            # Before the views, which name personal's columns.
            added_note_columns |= _add_columns(con, f"{space}.notes", (("pace", "TEXT"), ("for_notes", "TEXT")))
        con.executescript(_in_space(PERSONAL_SCHEMA, "personal"))
        _note_views(con, NOTE_SPACES)
        if added_note_columns:  # the one pass that fills the new columns from the notes' front matter
            from memory_layer import notes
            notes.fill_props(con)
    # Columns added after a store was made (old rows stay NULL): uses.score / uses.query,
    # memories.model / memories.model_from (which model wrote each memory),
    # review.cites / reason / source / decided / note (the review queue),
    # memories.scope / provenance / trust / derived_from / as_of / aliases (ADR-001: the fields
    # every item in the one store carries; unused by memories until later steps, added now so nothing migrates).
    for table, cols in (("uses", (("score", "REAL"), ("query", "TEXT"))),
                        ("memories", (("model", "TEXT"), ("model_from", "TEXT"),
                                      ("scope", "TEXT DEFAULT 'personal'"), ("provenance", "TEXT"),
                                      ("trust", "TEXT"), ("derived_from", "TEXT"), ("as_of", "TEXT"),
                                      ("aliases", "TEXT"))),
                        ("review", (("cites", "TEXT"), ("reason", "TEXT"), ("source", "TEXT"),
                                    ("decided", "TEXT"), ("note", "TEXT"),
                                    # a night judge's view, on older rows: approve / reject
                                    ("judged", "TEXT"), ("judge_why", "TEXT"), ("judge_fix", "TEXT"),
                                    ("judged_at", "TEXT"), ("judge_model", "TEXT")))):
        _add_columns(con, table, cols)
    # threads.due (docs/wake-and-rules.md): the date a dated reminder is for, read from its text.
    if _add_columns(con, "threads", (("due", "TEXT"),)):
        fill_thread_dues(con)
    return con


def fill_thread_dues(con) -> int:
    """Set `due` on open threads that have none but name a date (due_from_text): run when the column is added
    and at each service start, which catches threads an older process opened. Returns how many were set."""
    n = 0
    for r in con.execute("SELECT id, text FROM threads WHERE status='open' AND due IS NULL").fetchall():
        due = due_from_text(r["text"])
        if due:
            con.execute("UPDATE threads SET due=? WHERE id=?", (due, r["id"]))
            n += 1
    if n:
        con.commit()
    return n


def relabel_wrapped_moments(con) -> int:
    """Moments a wrap-up wrote over an ingest moment in older versions kept origin 'ingest' (upsert_moment's
    in-place update took no origin): give them 'wrap_up', so a later wrap-up keeps them. A wrap-up's writer is
    the transcript's model; ingest's is the thinker. Run at each service start (a store restored from an older
    backup gets it too). Returns how many were relabelled."""
    n = con.execute("UPDATE memories SET origin='wrap_up' WHERE kind='moment' AND origin='ingest' "
                    "AND model_from='transcript'").rowcount
    if n:
        con.commit()
    return n


def _add_columns(con, table: str, cols) -> bool:
    """Add the (name, type) columns `table` (optionally `space.table`) lacks; True if this call added any."""
    space, _, name = table.rpartition(".")
    have = {r[1] for r in con.execute(f"PRAGMA {space + '.' if space else ''}table_info({name})")}
    added = False
    for col, kind in cols:
        if col not in have:
            try:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")
                added = True
            except sqlite3.OperationalError:  # another process added it at the same moment
                pass
    return added


def _live_moment_index(con) -> None:
    """The index that allowed one live moment per session gives way to one per stretch:
    every store that had it satisfies the new one, so only the old index goes."""
    if con.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='one_moment_per_session'").fetchone():
        try:
            con.execute("DROP INDEX one_moment_per_session")
            con.commit()
        except sqlite3.OperationalError:  # another process changed it at the same moment
            pass


MODEL_FROM = ("transcript", "thinker", "stated", "inferred")


def _writer(model, model_from):
    """(model, model_from) as stored: both or neither, model_from one of MODEL_FROM."""
    model = (model or "").strip() or None
    return (model, model_from if model and model_from in MODEL_FROM else None)


# ---------- embeddings ----------

_client = None  # ollama.Client, made on first use


def _ollama():
    global _client
    if _client is None:
        from ollama import Client
        _client = Client(host=OLLAMA_URL)
    return _client


def embed(text: str, *, query: bool = False) -> np.ndarray:
    """Embed a memory, or with query=True a search query (gets QUERY_INSTRUCTION in front).
    One client is reused: creating one costs about 0.3 s, the embedding itself about 0.02 s.
    ollama is imported here, not at the top: importing it takes 0.7 s, and push_hook.py, which
    runs on every message, imports this module but embeds without it."""
    r = _ollama().embed(model=EMBED_MODEL, input=QUERY_INSTRUCTION + text if query else text,
                         keep_alive=EMBED_KEEP_ALIVE)
    v = np.asarray(r["embeddings"][0], dtype=np.float32)
    return v / (np.linalg.norm(v) + 1e-9)


def embed_many(texts: list[str], batch: int = EMBED_BATCH) -> np.ndarray:
    """Embed many stored-side texts (no query instruction), `batch` per Ollama call; one row each,
    normalized. Ollama returns nothing for an empty string, so callers pass non-empty texts only."""
    rows = []
    for i in range(0, len(texts), batch):
        rows += _ollama().embed(model=EMBED_MODEL, input=texts[i:i + batch],
                                 keep_alive=EMBED_KEEP_ALIVE)["embeddings"]
    m = np.asarray(rows, dtype=np.float32).reshape(len(texts), -1)
    return m / (np.linalg.norm(m, axis=1, keepdims=True) + 1e-9)


def _blob(v: np.ndarray) -> bytes:
    return np.asarray(v, dtype=np.float32).tobytes()


def moment_embed_text(title: str, summary: str, keep: str = "") -> str:
    return f"{title}\n{summary}\n{keep}".strip()


# ---------- writing ----------

def _clean(value, allowed):
    value = as_user((value or "").strip().lower())
    return value if value in allowed else None


def starting_half_life(*, tier="", status=None, correction=False) -> tuple[str, float]:
    """(tier label, starting half-life in days) for a new fact.

    An explicit tier ('detail' / 'normal' / 'key') wins. Otherwise the kind of fact decides
    (KIND_HALF_LIFE): a correction or a lesson 90 days, a decision
    or a stated fact 15, a plan or something still open 5, done news 5 (KIND_HALF_LIFE). A fact
    with no status falls back to 'normal'. The tier label is kept for display only.
    """
    if tier in HALF_LIFE:
        return tier, HALF_LIFE[tier]
    days = KIND_HALF_LIFE["correction"] if correction else KIND_HALF_LIFE.get(_clean(status, STATUS) or "")
    if days is None:
        return "normal", HALF_LIFE["normal"]
    # The label by the default half-lives, so a user's fading.half_life_* doesn't relabel kinds.
    key, detail = settings.SCHEMA["fading.half_life_key"].default, settings.SCHEMA["fading.half_life_detail"].default
    return ("key" if days >= key else "detail" if days <= detail else "normal"), days


def add_fact(con, text: str, *, who=None, status=None, tier="normal", meaningful=False,
             source_id=None, session_id=None, origin="remember", created=None,
             fact_id=None, vec=None, correction=False, model=None, model_from=None, as_of=None) -> str:
    """Store one fact exactly as written. Returns its id. tier='' lets the kind of fact set the
    starting half-life (starting_half_life). model / model_from: who wrote it (_writer). as_of: the day it
    was said, when that isn't the day it is written (a stretch read later); recall shows it as the fact's date."""
    text = text.strip()
    tier, half_life = starting_half_life(tier=tier, status=status, correction=correction)
    ts = created or now()
    fid = fact_id or uuid.uuid4().hex
    vec = embed(text) if vec is None else vec
    model, model_from = _writer(model, model_from)
    con.execute(
        """INSERT INTO memories (id, kind, text, who, status, tier, meaningful, strength, last_used,
                                 half_life, source_id, session_id, origin, embedding, created, updated,
                                 model, model_from, as_of)
           VALUES (?, 'fact', ?, ?, ?, ?, ?, 1.0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (fid, text, _clean(who, WHO), _clean(status, STATUS), tier, int(meaningful), ts,
         max(half_life, MEANINGFUL_HALF_LIFE) if meaningful else half_life, source_id, session_id, origin, _blob(vec), ts, now(),
         model, model_from, as_of),
    )
    con.commit()
    return fid


def _conflicts(new, old) -> bool:
    """Both given and different (e.g. 'planned' vs 'decided'). A blank never conflicts."""
    return bool(new and old and new != old)


def from_stretch_of(fact, origin: str, session_id) -> bool:
    """Whether a wrap-up is meeting a fact its own session's stretch already saved: then a rewording at
    SAME_SESSION_DUPLICATE_SIMILARITY counts as the same fact (docs/stretches.md)."""
    return origin == "wrap_up" and bool(session_id) and fact["session_id"] == session_id \
        and fact["origin"] == "keep_pass"


def add_or_reinforce(con, text: str, *, who=None, status=None, tier="", source_id=None,
                     session_id=None, origin="remember", meaningful=False, at=None, model=None, model_from=None,
                     vec=None, as_of=None):
    """Store a fact, unless a live fact says nearly the same thing.

    If a fact that isn't superseded, warm or cold, has cosine similarity >= DUPLICATE_SIMILARITY and
    its who/status don't conflict with the new ones, that fact gets a use (how='reinforce') and nothing
    new is stored. A cold one comes back warm that way, with its history, rather than getting a second
    copy beside it. A wrap-up meeting a fact its session's stretch saved uses the lower
    SAME_SESSION_DUPLICATE_SIMILARITY (from_stretch_of). A who/status conflict usually means an update ("planned"
    -> "decided"), so it is stored as a new fact for the curator to check.

    meaningful=True marks the stored (or reinforced) fact as meaningful: it fades very slowly.

    Returns (fact_id, existing_row_or_None, similarity_or_None).
    """
    text = text.strip()
    at = at or now()
    vec = embed(text) if vec is None else vec
    who, status = _clean(who, WHO), _clean(status, STATUS)
    live = _live_facts(con)
    for sim, r in _rank(live, vec, len(live)):
        if sim < DUPLICATE_SIMILARITY and not (sim >= SAME_SESSION_DUPLICATE_SIMILARITY
                                               and from_stretch_of(r, origin, session_id)):
            if sim < SAME_SESSION_DUPLICATE_SIMILARITY:
                break
            continue
        if not _conflicts(who, r["who"]) and not _conflicts(status, r["status"]):
            use(con, r["id"], "reinforce", at=at, score=sim)
            if meaningful:
                mark_meaningful(con, r["id"], at=at)
            return r["id"], r, sim
    fid = add_fact(con, text, who=who, status=status, tier=tier, meaningful=meaningful, source_id=source_id,
                   session_id=session_id, origin=origin, created=at, vec=vec, model=model, model_from=model_from,
                   as_of=as_of)
    return fid, None, None


def mark_meaningful(con, memory_id: str, at=None) -> None:
    """Mark a memory meaningful: its half-life becomes at least MEANINGFUL_HALF_LIFE (fades very slowly)."""
    r = get(con, memory_id)
    at = at or now()
    half_life = min(max(r["half_life"] or 0.0, MEANINGFUL_HALF_LIFE), MEANINGFUL_HALF_LIFE_CAP)
    con.execute("UPDATE memories SET meaningful=1, half_life=?, strength=?, last_used=?, updated=? WHERE id=?",
                (half_life, strength(r, at), at, now(), memory_id))
    con.commit()




def _by_prefix(con, table: str, ref: str) -> list[sqlite3.Row]:
    """Rows whose id starts with `ref`, taken literally (LIKE would read _ and % as wildcards).
    `table` comes only from this module and server.py, never from input."""
    return con.execute(f"SELECT * FROM {table} WHERE substr(id, 1, ?) = ?", (len(ref), ref)).fetchall()


def _resolve_prefix(con, table: str, ref: str, noun: str, hint: str):
    """The one row a short id (6+ characters) points to. ValueError with a plain message otherwise."""
    ref = (ref or "").strip().lower()
    if len(ref) < 6:
        raise ValueError(f"'{ref}' is too short to be a {noun} id ({hint}).")
    rows = _by_prefix(con, table, ref)
    if not rows:
        raise ValueError(f"No {noun} has id {ref}.")
    if len(rows) > 1:
        raise ValueError(f"Id {ref} matches {len(rows)} {noun}s; use more characters.")
    return rows[0]


def resolve_fact(con, ref: str):
    """Find the fact a short id (as shown in recall) points to.

    Raises ValueError with a plain message when it can't be replaced: unknown or
    ambiguous id, a moment, or a fact that was already replaced.
    """
    r = _resolve_prefix(con, "memories", ref, "memory", "use the id shown by recall")
    if r["kind"] != "fact":
        raise ValueError("Only facts can be replaced; moments are records of a session.")
    if r["superseded_by"]:
        raise ValueError(f"That fact was already replaced (by {r['superseded_by'][:SHORT_ID]}).")
    return r


def replace_fact(con, ref: str, text: str, *, who=None, status=None, tier="", source_id=None,
                 session_id=None, origin="remember", reason="", meaningful=False, at=None,
                 model=None, model_from=None):
    """Replace the fact `ref` with `text`: the old fact goes cold, linked to its replacement.

    The near-duplicate check skips the old fact (a correction is often a small rewording
    of it). If the new text matches a *different* live fact (warm or cold), that fact becomes the
    replacement and gets a use, instead of a copy being stored.

    Returns (new_id, old_row, existing_row_or_None).
    """
    old = resolve_fact(con, ref)
    text = text.strip()
    at = at or now()
    vec = embed(text)
    who, status = _clean(who, WHO), _clean(status, STATUS)
    live = [r for r in _live_facts(con) if r["id"] != old["id"]]
    for sim, r in _rank(live, vec, len(live)):
        if sim < DUPLICATE_SIMILARITY:
            break
        if not _conflicts(who, r["who"]) and not _conflicts(status, r["status"]):
            use(con, r["id"], "reinforce", at=at, score=sim)
            if meaningful:
                mark_meaningful(con, r["id"], at=at)
            supersede(con, old["id"], r["id"], reason or "replaced in conversation")
            return r["id"], old, r
    fid = add_fact(con, text, who=who, status=status, tier=tier, meaningful=meaningful, source_id=source_id,
                   session_id=session_id, origin=origin, created=at, vec=vec, correction=True,
                   model=model, model_from=model_from)
    supersede(con, old["id"], fid, reason or "replaced in conversation")
    return fid, old, None


def upsert_moment(con, session_id: str, *, title: str, summary: str, decisions=(), open_items=(),
                  keep="", source="code", project="", cwd="", started="", ended="",
                  origin="ingest", tier="key", next_session="", code_session="",
                  model=None, model_from=None, keep_old=None, reason="", by_stretch=False) -> str:
    """Create or replace the moment for a session. Keeps its id and strength on replace.

    by_stretch (docs/stretches.md): the moment is for the stretch that started at `started`. It
    replaces only that stretch's moment (a wrap-up again in the same stretch, a stretch's facts tried again); other
    stretches keep theirs. Without it, the session's latest moment is replaced.
    model / model_from: who wrote it (_writer); a replaced moment takes the new writer.

    keep_old: instead of replacing the session's moment in place, keep it, superseded by the new one and
    linked ('rewrites', `reason`), with its strength and use history carried over. None (the default)
    decides from the moment there: only an ingest moment is updated in place (taking the new origin), so a wrap-up's (or a
    rewrite's, or an edited) moment is never overwritten, whoever writes next. A Code wrap-up files its moment under
    the Code session's own id (older ones: a separate 'wrap-<time>' id).

    code_session: for a wrap-up from a Code session, that session's real id (kept in details).

    Facts already stored for this session with no source yet (e.g. written before
    the session was ingested) are attached to the moment.
    """
    details = json.dumps({
        "decisions": [d for d in decisions if str(d).strip()],
        "open_items": [o for o in open_items if str(o).strip()],
        "keep": keep.strip(), "source": source, "project": project, "cwd": cwd,
        "started": started, "ended": ended, "next_session": (next_session or "").strip(),
        **({"code_session": code_session} if code_session else {}),
    }, ensure_ascii=False)
    vec = embed(moment_embed_text(title, summary, keep))
    ts = now()
    model, model_from = _writer(model, model_from)
    row = get_moment(con, session_id, at=started) if by_stretch else get_moment(con, session_id)
    if row and keep_old is None:
        keep_old = row["origin"] != "ingest"
    if row and keep_old:
        mid = uuid.uuid4().hex
        con.execute("UPDATE memories SET superseded_by=?, updated=? WHERE id=?", (mid, ts, row["id"]))
        con.execute(
            """INSERT INTO memories (id, kind, text, title, details, tier, meaningful, strength, last_used,
                                     half_life, session_id, origin, embedding, created, updated, model, model_from)
               VALUES (?, 'moment', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (mid, summary.strip(), title.strip(), details, max(tier, row["tier"], key=HALF_LIFE.get),
             row["meaningful"], row["strength"], row["last_used"], row["half_life"], session_id, origin,
             _blob(vec), row["created"], ts, model, model_from))
        link(con, mid, row["id"], "rewrites", reason or "the session's moment, written again", commit=False)
    elif row:
        # In place (an ingest moment). The origin goes with the new text: a wrap-up written over an ingest
        # moment is a wrap-up's moment now, never overwritten after (found by scripts/invariants_test.py).
        mid = row["id"]
        con.execute(
            "UPDATE memories SET title=?, text=?, details=?, embedding=?, updated=?, model=?, model_from=?, origin=? "
            "WHERE id=?",
            (title.strip(), summary.strip(), details, _blob(vec), ts, model, model_from, origin, mid),
        )
    else:
        mid = uuid.uuid4().hex
        created = started or ts
        con.execute(
            """INSERT INTO memories (id, kind, text, title, details, tier, strength, last_used, half_life,
                                     session_id, origin, embedding, created, updated, model, model_from)
               VALUES (?, 'moment', ?, ?, ?, ?, 1.0, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (mid, summary.strip(), title.strip(), details, tier, created, HALF_LIFE.get(tier, 90.0),
             session_id, origin, _blob(vec), created, ts, model, model_from),
        )
    con.execute(
        "UPDATE memories SET source_id=? WHERE kind='fact' AND session_id=? AND source_id IS NULL",
        (mid, session_id),
    )
    con.commit()
    return mid


def cover_stretches(con, session_id: str, moment_id: str, since: str) -> int:
    """Supersede and link ('rewrites') the session's live ingest moments of stretches after `since` to a
    wrap-up's moment; returns how many (docs/stretches.md, "A wrap-up covers")."""
    rows = con.execute(f"SELECT id FROM memories WHERE kind='moment' AND session_id=? AND superseded_by IS NULL "
                       f"AND origin='ingest' AND id != ? AND {STRETCH_START} > ?",
                       (session_id, moment_id, since)).fetchall()
    with con:
        for r in rows:
            supersede(con, r["id"], moment_id, "covered by the session's wrap-up", "rewrites", commit=False)
    return len(rows)


def rewrite_moment(con, old_ids, session_id: str, *, title: str, summary: str, decisions=(), open_items=(),
                   keep="", model=None, model_from="thinker", reason="", at=None) -> str:
    """Replace one session's moment(s) with a rewrite from its transcript. The old moments stay, superseded by the new one and linked to it
    ('rewrites'); nothing is deleted. The new moment takes the session's real id and carries over the
    strongest old moment's strength, last use and half-life (so use history isn't reset), and the
    newest one's place in time (source, project, folder, started, ended, next_session). Writes no
    threads or facts: the old moments' open items already became threads."""
    at = at or now()
    olds = [get(con, i) for i in old_ids]
    if not olds or any(r is None or r["kind"] != "moment" for r in olds):
        raise ValueError("rewrite_moment needs existing moments")
    if any(r["superseded_by"] for r in olds):
        raise ValueError("one of these moments was already replaced")
    strongest = max(olds, key=lambda r: strength(r, at))
    newest = max(olds, key=lambda r: json.loads(r["details"] or "{}").get("started") or r["created"])
    nd = json.loads(newest["details"] or "{}")
    details = json.dumps({
        "decisions": [d for d in decisions if str(d).strip()],
        "open_items": [o for o in open_items if str(o).strip()],
        "keep": keep.strip(),
        **{k: nd.get(k, "") for k in ("source", "project", "cwd", "started", "ended", "next_session")},
        "rewrote": [r["id"] for r in olds], "rewritten": at,
    }, ensure_ascii=False)
    model, model_from = _writer(model, model_from)
    mid = uuid.uuid4().hex
    vec = embed(moment_embed_text(title, summary, keep))
    with con:
        con.executemany("UPDATE memories SET superseded_by=?, updated=? WHERE id=?", [(mid, at, r["id"]) for r in olds])
        con.execute(
            """INSERT INTO memories (id, kind, text, title, details, tier, meaningful, strength, last_used, half_life,
                                     session_id, origin, embedding, created, updated, model, model_from)
               VALUES (?, 'moment', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'rewrite', ?, ?, ?, ?, ?)""",
            (mid, summary.strip(), title.strip(), details, strongest["tier"], strongest["meaningful"],
             strongest["strength"], strongest["last_used"], strongest["half_life"], session_id,
             _blob(vec), newest["created"], at, model, model_from),
        )
        con.executemany("INSERT OR IGNORE INTO links (a, b, kind, reason, created) VALUES (?,?,?,?,?)",
                        [(mid, r["id"], "rewrites", reason, at) for r in olds])
    return mid


def supersede(con, old_id: str, new_id: str, reason: str = "", link_kind: str = "corrects", commit=True) -> None:
    """Mark old_id as replaced by new_id. It goes cold; nothing is deleted.
    link_kind: 'corrects' (a correction), 'duplicate' (the same thing recorded twice) or 'rewrites'."""
    con.execute("UPDATE memories SET superseded_by=?, updated=? WHERE id=?", (new_id, now(), old_id))
    link(con, new_id, old_id, link_kind, reason, commit=False)
    if commit:
        con.commit()


def link(con, a: str, b: str, kind: str, reason: str = "", commit=True) -> None:
    con.execute("INSERT OR IGNORE INTO links (a, b, kind, reason, created) VALUES (?,?,?,?,?)",
                (a, b, kind, reason, now()))
    if commit:
        con.commit()


# ---------- reading ----------

def get(con, memory_id: str):
    return con.execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()


def _live(con, memory_id: str):
    """The memory, or what replaced it if it was superseded (followed to the live one)."""
    r, seen = get(con, memory_id), set()
    while r is not None and r["superseded_by"] and r["id"] not in seen:
        seen.add(r["id"])
        r = get(con, r["superseded_by"])
    return r


STRETCH_START = "COALESCE(json_extract(details, '$.started'), '')"  # a moment's stretch (docs/stretches.md)


def get_moment(con, session_id: str, at: str | None = None, before: str | None = None):
    """The session's latest live moment, one per stretch (a rewritten one leaves its old moment superseded under
    the same id); with `at`, the one of the stretch that started then; with `before`, the latest from a stretch
    that started earlier. None if there is none."""
    return con.execute(f"SELECT * FROM memories WHERE kind='moment' AND session_id=:sid AND superseded_by IS NULL "
                       f"AND (:at IS NULL OR {STRETCH_START} = :at) AND (:before IS NULL OR {STRETCH_START} < :before) "
                       f"ORDER BY {STRETCH_START} DESC, created DESC LIMIT 1",
                       {"sid": session_id, "at": at, "before": before}).fetchone()


def _candidates(con, kinds, *, jog=False, include_superseded=False, at=None) -> list[sqlite3.Row]:
    """Warm memories of these kinds (cold ones with jog=True). Superseded ones only on request."""
    at = at or now()
    marks = ",".join("?" * len(kinds))
    rows = con.execute(f"SELECT * FROM memories WHERE kind IN ({marks})", kinds).fetchall()
    return [r for r in rows
            if (include_superseded and r["superseded_by"])
            or (not r["superseded_by"] and is_cold(r, at) == jog)]


def _live_facts(con) -> list[sqlite3.Row]:
    """Facts not replaced, warm and cold: what a new fact is checked against for a duplicate."""
    return con.execute("SELECT * FROM memories WHERE kind='fact' AND superseded_by IS NULL").fetchall()


def is_ollama_down(exc: BaseException) -> bool:
    """The error, or one it came from, is Ollama not answering."""
    while exc is not None:
        if isinstance(exc, ConnectionError) or "Failed to connect to Ollama" in str(exc):
            return True
        exc = exc.__cause__ or exc.__context__
    return False


def _rank(rows, q: np.ndarray, limit: int) -> list[tuple[float, sqlite3.Row]]:
    if not rows:
        return []
    m = np.stack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rows])
    sims = m @ q
    order = np.argsort(-sims)[:limit]
    return [(float(sims[i]), rows[i]) for i in order]


def search(con, query: str, *, kinds=("fact", "moment"), limit=5, jog=False,
           include_superseded=False, match=None, at=None, vector=None) -> list[tuple[float, sqlite3.Row]]:
    """Rank memories by similarity to the query. Read-only: logs no uses.

    By default only warm memories are searched; jog=True searches only cold ones.
    Superseded memories are left out of both unless include_superseded is set.
    match: optional row -> bool filter applied before ranking (e.g. moment_filter()).
    vector: the query already embedded (embed(query, query=True)), to search twice for one embedding.
    """
    rows = _candidates(con, kinds, jog=jog, include_superseded=include_superseded, at=at)
    if match is not None:
        rows = [r for r in rows if match(r)]
    if not rows:
        return []
    return _rank(rows, vector if vector is not None else embed(query, query=True), limit)


# ---------- moments by date ----------
# Search compares meaning only, so "recent" or "today" mean nothing to it: once a chat
# moment saved ten minutes earlier was missed by five searches. These filters let `moments`
# narrow by date, source and project, and list newest first with no query at all.

def moment_started(r) -> datetime:
    """When a moment's session started (local time); falls back to created."""
    d = json.loads(r["details"] or "{}")
    return _parse(d.get("started") or r["created"])


def parse_since(since: str, at=None):
    """'today', 'yesterday', or a date / timestamp → local datetime; '' → None. ValueError if unreadable."""
    since = (since or "").strip().lower()
    if not since:
        return None
    base = _parse(at or now()).replace(hour=0, minute=0, second=0, microsecond=0)
    if since == "today":
        return base
    if since == "yesterday":
        return base - timedelta(days=1)
    return _parse(since)


def moment_filter(*, since=None, source="", project=""):
    """A row filter for moments: started on/after `since` (a datetime), source chat/code,
    and project as a case-insensitive piece of the project folder or cwd. Blank means any."""
    source = (source or "").strip().lower()
    project = (project or "").strip().lower()

    def ok(r) -> bool:
        if r["kind"] != "moment":
            return False
        d = json.loads(r["details"] or "{}")
        if source and d.get("source", "").lower() != source:
            return False
        if project and project not in f"{d.get('project', '')} {d.get('cwd', '')}".lower():
            return False
        return since is None or moment_started(r) >= since

    return ok


def latest_moments(con, *, since=None, source="", project="", limit=3) -> list[sqlite3.Row]:
    """Moments newest first, warm and cold alike (a dated listing shouldn't depend on strength).
    Superseded rows are left out. Read-only: browsing by date logs no uses."""
    match = moment_filter(since=since, source=source, project=project)
    rows = [r for r in con.execute("SELECT * FROM memories WHERE kind='moment' AND superseded_by IS NULL")
            if match(r)]
    rows.sort(key=moment_started, reverse=True)
    return rows[:limit]


def search_and_log(con, query: str, *, kinds=("fact", "moment"), limit=5, jog=False, match=None,
                   at=None, vector=None, session: str = "") -> list[tuple[float, sqlite3.Row]]:
    """search(), logged with the session it was shown to. Being found is not a use: on a replay only
    23-41% of found memories were used, so the session names what it used at wrap-up (`wrap_up(used=)`,
    'recall_used'). A jog is the exception: it exists to warm cold memory, so its top USES_PER_SEARCH
    count as a use at once ('jog'), leaving out any under USE_MIN_SCORE.

    The rows returned show each memory as it was found, before any boost.
    """
    at = at or now()
    hits = search(con, query, kinds=kinds, limit=limit, jog=jog, match=match, at=at, vector=vector)
    close = [(s, r) for s, r in hits[:USES_PER_SEARCH] if s >= USE_MIN_SCORE]
    if jog:
        for score, r in close:
            use(con, r["id"], "jog", at=at, score=score, query=query)
    _log_search(query, kinds=kinds, jog=jog, filtered=match is not None, hits=hits, found=bool(close),
                used=len(close) if jog else 0, at=at, session=session)
    return hits


def _log_search(query, *, kinds, jog, filtered, hits, found, used, at, session="") -> None:
    """One line in SEARCH_LOG per search. found=False is a search where nothing in the top USES_PER_SEARCH
    reached USE_MIN_SCORE: the misses the uses table can't show. `shown` holds every memory the search
    returned, so a wrap-up's `used` can be checked against what its session saw. Never fails a search."""
    entry = {"at": at, "query": query, "kinds": list(kinds), "jog": jog, "filtered": filtered,
             "found": found, "used": used, "session": session,
             "top": [{"id": r["id"], "kind": r["kind"], "score": round(s, 3)} for s, r in hits[:5]],
             "shown": [r["id"] for _, r in hits]}
    try:
        with open(SEARCH_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


# ---------- strength and use ----------

def _parse(ts: str) -> datetime:
    """Timestamps are local time. A few migrated ones carry an offset (-07:00): convert those."""
    d = datetime.fromisoformat(ts)
    return d.astimezone().replace(tzinfo=None) if d.tzinfo else d


def days_between(earlier: str, later: str) -> float:
    return (_parse(later) - _parse(earlier)).total_seconds() / 86400


def strength(r, at=None) -> float:
    """Strength at time `at` (0..1): strength × 0.5^(days since last use / half-life).

    Meaningful memories fade too, just very slowly (long half-life). A memory with no
    half-life at all doesn't fade (none are stored that way now). Superseded ones are cold at once (0).
    """
    if "superseded_by" in r.keys() and r["superseded_by"]:
        return 0.0
    if r["half_life"] is None:
        return r["strength"]
    days = max(0.0, days_between(r["last_used"], at or now()))
    return r["strength"] * 0.5 ** (days / r["half_life"])


def half_life_cap(r) -> float:
    """How far use may stretch this memory's half-life."""
    return MEANINGFUL_HALF_LIFE_CAP if "meaningful" in r.keys() and r["meaningful"] else HALF_LIFE_CAP


def is_cold(r, at=None) -> bool:
    return strength(r, at) < COLD_BELOW


def _boosted(r, at, cap=None) -> tuple[float, float | None]:
    """Strength and half-life after one use at `at` (memories, threads and notes alike; notes pass their own
    cap, NOTE_HALF_LIFE_CAP)."""
    s = strength(r, at)
    s += USE_BOOST * (1.0 - s)
    half_life = r["half_life"]
    if half_life is not None and _parse(at).date() != _parse(r["last_used"]).date():
        half_life = min(half_life * HALF_LIFE_STRETCH, max(half_life, cap if cap is not None else half_life_cap(r)))
    return s, half_life


def use(con, memory_id: str, how: str, at=None, score=None, query=None) -> float:
    """Count one use: strength moves USE_BOOST of the way back to 100%, last_used becomes
    `at`, and the use is logged (with its score and query when given). The half-life
    stretches by HALF_LIFE_STRETCH only on the first use of a calendar day: coming up
    again on another day is what makes a memory last, not eight recalls in one sitting
    (when every use stretched it, a 30-day fact reached 769 days in 4 days).
    Returns the new strength. Locked so two processes can't lose each other's boost; inside a caller's
    open transaction it joins that one instead of committing it (_locked)."""
    at = at or now()
    with _locked(con):
        r = get(con, memory_id)
        if r is None:
            raise ValueError(f"No memory has id {memory_id}.")
        s, half_life = _boosted(r, at)
        con.execute("UPDATE memories SET strength=?, half_life=?, last_used=? WHERE id=?",
                    (s, half_life, at, memory_id))
        con.execute("INSERT INTO uses (memory_id, at, how, score, query) VALUES (?,?,?,?,?)",
                    (memory_id, at, how, score, query))
    return s


@contextmanager
def _locked(con):
    """A write transaction taken at once (BEGIN IMMEDIATE), committed at the end, rolled back on error. If the
    caller already has one open, this runs inside it and leaves the commit to the caller, never committing
    the caller's unfinished work. (Other writers here, add_fact, supersede and the rest, still
    commit on their own.)"""
    if con.in_transaction:
        yield
        return
    con.execute("BEGIN IMMEDIATE")
    with con:
        yield


# ---------- open threads ----------
# Open items used to be text inside a moment and never closed, so "what's left?" meant reading
# every moment and guessing. A thread is one item that can be closed (done / dropped). Wrap-ups
# open them from their open_items; a later wrap-up or the `threads` tool closes them. Listing them
# logs no use. An item that comes up again (same thing, similarity >= DUPLICATE_SIMILARITY) counts as
# a use of the open thread instead of a copy. An untouched open thread fades (THREAD_HALF_LIFE) and
# drops off the list once cold, without being marked done.

def get_thread(con, thread_id: str):
    return con.execute("SELECT * FROM threads WHERE id=?", (thread_id,)).fetchone()


def thread_use(con, thread_id: str, how: str = "reinforce", at=None, score=None) -> float:
    """Count one use of a thread (same boost and stretch as memories). Logged in `uses`."""
    at = at or now()
    with _locked(con):
        r = get_thread(con, thread_id)
        s, half_life = _boosted(r, at)
        con.execute("UPDATE threads SET strength=?, half_life=?, last_used=?, updated=? WHERE id=?",
                    (s, half_life, at, now(), thread_id))
        con.execute("INSERT INTO uses (memory_id, at, how, score, query) VALUES (?,?,?,?,NULL)",
                    (thread_id, at, how, score))
    return s


_MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_DUE_ISO = re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)\b")
_DUE_MONTH = re.compile(r"\b(?:(early|mid|late)[ -])?(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|"
                        r"july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.? (20\d\d)\b",
                        re.IGNORECASE)


def due_from_text(text: str) -> str | None:
    """The date a dated reminder is for, from the way wrap-ups write them: 'Around 2026-12-03: ...' gives
    2026-12-03, 'late December 2026' the 20th, 'mid' the 15th, a bare 'Nov 2027' the 1st. The first date in the
    lead wins: the text before its first colon, or its first 40 characters (a date later in the sentence, like
    'bought on 2026-11-17', is history, not a due date). None when there is none ('in a year or two')."""
    text = text or ""
    colon = text.find(":")
    lead = text[:colon] if 0 <= colon <= 60 else text[:40]
    iso, month = _DUE_ISO.search(lead), _DUE_MONTH.search(lead)
    if iso and (not month or iso.start() <= month.start()):
        y, m, d = map(int, iso.groups())
    elif month:
        part, name, y = month.groups()
        y, m, d = int(y), _MONTHS[name[:3].lower()], {"early": 1, "mid": 15, "late": 20}.get((part or "").lower(), 1)
    else:
        return None
    try:
        return datetime(y, m, d).strftime("%Y-%m-%d")
    except ValueError:
        return None


def open_thread(con, text: str, *, project="", source_id=None, session_id=None, origin="wrap_up", at=None):
    """Open a thread, unless an open thread already says nearly the same thing: then that one gets a
    use (it came up again) and no copy is stored. Returns (thread_id, existing_row_or_None, similarity)."""
    text = text.strip()
    at = at or now()
    vec = embed(text)
    rows = con.execute("SELECT * FROM threads WHERE status='open'").fetchall()
    for sim, r in _rank(rows, vec, 1):
        if sim >= DUPLICATE_SIMILARITY:
            thread_use(con, r["id"], at=at, score=sim)
            return r["id"], r, sim
    tid = uuid.uuid4().hex
    con.execute(
        """INSERT INTO threads (id, text, project, status, source_id, session_id, origin, opened, strength,
                                last_used, half_life, embedding, updated, due)
           VALUES (?, ?, ?, 'open', ?, ?, ?, ?, 1.0, ?, ?, ?, ?, ?)""",
        (tid, text, (project or "").strip() or None, source_id, session_id, origin, at, at, THREAD_HALF_LIFE,
         _blob(vec), now(), due_from_text(text)),
    )
    con.commit()
    return tid, None, None


def resolve_thread(con, ref: str):
    """A thread from the short id shown in the list. ValueError with a plain message otherwise."""
    return _resolve_prefix(con, "threads", ref, "thread", "use the id shown by `threads`")


def close_thread(con, ref: str, status: str = "done", *, note="", closed_by=None, at=None):
    """Mark a thread done or dropped. Nothing is deleted. Returns the row as it was before."""
    if status not in ("done", "dropped"):
        raise ValueError(f"A thread can be closed as 'done' or 'dropped', not '{status}'.")
    r = resolve_thread(con, ref)
    if r["status"] != "open":
        raise ValueError(f"That thread is already {r['status']}: {r['text']}")
    con.execute("UPDATE threads SET status=?, closed=?, closed_by=?, note=?, updated=? WHERE id=?",
                (status, at or now(), closed_by, (note or "").strip() or None, now(), r["id"]))
    con.commit()
    return r


def list_threads(con, *, project="", quiet=False, limit=20, at=None) -> list[sqlite3.Row]:
    """Open threads, most recently opened or mentioned first. Cold ones (quiet) are left out unless
    quiet=True, which adds them after the warm ones. Read-only: listing is not a use."""
    at = at or now()
    project = (project or "").strip().lower()
    rows = [r for r in con.execute("SELECT * FROM threads WHERE status='open'")
            if not project or project in (r["project"] or "").lower()]
    warm = [r for r in rows if not is_cold(r, at)]
    cold = [r for r in rows if is_cold(r, at)] if quiet else []
    newest = lambda r: _parse(r["last_used"])  # noqa: E731
    return (sorted(warm, key=newest, reverse=True) + sorted(cold, key=newest, reverse=True))[:limit]


def threads_left_out(con, *, project="", quiet=False, limit=20, at=None) -> tuple[int, int]:
    """What list_threads with the same arguments leaves out: (past the limit, quiet ones hidden because
    quiet=False). The `threads` tool says both, so a capped list never looks complete (once
    38 were open and it showed 20 with no word of the rest)."""
    at = at or now()
    shown_and_more = len(list_threads(con, project=project, quiet=quiet, limit=None, at=at))
    hidden_quiet = 0 if quiet else len(list_threads(con, project=project, quiet=True, limit=None, at=at)) - shown_and_more
    return max(0, shown_and_more - limit), hidden_quiet




def threads_near(con, memory_id: str, *, exclude=(), limit=NEAR_THREADS, min_score=NEAR_THREAD_SCORE):
    """Open threads closest to a moment, for the session that wrote it to judge whether it finished any
    Similarity only says same topic, never done: on a replay the
    closing session ranked its thread in the top 5 about 18 times in 20, but no cutoff told done from
    open. Read-only. Returns [(score, row)]."""
    m = get(con, memory_id)
    if m is None:
        return []
    skip = set(exclude)
    rows = [r for r in con.execute("SELECT * FROM threads WHERE status='open'") if r["id"] not in skip]
    q = np.frombuffer(m["embedding"], dtype=np.float32)
    return [(s, r) for s, r in _rank(rows, q, limit) if s >= min_score]




def facts_near(con, vec: np.ndarray, *, exclude=(), sessions=(), decided_only=False,
               limit=NEAR_FACTS, min_score=NEAR_FACT_SCORE):
    """Live facts (warm or cold, not superseded) closest to a new fact or decision, for the session
    that wrote it to judge whether it makes one wrong.
    Similarity says same topic, never contradiction: replayed on 38 replaced facts, the
    replaced one was the new one's nearest 27 times, but at 0.75 a quarter of facts that replaced
    nothing also had a neighbor that close. Facts from the same session are left out (it knows them).
    Read-only. Returns [(score, row)]."""
    skip, mine = set(exclude), {s for s in sessions if s}
    rows = [r for r in con.execute("SELECT * FROM memories WHERE kind='fact' AND superseded_by IS NULL")
            if r["id"] not in skip and r["session_id"] not in mine
            and (not decided_only or r["status"] == "decided")]
    return [(s, r) for s, r in _rank(rows, vec, limit) if s >= min_score]


def live_lessons(con) -> list[sqlite3.Row]:
    return sorted((r for r in _live_facts(con) if r["status"] == "lesson"), key=lambda r: r["created"])


def conversation(con, r) -> str:
    """The conversation a fact or moment was said in. A wrap-up from an older version filed its moment
    and facts under 'wrap-<time>', while `remember` in the same Code session used the session's own id;
    the wrap-up moment knows both."""
    if (r["session_id"] or "").startswith("wrap-") and (r["kind"] == "moment" or r["source_id"]):
        m = r if r["kind"] == "moment" else get(con, r["source_id"])
        code = json.loads(m["details"] or "{}").get("code_session") if m and m["details"] else None
        if code:
            return code
    return r["session_id"] or ""


def other_conversation(con, r, mine) -> bool:
    """Said outside these conversations (`mine`: the ids a new fact's own conversation goes by)."""
    return r["session_id"] not in mine and conversation(con, r) not in mine


def lessons_repeated(con, vec: np.ndarray, *, exclude=(), sessions=(), min_score=REPEAT_LESSON_SCORE):
    """Live lessons from other conversations that a new lesson says again: the same mistake made again, so
    the lesson isn't sticking. Lessons from the same conversation
    are left out: two lessons written about one slip are a duplicate, not a repeat. Read-only.
    Returns [(score, row)]."""
    skip, mine = set(exclude), {s for s in sessions if s}
    rows = [r for r in live_lessons(con) if r["id"] not in skip]
    return [(s, r) for s, r in _rank(rows, vec, len(rows))  # rank first: few pass the score, so few lookups
            if s >= min_score and other_conversation(con, r, mine)]


def repeat_pairs(con, ids) -> list[tuple[str, str]]:
    """Every two of these lessons as (newer, older): the links link_repeats makes (and undo takes back)."""
    rows = sorted((get(con, i) for i in ids), key=lambda r: r["created"])
    return [(newer["id"], older["id"]) for i, older in enumerate(rows) for newer in rows[i + 1:]]


def link_repeats(con, ids, reason: str) -> None:
    """Link every two of these lessons as 'repeats' (newer -> older), in one commit."""
    for newer, older in repeat_pairs(con, ids):
        link(con, newer, older, "repeats", reason, commit=False)
    con.commit()


def linked_repeats(con, ids) -> bool:
    """True if every two of these memories are already linked as repeats (either way)."""
    ids = list(ids)
    marks = ",".join("?" * len(ids))
    pairs = {(r["a"], r["b"]) for r in con.execute(
        f"SELECT a, b FROM links WHERE kind='repeats' AND a IN ({marks}) AND b IN ({marks})", ids + ids)}
    return all((a, b) in pairs or (b, a) in pairs for i, a in enumerate(ids) for b in ids[i + 1:])


def format_near_fact(r) -> str:
    bits = [b for b in (r["status"], r["created"][:10]) if b]
    return f"  close to: {r['text']}  ({', '.join(bits)}, id {r['id'][:SHORT_ID]})"


def format_thread(r, at=None) -> str:
    bits = [r["project"]] if r["project"] else []
    bits.append(f"opened {r['opened'][:10]}")
    if r["due"]:
        bits.append(f"due {r['due']}")
    if r["last_used"][:10] != r["opened"][:10]:
        bits.append(f"last mentioned {r['last_used'][:10]}")
    if r["status"] == "open" and is_cold(r, at):
        bits.append("quiet")
    if r["status"] != "open":
        bits.append(f"{r['status']} {(r['closed'] or '')[:10]}")
    return f"- {r['text']}  ({', '.join(bits)}, id {r['id'][:SHORT_ID]})"


# ---------- the review queue ----------
# Each change the stretch step and the night make is recorded here first and applied at once (apply_now,
# docs/changes.md): the row carries the one action applied, through the same code the tools use, and an
# undone or rejected one is never made again. Older rows waited for a night judge; an open
# one left from then can still be decided with `review`; unanswered ones expire after REVIEW_DAYS.

# keep_pass: a stretch's facts (stretch_facts.py); the stored name is from when a separate pass wrote them.
REVIEW_KINDS = ("merge", "thread_closure", "contradiction", "keep_pass", "repeat")


def resolve_memory(con, ref: str, *, kind=None, live=True):
    """A moment or fact from its id or a short prefix (as shown in recall). ValueError otherwise."""
    r = _resolve_prefix(con, "memories", ref, "memory", "use at least 6 characters")
    if kind and r["kind"] != kind:
        raise ValueError(f"{ref} is a {r['kind']}, not a {kind}.")
    if live and r["superseded_by"]:
        raise ValueError(f"{ref} was already replaced: {gist(r['text'], 100)}")
    return r


def _fact_spec(f) -> dict:
    if not isinstance(f, dict) or not (f.get("text") or "").strip():
        raise ValueError("each fact needs a text")
    return {"text": f["text"].strip(), "who": _clean(f.get("who"), WHO) or "",
            "status": _clean(f.get("status"), STATUS) or "", "tier": (f.get("tier") or "").strip(),
            "meaningful": bool(f.get("meaningful"))}


def _check_action(con, kind: str, action: dict) -> dict:
    """The action as stored: checked against the store, short ids made full. ValueError if it can't apply."""
    if not isinstance(action, dict):
        raise ValueError("action must be an object")
    if kind == "merge":
        keep, drop = resolve_memory(con, action.get("keep", "")), resolve_memory(con, action.get("drop", ""))
        if keep["id"] == drop["id"]:
            raise ValueError("merge needs two different memories")
        if keep["kind"] != drop["kind"]:
            raise ValueError("merge needs two moments or two facts, not one of each")
        return {"keep": keep["id"], "drop": drop["id"]}
    if kind == "thread_closure":
        t = resolve_thread(con, action.get("thread", ""))
        if t["status"] != "open":
            raise ValueError(f"that thread is already {t['status']}")
        status = action.get("status") or "done"
        if status not in ("done", "dropped"):
            raise ValueError("status must be 'done' or 'dropped'")
        return {"thread": t["id"], "status": status, "note": (action.get("note") or "").strip()}
    if kind == "contradiction":
        old = resolve_memory(con, action.get("old", ""), kind="fact")
        if action.get("new"):
            new = resolve_memory(con, action["new"], kind="fact")
            if new["id"] == old["id"]:
                raise ValueError("old and new are the same fact")
            return {"old": old["id"], "new": new["id"]}
        spec = _fact_spec({"text": action.get("text"), "who": action.get("who"), "status": action.get("status")})
        return {"old": old["id"], "text": spec["text"], "who": spec["who"], "status": spec["status"],
                "model": (action.get("model") or "").strip()}  # who wrote the new text, as for a stretch's facts
    if kind == "keep_pass":
        facts = action.get("facts") or []
        if not 1 <= len(facts) <= REVIEW_MAX_FACTS:
            raise ValueError(f"keep_pass needs 1 to {REVIEW_MAX_FACTS} facts")
        moment = resolve_memory(con, action["moment"], kind="moment")["id"] if action.get("moment") else ""
        return {"facts": [_fact_spec(f) for f in facts], "moment": moment,
                "model": (action.get("model") or "").strip()}
    if kind == "repeat":
        ids = sorted({resolve_memory(con, i, kind="fact")["id"] for i in action.get("lessons") or []})
        if len(ids) < 2:
            raise ValueError("repeat needs at least two different lessons")
        mistake = (action.get("mistake") or "").strip()
        if not mistake:
            raise ValueError("repeat needs the mistake, in a few words")
        return {"lessons": ids, "mistake": mistake}
    raise ValueError(f"Unknown kind '{kind}'. Kinds: {', '.join(REVIEW_KINDS)}.")


def _resolve_cite(con, ref: str) -> str:
    try:
        return resolve_memory(con, ref, live=False)["id"]
    except ValueError:
        return resolve_thread(con, ref)["id"]


def propose(con, kind: str, action: dict, *, cites=(), reason="", source="finder", at=None):
    """Put one proposal in the review queue. Returns (id, created). An identical proposal that is open or
    was rejected is not added again (created=False, its id returned): a finder runs every night."""
    action = _check_action(con, kind, action)
    payload = _payload(action)
    old = _known_proposal(con, kind, payload)
    if old:
        return old, False
    rid = _record(con, kind, action, cites=cites, reason=reason, source=source, at=at)
    con.commit()
    return rid, True


def _record(con, kind: str, action: dict, *, cites, reason, source, at) -> str:
    """Insert one open review row for a checked action, uncommitted: its id."""
    rid = uuid.uuid4().hex
    con.execute("INSERT INTO review (id, kind, payload, status, created, cites, reason, source) "
                "VALUES (?, ?, ?, 'open', ?, ?, ?, ?)",
                (rid, kind, _payload(action), at or now(), json.dumps([_resolve_cite(con, c) for c in cites]),
                 (reason or "").strip(), source))
    return rid


def _payload(action: dict) -> str:
    return json.dumps(action, sort_keys=True, ensure_ascii=False)


def _known_proposal(con, kind: str, payload: str) -> str | None:
    row = con.execute("SELECT id FROM review WHERE kind=? AND payload=? AND status IN ('open', 'rejected')",
                      (kind, payload)).fetchone()
    return row["id"] if row else None


def made_before(con, kind: str, action: dict) -> bool:
    """Whether apply_now would pass this change by: made, refused or undone before (any row but an expired
    or failed one), or no longer applying. A repeat is the same change when it links the same lessons, whatever the
    mistake is called that night (_check_action stores them sorted)."""
    try:
        action = _check_action(con, kind, action)
    except ValueError:
        return True
    return _made_before(con, kind, action)


def _made_before(con, kind: str, action: dict) -> bool:
    if kind == "repeat":
        return con.execute("SELECT 1 FROM review WHERE kind='repeat' AND status NOT IN ('expired', 'failed') "
                           "AND json_extract(payload, '$.lessons') = json(?)",
                           (json.dumps(action["lessons"]),)).fetchone() is not None
    return con.execute("SELECT 1 FROM review WHERE kind=? AND payload=? AND status NOT IN ('expired', 'failed')",
                       (kind, _payload(action))).fetchone() is not None


def _review_cutoff(at) -> str:
    return (_parse(at or now()) - timedelta(days=REVIEW_DAYS)).strftime("%Y-%m-%dT%H:%M:%S")


def expire_reviews(con, at=None) -> int:
    at = at or now()
    n = con.execute("UPDATE review SET status='expired', decided=? WHERE status='open' AND created < ?",
                    (at, _review_cutoff(at))).rowcount
    con.commit()
    return n


def count_open_reviews(con, at=None) -> int:
    """Open, unexpired proposals. Read-only (the wake note uses it)."""
    return con.execute("SELECT COUNT(*) FROM review WHERE status='open' AND created >= ?",
                       (_review_cutoff(at),)).fetchone()[0]


def open_reviews(con, at=None) -> list[sqlite3.Row]:
    expire_reviews(con, at)
    return con.execute("SELECT * FROM review WHERE status='open' ORDER BY created, id").fetchall()


def resolve_review(con, ref: str):
    return _resolve_prefix(con, "review", ref, "proposal", "use the id shown by `review`")


def _label(con, mid: str) -> str:
    r = get(con, mid)
    if r is None:
        t = get_thread(con, mid)
        return f"thread \"{_short(t['text'], 100)}\" ({t['status']})" if t else f"(missing {mid[:SHORT_ID]})"
    gone = ", already replaced" if r["superseded_by"] else ""
    if r["kind"] == "moment":
        return f"moment \"{r['title']}\" ({_date(r)}, id {mid[:SHORT_ID]}{gone})"
    return f"fact \"{_short(r['text'], 120)}\" (id {mid[:SHORT_ID]}{gone})"


def _would(con, kind: str, a: dict) -> str:
    if kind == "merge":
        return f"keep {_label(con, a['keep'])}; retire {_label(con, a['drop'])} as a duplicate."
    if kind == "thread_closure":
        return f"close {_label(con, a['thread'])} as {a['status']}" + (f" ({a['note']})" if a["note"] else "") + "."
    if kind == "contradiction":
        if "new" in a:
            return f"retire {_label(con, a['old'])} in favour of {_label(con, a['new'])}."
        return f"replace {_label(con, a['old'])} with \"{a['text']}\"."
    if kind == "keep_pass":
        src = f" from {_label(con, a['moment'])}" if a.get("moment") else ""
        return f"save {len(a['facts'])} fact(s){src}: " + "; ".join(f"\"{f['text']}\"" for f in a["facts"])
    if kind == "repeat":
        return (f"link {len(a['lessons'])} lessons as one mistake made again ({a['mistake']}): "
                + "; ".join(_label(con, i) for i in a["lessons"]) + ". Then Claude puts a stronger fix in place.")
    return "(unknown kind)"


def format_review(con, r, at=None) -> str:
    a = json.loads(r["payload"])
    in_action = {v for v in a.values() if isinstance(v, str)}
    cites = [c for c in json.loads(r["cites"] or "[]") if c not in in_action]
    left = REVIEW_DAYS - days_between(r["created"], at or now())
    lines = [f"- {r['id'][:SHORT_ID]}  {r['kind']}, proposed {r['created'][:10]} by {r['source'] or '?'}"
             f" (expires in {max(0, round(left))} days): {r['reason'] or '(no reason given)'}",
             f"  Would: {_would(con, r['kind'], a)}"]
    if cites:
        lines.append("  Cites: " + "; ".join(_label(con, c) for c in cites))
    if r["judged"]:
        view = {"approve": "would approve", "reject": "would reject"}.get(r["judged"], r["judged"])
        lines.append(f"  The night judge {view}: {r['judge_why'] or '(no reason given)'}"
                     + (f" Fix: {r['judge_fix']}" if r["judge_fix"] else ""))
    return "\n".join(lines)


def _restore_step(r) -> dict:
    """Undo step: put a fact an approval strengthened back as it was (its uses stay in the log, but count no
    more toward its strength)."""
    return {"restore": r["id"], "strength": r["strength"], "half_life": r["half_life"],
            "last_used": r["last_used"], "meaningful": r["meaningful"]}


def _has_link(con, a: str, b: str, kind: str) -> bool:
    return con.execute("SELECT 1 FROM links WHERE a=? AND b=? AND kind=?", (a, b, kind)).fetchone() is not None


def _replacement_undo(old_id: str, new_id: str, *, made=False, existing=None, added_link=None) -> list[dict]:
    """Undo steps for `old_id` replaced by `new_id`, the one shape for every path (a merge, a contradiction,
    sort_fact, remember with replaces): the old memory live again unless replaced since ("was"); a fact made
    for it cold behind it (never deleted); a fact strengthened instead back as it was; the link it added gone."""
    return ([{"unsupersede": old_id, "was": new_id}] + ([{"supersede": new_id, "by": old_id}] if made else [])
            + ([_restore_step(existing)] if existing is not None else [])
            + ([{"unlink": [new_id, old_id, added_link]}] if added_link else []))


def _apply(con, r, at) -> tuple[str, list[dict]]:
    """Carry out an approved proposal: (the message, the steps that take it back, for undo_change). Each branch
    records the inverse of what it does, read just before doing it."""
    a, kind, why = json.loads(r["payload"]), r["kind"], f"approved proposal {r['id'][:SHORT_ID]}"
    if kind == "merge" or (kind == "contradiction" and "new" in a):
        new, old, link_kind = (a["keep"], a["drop"], "duplicate") if kind == "merge" else (a["new"], a["old"], "corrects")
        new, old = resolve_memory(con, new)["id"], resolve_memory(con, old)["id"]
        undo = _replacement_undo(old, new, added_link=None if _has_link(con, new, old, link_kind) else link_kind)
        supersede(con, old, new, r["reason"] or why, link_kind=link_kind)
        if kind == "merge":
            return f"Merged: kept {_label(con, new)}, retired the duplicate.", undo
        return (f"Replaced: \"{_short(get(con, old)['text'], 120)}\" now points to "
                f"\"{_short(get(con, new)['text'], 120)}\".", undo)
    if kind == "thread_closure":
        t = close_thread(con, a["thread"], a["status"], note=a["note"] or r["reason"] or why, at=at)
        return f"Closed ({a['status']}): {t['text']}", [{"reopen_thread": t["id"]}]
    if kind == "contradiction":
        fid, old, existing = replace_fact(con, a["old"], a["text"], who=a["who"], status=a["status"],
                                          origin="review", reason=r["reason"] or why, at=at,
                                          model=a.get("model"), model_from="stated" if a.get("model") else None)
        undo = _replacement_undo(old["id"], fid, made=existing is None, existing=existing,
                                 added_link="corrects" if existing is None else None)
        return f"Replaced: \"{_short(old['text'], 120)}\" with \"{a['text']}\".", undo
    if kind == "keep_pass":
        # The session the facts were said in, and the moment that covers it now (a merge may have retired it).
        said, m = (get(con, a["moment"]), _live(con, a["moment"])) if a.get("moment") else (None, None)
        vecs = [embed(f["text"].strip()) for f in a["facts"]]  # all first: if Ollama fails, nothing is half-saved
        said_on = _date(said) if said else None  # the stretch's own day, not the day it was read
        out, undo, seen = [], [], set()
        for f, vec in zip(a["facts"], vecs):
            fid, existing, sim = add_or_reinforce(
                con, f["text"], who=f["who"], status=f["status"], tier=f["tier"], meaningful=f["meaningful"],
                source_id=m["id"] if m else None, session_id=said["session_id"] if said else None,
                origin="keep_pass" if r["source"] == "keep_pass" else "review",
                at=at, model=a.get("model"), model_from="stated" if a.get("model") else None, vec=vec,
                as_of=said_on)
            if fid not in seen:  # only the first touch: a later one in this pass would restore what it made
                seen.add(fid)
                undo.append(_restore_step(existing) if existing else {"fade": fid})
            out.append(f"Already known, strengthened: {existing['text']}" if existing else f"Saved: {f['text']}")
        return "\n".join(out), undo
    if kind == "repeat":
        for i in a["lessons"]:
            resolve_memory(con, i, kind="fact")  # each still live, or it no longer applies
        have = {(x["a"], x["b"]) for x in con.execute("SELECT a, b FROM links WHERE kind='repeats'")}
        undo = [{"unlink": [n, o, "repeats"]} for n, o in repeat_pairs(con, a["lessons"])
                if (n, o) not in have]  # only links this approval adds
        link_repeats(con, a["lessons"], f"{a['mistake']} ({why})")
        return (f"Linked {len(a['lessons'])} lessons as a repeat: {a['mistake']}. " + REPEAT_ESCALATE), undo
    raise ValueError(f"Unknown kind '{kind}'.")


# What a repeated lesson calls for (how-we-work, "While working"). Shown by remember,
# wrap_up and an approved repeat proposal.
REPEAT_ESCALATE = ("A lesson that repeats isn't sticking: pick a stronger fix (a guard such as a test, a script "
                   "check or a .gitattributes; a rule in the project's AGENTS.md; or a line in how-we-work), put it "
                   "in place and tell the user. Ask first for hooks, global settings and changes on the other machine.")


def decide_review(con, ref: str, approve: bool, *, note="", at=None) -> str:
    """Approve (apply its action) or reject one open proposal. ValueError if it's not open or its action
    no longer applies (then it stays open, so it can be rejected)."""
    return _decide(con, ref, approve, note=note, at=at)[0]


def _decide(con, ref: str, approve: bool, *, note="", at=None) -> tuple[str, list[dict]]:
    """decide_review, also returning what takes an approval back (empty for a reject)."""
    at = at or now()
    expire_reviews(con, at)
    r = resolve_review(con, ref)
    if r["status"] != "open":
        raise ValueError(f"Proposal {r['id'][:SHORT_ID]} is already {r['status']}.")
    undo = []
    if approve:
        try:
            msg, undo = _apply(con, r, at)
        except ValueError as e:
            raise ValueError(f"Proposal {r['id'][:SHORT_ID]} no longer applies ({e}); reject it instead.") from e
    else:
        msg = f"Rejected: {_would(con, r['kind'], json.loads(r['payload']))}"
    con.execute("UPDATE review SET status=?, decided=?, note=? WHERE id=?",
                ("approved" if approve else "rejected", at, (note or "").strip() or None, r["id"]))
    con.commit()
    return msg, undo


# ---------- changes applied at once (docs/changes.md) ----------
# What the stretch step and the night find (a stretch's facts, lessons made again, a resumed session's
# second moment) is applied at once through _decide (the same code a live review's yes runs) and logged in
# `changes` with the steps that take it back. No second model call decides it. Nothing is deleted either way.

CHANGES_SHOWN_DAYS = 7  # `review` lists the changes this far back: the weekly look
# The one guard on the user's own facts once nothing waits for them: the still-true pass's prompt carries
# it ({user} is filled by config.for_user).
USER_DECISIONS_RULE = ("A fact holding {user}'s own words or decision changes only when newer memory shows {user} "
                       "themselves changed it, never on something Claude merely said.")
FIX_PROJECT = WAKE_HOME_PROJECT  # where a repeat's fix thread shows: the night line is there too


def apply_now(con, kind: str, action: dict, *, why: str, source: str, model=None, cites=(), at=None) -> str | None:
    """Record one change and apply it at once, logged in `changes` with its undo. None if the same change was
    made or undone before (the night runs every night; an undone one stays undone). Raises ValueError, with
    nothing recorded, if it no longer applies (a memory it names was replaced since). Any failure while
    applying is raised too, its row marked `failed`, so a later try can make it. A repeat also opens or
    joins the thread for the stronger fix a live session puts in place (_repeat_thread)."""
    at = at or now()
    action = _check_action(con, kind, action)  # ValueError if it no longer applies: nothing is recorded
    if _made_before(con, kind, action):
        return None  # made, refused or undone before: never twice
    what = _would(con, kind, action)
    rid = _record(con, kind, action, cites=cites, reason=why, source=source, at=at)
    try:
        msg, undo = _decide(con, rid, True, note=f"applied at once by {source}", at=at)
    except Exception as e:  # Ollama or the disk failed mid-way: marked failed, so a later try can make it
        con.rollback()
        con.execute("UPDATE review SET status='failed', decided=?, note=? WHERE id=?",
                    (at, f"failed while applying: {type(e).__name__}: {e}", rid))  # _decide may have committed it
        con.commit()
        raise
    # logged at once: nothing after this can leave an applied change without its undo
    cid = _log_change(con, at, rid, "approved", what, why, model, undo)
    con.commit()
    if kind == "repeat":
        step = _repeat_thread(con, action, source=source, at=at)
        con.execute("UPDATE changes SET undo=? WHERE id=?", (json.dumps(undo + [step]), cid))
        con.commit()
    return msg


def _fix_threads(con, lessons) -> list[tuple]:
    """The fix threads earlier repeats opened or joined that share a lesson with `lessons`, or with an
    earlier repeat group that shares one with them, from the change log: [(thread row, how many lessons
    shared)]. The one hop bridges a group whose own thread was dropped as a duplicate: its lessons may meet
    the open thread's only through it. A repeat change names its thread in its undo steps (`drop_thread`
    when it opened it, `fix_thread` when it joined it); an undone change counts no more."""
    groups, per = [], {}
    for r in con.execute("SELECT r.payload, c.undo FROM changes c JOIN review r ON r.id = c.review_id "
                         "WHERE r.kind = 'repeat' AND c.undone IS NULL"):
        ids = set(json.loads(r["payload"]).get("lessons") or [])
        groups.append(ids)
        for tid in (s.get("drop_thread") or s.get("fix_thread") for s in json.loads(r["undo"] or "[]")):
            if tid:
                per.setdefault(tid, set()).update(ids)
    want = set(lessons)
    want = want.union(*(g for g in groups if g & want))
    out = []
    for tid, ids in per.items():
        t = get_thread(con, tid)
        if t is not None and want & ids:
            out.append((t, len(want & ids)))
    return out


def _repeat_thread(con, action: dict, *, source: str, at: str) -> dict:
    """The thread a linked repeat asks a live session to fix it in (it shows in memory-layer's wake note).
    A repeat sharing a lesson with an open fix thread joins it (one more use), so one mistake has one thread
    however its wording shifts from night to night. Otherwise a new thread opens; when a fix for the same
    lessons was made and closed before, it says that fix didn't hold. Returns the step `changes` keeps:
    `drop_thread` (undo drops it) or `fix_thread` (joined: undo leaves it, only the use was this change's)."""
    found = _fix_threads(con, action["lessons"])
    live = sorted((x for x in found if x[0]["status"] == "open"), key=lambda x: (-x[1], x[0]["opened"]))
    if live:
        thread_use(con, live[0][0]["id"], at=at)
        return {"fix_thread": live[0][0]["id"]}
    text = f"Put a stronger fix in place for a mistake made again: {action['mistake'].rstrip('.')}."
    held = [t for t, _ in found if t["status"] == "done" and t["closed"]]
    if held:
        last = max(held, key=lambda t: t["closed"])
        made = f" ({last['note'].strip()[:160]})" if (last["note"] or "").strip() else ""
        text += (f" The fix closed on {last['closed'][:10]}{made} didn't hold: pick a stronger kind of fix "
                 "than that one.")
    tid, existing, _ = open_thread(con, text, project=FIX_PROJECT, origin=source, at=at)
    return {"fix_thread": tid} if existing is not None else {"drop_thread": tid}


def _log_change(con, at, review_id, action, what, why, model, undo) -> str:
    """One row in `changes`, uncommitted (the caller's transaction): its id."""
    cid = uuid.uuid4().hex
    con.execute("INSERT INTO changes (id, at, review_id, action, what, why, model, undo) VALUES (?,?,?,?,?,?,?,?)",
                (cid, at, review_id, action, what, why, model, json.dumps(undo)))
    return cid


def change_setting(con, name: str, value, *, why="", model=None, at=None) -> tuple[str, str]:
    """Set (value None: unset) one setting in settings.toml, checked as the loader checks it, and log it in
    `changes` with its undo, as every change is: `review` lists it, review(undo=[id]) takes it back.
    A key with `fixed` set isn't changed here. Returns (change id, what changed: "push.max: 3 → 5").
    ValueError if it won't do (nothing changed, nothing logged)."""
    s = settings.SCHEMA.get(name)
    if s is None:
        raise ValueError(f"`{name}` isn't a setting (`settings` lists them)")
    if s.fixed:
        raise ValueError(f"`{name}` isn't changed here: {s.fixed}")
    if value is not None:
        value, error = settings._check(name, value)
        if error:
            raise ValueError(f"`{name}` {error}")
    shown = lambda v: "its default" if v is None else repr(v)  # noqa: E731
    old = settings.in_file(name)
    what = f"{name}: {shown(old)} → {shown(value)}"
    with con:  # the row, then the file, in one transaction: no change in the file without its undo
        cid = _log_change(con, at or now(), "", "setting", what, why, model,
                          [{"setting": name, "was": old, "now": value}])
        settings.write(name, value)
    return cid, what


# How a fact reads when it holds how something stands rather than what happened (docs/sorting.md):
# 5 of the 13 facts labelled stale when pushed read this way (2 more had a state status; the rest were mostly
# reversed decisions). `remember` and `wrap_up` note it; the still-true pass reads them.
SNAPSHOT_WORDING = re.compile(r"^(Since|As of)\b|\bas of 20\d\d-\d\d-\d\d|\b(is|are) now\b|\bcurrently\b", re.I)
SNAPSHOT_NOTE = ("This reads as how something stands now, which goes stale without anyone noticing. If it fits, say "
                 "what happened and when (\"on 12-02 X moved to Y\"), or point to where the live state is (a file, "
                 "a command, a tool), and `remember` again with replaces=<its id>.")


def snapshot_worded(text: str, status=None) -> bool:
    """Whether a fact reads as a snapshot of current state (lessons don't: they are rules, not states)."""
    return status != "lesson" and bool(SNAPSHOT_WORDING.search(text))


def sort_fact(con, ref: str, *, text="", by="", status=None, why="", model=None, at=None) -> tuple[str, str]:
    """Claude's sorting of a stored fact (docs/sorting.md), logged in `changes` with its undo like
    every change: `text` rewrites it (a state claim gone stale becomes the dated history that stays true; the
    old fact goes cold, linked; `status` if it changed, say an open question now settled), or `by` retires it in favour of a live fact that already says what came of it.
    Nothing is deleted. Returns (change id, the live fact's id). ValueError if it won't do (nothing changed)."""
    at = at or now()
    old = resolve_fact(con, ref)  # refuses a fact already replaced
    if bool(text) == bool(by):
        raise ValueError("Give either text (a rewrite) or by (the fact that settles it).")
    if by:
        new = resolve_fact(con, by)
        if new["id"] == old["id"]:
            raise ValueError("A fact can't be settled by itself.")
        supersede(con, old["id"], new["id"], why, commit=False)
        new_id, made, existing = new["id"], False, None
    else:
        new_id, _, existing = replace_fact(con, old["id"], text, who=old["who"], status=status or old["status"],
                                           origin="sorting", reason=why, at=at, model=model)
        made = existing is None
    return log_replacement(con, old, new_id, made, why, existing=existing, model=model, at=at), new_id


def log_replacement(con, old, new_id: str, made: bool, why: str, *, existing=None, action="sorted", model=None,
                    at=None) -> str:
    """Log fact `old` replaced by `new_id` in `changes` (`made`: the replacement is a fact made for it;
    `existing`: the live fact it landed on instead, as it was), with _replacement_undo's steps. Its id."""
    undo = _replacement_undo(old["id"], new_id, made=made, existing=existing,
                             added_link="corrects" if made else None)
    with con:
        return _log_change(con, at or now(), "", action, f"{old['text'][:120]} → {new_id[:SHORT_ID]}", why, model, undo)


def resolve_change(con, ref: str):
    return _resolve_prefix(con, "changes", ref, "change", "use the id shown by `review`")


def undo_change(con, ref: str, *, note="", at=None) -> str:
    """Take back one change (the stretch step's, the night's, a sort or a settings change): its steps run in one transaction. An undone
    reject reopens the proposal (with a fresh REVIEW_DAYS); an undone approval leaves the proposal rejected,
    so the night never proposes it again. A setting goes back to what the file had, unless it was changed
    again since."""
    at = at or now()
    ref, _, item = ref.partition(":")
    c = resolve_change(con, ref)
    if c["undone"]:
        raise ValueError(f"Change {c['id'][:SHORT_ID]} was already undone on {c['undone'][:16]}.")
    why = (note or "").strip() or f"undone by {USER_NAME}"
    steps = json.loads(c["undo"])
    if item:
        return _undo_note_item(con, c, steps, item, why, at)
    note_undo = _note_items_undone(con, [s for s in steps if "note_item" in s and not s.get("undone")])  # ValueError before anything moves
    from memory_layer import notes  # notes imports this module
    with _locked(con):  # one transaction: a note's revision and the rest
        for r, body, rows in note_undo:
            notes.rewrite(con, r["path"], body, rev=r["rev"], at=at, rows=rows,
                          reason=f"undo of change {c['id'][:SHORT_ID]}: {why}")
        for step in steps:
            if "unsupersede" in step:
                if not con.execute("UPDATE memories SET superseded_by=NULL, updated=? WHERE id=? AND superseded_by=?",
                                   (now(), step["unsupersede"], step["was"])).rowcount:
                    raise ValueError(f"{step['unsupersede'][:SHORT_ID]} was replaced again since; undo it by hand "
                                     "(`recall` shows what replaced it).")
            elif "supersede" in step:  # a fact sort_fact made goes cold behind the one it replaced
                con.execute("UPDATE memories SET superseded_by=?, updated=? WHERE id=? AND superseded_by IS NULL",
                            (step["by"], now(), step["supersede"]))
            elif "fade" in step:  # a fact an approval saved goes cold, never deleted
                con.execute("UPDATE memories SET strength=0, updated=? WHERE id=?", (now(), step["fade"]))
            elif "restore" in step:  # a fact an approval strengthened, back as it was
                con.execute("UPDATE memories SET strength=?, half_life=?, last_used=?, meaningful=?, updated=? "
                            "WHERE id=?", (step["strength"], step["half_life"], step["last_used"],
                                           step["meaningful"], now(), step["restore"]))
            elif "unlink" in step:
                con.execute("DELETE FROM links WHERE a=? AND b=? AND kind=?", step["unlink"])
            elif "reopen_thread" in step:
                con.execute("UPDATE threads SET status='open', closed=NULL, closed_by=NULL, note=NULL, updated=? "
                            "WHERE id=?", (now(), step["reopen_thread"]))
            elif "setting" in step:  # what the file had goes back as it was, checked or not
                if settings.in_file(step["setting"]) != step["now"]:
                    raise ValueError(f"`{step['setting']}` was changed again since; change it with `settings`.")
                settings.write(step["setting"], step["was"])
            # a `fix_thread` step only names the thread a repeat joined: its one use stays
            elif "drop_thread" in step:
                con.execute("UPDATE threads SET status='dropped', closed=?, note=?, updated=? WHERE id=? AND status='open'",
                            (at, f"the change that opened it was undone: {why}", now(), step["drop_thread"]))
        if c["action"] == "approved":
            con.execute("UPDATE review SET status='rejected', note=? WHERE id=?", (f"undone: {why}", c["review_id"]))
        elif c["action"] == "rejected":
            con.execute("UPDATE review SET status='open', decided=NULL, created=?, note=? WHERE id=?",
                        (at, f"reopened: {why}", c["review_id"]))
        con.execute("UPDATE changes SET undone=? WHERE id=?", (at, c["id"]))
    return f"Undone: {c['what']}" + (" The proposal is open again." if c["action"] == "rejected" else "")


def _note_items(steps) -> list[dict]:
    """A stretch's Open-list edit steps in the order it made them (`review` numbers them from 1)."""
    return [s for s in steps if "note_item" in s][::-1]


def _undo_note_item(con, c, steps, item: str, why: str, at: str) -> str:
    """One item of a stretch's Open-list edits taken back (`id:n`), so a wrong item goes without a right one
    from the same stretch. The change is marked undone once all its items are."""
    items, cid = _note_items(steps), c["id"][:SHORT_ID]
    if not items:
        raise ValueError(f"Change {cid} is taken back whole: undo=['{cid}'].")
    if not item.isdigit() or not 1 <= int(item) <= len(items):
        raise ValueError(f"Change {cid} has items 1 to {len(items)}.")
    step = items[int(item) - 1]
    if step.get("undone"):
        raise ValueError(f"Item {item} of change {cid} was already undone on {step['undone'][:16]}.")
    note_undo = _note_items_undone(con, [step])  # ValueError before anything moves
    step["undone"] = at
    from memory_layer import notes  # notes imports this module
    with _locked(con):
        for r, body, rows in note_undo:
            notes.rewrite(con, r["path"], body, rev=r["rev"], at=at, rows=rows,
                          reason=f"undo of item {item} of change {cid}: {why}")
        con.execute("UPDATE changes SET undo=?, undone=? WHERE id=?",
                    (json.dumps(steps), at if all(s.get("undone") for s in items) else None, c["id"]))
    return f"Undone: item {item} of change {cid} ({step['note_item']}): {step['op']} {(step['now'] or step['was'])[:80]}"


def _note_items_undone(con, steps) -> list[tuple]:
    """A stretch's Open-list edits taken back (open_edits.undo), per note: (note, its body undone, its sections
    embedded), all worked out before the write lock. ValueError if an item it wrote was changed since."""
    from memory_layer import notes, open_edits  # both import this module
    out = []
    for path in dict.fromkeys(s["note_item"] for s in steps):
        r = notes.get(con, path)
        if r is None or r["removed"]:
            raise ValueError(f"{path} is gone; nothing to take back (`notes_history` shows it).")
        body = r["body"]
        for step in (s for s in steps if s["note_item"] == path):
            body = open_edits.undo(body, step)
        if body != r["body"]:
            out.append((r, body, notes.prepare(con, r, body)))
    return out


def recent_changes(con, days=CHANGES_SHOWN_DAYS, at=None) -> list[sqlite3.Row]:
    since = (_parse(at or now()) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    return con.execute("SELECT * FROM changes WHERE at >= ? ORDER BY at DESC", (since,)).fetchall()


def format_change(c) -> str:
    done = f", undone {c['undone'][:16]}" if c["undone"] else ""
    items = [] if c["undone"] else _note_items(json.loads(c["undo"] or "[]"))
    each = ("\n  One item at a time, undo=[id:n]: " + "; ".join(
        f"{n} {s['op']} {(s['now'] or s['was'])[:60]}" + (" (undone)" if s.get("undone") else "")
        for n, s in enumerate(items, 1))) if len(items) > 1 else ""
    return f"- {c['id'][:SHORT_ID]}  {c['at'][:16]} {c['action']}{done}: {c['what']}" + (
        f"\n  Why: {c['why']}" if c["why"] else "") + each


# ---------- the wake note (docs/wake-and-rules.md) ----------
# Every Code session reads the user-level CLAUDE.md before anything is typed, and that file imports
# data/wake.md. So this short note is what a session knows when it wakes up: the note the last
# wrap-up left for it, the newest sessions, and what's still open. Rewritten by wrap_up, `threads`
# and ingest. Kept short, because every session pays for it (context as low as possible,
# relevant memory in as fast as possible). A snapshot: as fresh as its last rewrite.

WAKE_PATH = SYSTEM_DIR / "wake.md"
# Said where claims come in, the wake note and a start-here note read with notes_read: 4 of the 6 lessons
# the night linked as one mistake (repeating a status without checking) came from a start-here note or the wake note,
# and the rule in how-we-work alone wasn't holding (docs/wake-and-rules.md).
CHECK_FIRST = ("_A snapshot, not the live state: before repeating any status or count from it, check the thing "
               "itself (the code, queue, log or machine)._")
NIGHT_PATH = SYSTEM_DIR / "night.json"  # the last night run's record (memory_layer/night.py)


def _tokens(n: int) -> str:
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.0f}k" if n >= 1e3 else str(n)


CHANGE_WORDS = {"keep_pass": "stretch fact sets saved", "repeat": "repeat(s) linked", "merge": "merge(s)",
                "open_edits": "start-here Open list(s) updated"}


def open_checks(con, st: dict) -> int:
    """How many of the night's still-true checks are still open: their fact not replaced since. A record from
    before check_ids were kept gives its count as it was."""
    ids = st.get("check_ids")
    if ids is None or con is None:
        return st.get("check", 0)
    return sum(1 for i in ids if con.execute(
        "SELECT 1 FROM memories WHERE id LIKE ? AND superseded_by IS NULL", (i + "%",)).fetchone())


def night_line(rec, con=None) -> str:
    """The morning note in one line: what the last night run did, and the changes applied at once since the
    night before (the day's stretch facts included). With con, a still-true check settled since counts no
    longer."""
    when = (rec.get("finished") or rec.get("started") or "")[:16].replace("T", " ")
    moments = rec.get("new_moments") or []
    bits = []
    if moments:
        titles = "; ".join(_short(t or "untitled", 60) for t in moments[:3]) + ("; …" if len(moments) > 3 else "")
        bits.append(f"{len(moments)} new moment{'s' if len(moments) > 1 else ''} from sessions without a "
                    f"wrap-up ({titles})")
    applied = rec.get("changes") or {}
    if applied:
        bits.append("applied since the night before: " + ", ".join(
            f"{n} {CHANGE_WORDS.get(k, k)}" for k, n in sorted(applied.items())) + " (each undoable in `review`)")
    st = rec.get("still_true") or {}
    checks = open_checks(con, st)
    if st.get("applied") or checks:
        bits.append(f"still-true: {st.get('applied', 0)} stale fact(s) sorted (undoable in `review`), "
                    f"{checks} need a look at the machine (system/still_true.jsonl)")
    text = ", ".join(bits) if bits else "nothing new"
    if (c := rec.get("claude") or {}).get("calls"):  # since the night before, the day worker's too (settings.md)
        text += (f"; Claude since the night before: {c['calls']} call{'s' if c['calls'] != 1 else ''}, "
                 f"{_tokens(c['read'])} tokens read, {_tokens(c['written'])} written")
    if rec.get("stopped"):
        text += f"; stopped: {_short(rec['stopped'], 120)} (the rest waits for the next night)"
    if rec.get("ingest_failed"):
        text += f"; {rec['ingest_failed']} session(s) failed, tried again next night (system/night.json)"
    if rec.get("ingest_gave_up"):
        text += f"; gave up on {rec['ingest_gave_up']} session(s) that kept failing (system/night.json)"
    failed = [k for k, v in (rec.get("steps") or {}).items() if isinstance(v, str) and v.startswith("failed")]
    if failed:
        text += f"; failed: {', '.join(failed)} (system/night.json)"
    return f"**Last night ({when}):** {text}."


def last_night() -> dict:
    """The last night run's record (system/night.json), or {} if there is none yet."""
    try:
        return json.loads(NIGHT_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _night_record(at):
    rec = last_night()
    done = rec.get("finished")
    if not done or days_between(done, at) * 24 > NIGHT_SHOWN_HOURS or done > at:
        return None
    return rec


def _short(text: str, n: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def folder_name(cwd: str) -> str:
    """A project folder's last part ('memory-layer' for ~/Work/memory-layer or C:\\dev\\memory-layer)."""
    return (cwd or "").replace("\\", "/").rstrip("/").split("/")[-1]


def worktree_main(folder: Path) -> str:
    """The main checkout's folder name when `folder` is a git worktree (its .git is a file pointing into
    <main>/.git/worktrees/), else ''. Read from the file, not git: the folder may be gone by ingest."""
    try:
        line = (folder / ".git").read_text().strip() if (folder / ".git").is_file() else ""
    except OSError:
        return ""
    gitdir = Path(line.removeprefix("gitdir:").strip()) if line.startswith("gitdir:") else None
    return gitdir.parents[2].name if gitdir and gitdir.parent.name == "worktrees" else ""


def project_folders(cwd: str) -> list[str]:
    """The names a session's project may go by, nearest first: each folder from `cwd` up to (not including) the
    home folder, and for a git worktree its main checkout's name. Notes name a project by its folder, so the
    first of these that has notes is the project (ingest.session_project, wake_hook.start_here)."""
    if not cwd:
        return []
    here, home, names = Path(cwd.replace("\\", "/")), Path.home(), []
    for folder in (here, *here.parents):
        if folder == home:
            break
        for name in (folder.name, worktree_main(folder)):
            if name and name not in names:
                names.append(name)
    return names


def _where(r) -> str:
    """'code, memory-layer': the tab and the project folder's last part."""
    d = json.loads(r["details"] or "{}")
    where = d.get("source", "")
    if d.get("cwd"):
        where += ", " + folder_name(d["cwd"])
    return where


def _claimed_by(con, moment_id: str) -> str | None:
    try:
        row = con.execute("SELECT session_id FROM wake_claims WHERE moment_id=?", (moment_id,)).fetchone()
    except sqlite3.OperationalError:  # a read-only store made before the table
        return None
    return row["session_id"] if row else None


_UNSET = object()


def last_moment_in(con, folder: str):
    """The newest moment from a session in a folder with the same last part (so a project matches across Linux
    and Windows), or None. Read-only."""
    key = folder_name(folder).lower()
    if not key:
        return None
    return next((r for r in latest_moments(con, limit=None)
                 if folder_name(json.loads(r["details"] or "{}").get("cwd", "")).lower() == key), None)


def handover_items(m) -> tuple[str, list[str]]:
    """What a moment hands the next session in its folder, with its kind: ("note", [a wrap-up's `next_session`]),
    or, for a session nobody wrapped up (wrap-up is optional, docs/wake-and-rules.md), ("open", the
    open items ingest found in it). A wrap-up's own open items are left out: they are threads, which the wake
    note shows already. ("", []) when there's nothing."""
    if m is None:
        return "", []
    d = json.loads(m["details"] or "{}")
    if d.get("next_session"):
        return "note", [d["next_session"]]
    items = [str(o) for o in d.get("open_items") or [] if str(o).strip()] if m["origin"] != "wrap_up" else []
    return ("open" if items else ""), items


def find_handover(con, folder: str, session_id: str, last=_UNSET):
    """The hand-over a session opened in `folder` should get, or None: the folder's newest moment (last_moment_in,
    or `last` if the caller has it), if it hands something on (handover_items), wasn't written by this same
    session (a compaction restarts it), and no other session has claimed it (a resumed or compacted session
    gets its own again). Read-only; claim_handover records the delivery."""
    m = last_moment_in(con, folder) if last is _UNSET else last
    if not handover_items(m)[0]:
        return None
    if session_id and session_id in (json.loads(m["details"] or "{}").get("code_session"), m["session_id"]):
        return None
    return m if _claimed_by(con, m["id"]) in (None, session_id) else None


def claim_handover(con, moment_id: str, session_id: str, at=None) -> bool:
    """Record that this session got the hand-over; False if another session claimed it first (two opened at
    once). If the store stays locked (wake_hook waits briefly), True: the hand-over is shown, unclaimed."""
    try:
        with _locked(con):
            con.execute("INSERT OR IGNORE INTO wake_claims (moment_id, session_id, at) VALUES (?,?,?)",
                        (moment_id, session_id, at or now()))
    except sqlite3.OperationalError:
        return True
    return _claimed_by(con, moment_id) == session_id


def _last_lines(r, label: str, full: bool = True) -> list[str]:
    by = written_by(r)
    head = (f"**{label}: \"{r['title']}\"** ({moment_started(r):%Y-%m-%d %H:%M}, {_where(r)}"
            + (f"; written {by}" if by else "") + ")")
    return [head, ""] + ([" ".join(r["text"].split()), ""] if full else [])


def _handover_lines(h, last) -> list[str]:
    frm = "" if last is not None and h["id"] == last["id"] else \
        f" (from \"{h['title']}\", {moment_started(h):%Y-%m-%d %H:%M})"
    kind, items = handover_items(h)
    if kind == "note":
        return [f"**What I left for this session{frm}:** " + items[0], ""]
    lines = [f"**Left open last time{frm}** (not wrapped up; the open items in its moment):"]
    lines += [f"- {_short(o, WAKE_LINE)}" for o in items[:WAKE_LEFT_OPEN]]
    if len(items) > WAKE_LEFT_OPEN:
        lines.append(f"- …{len(items) - WAKE_LEFT_OPEN} more: `moments`")
    return lines + [""]


def _queue_lines(con, at) -> list[str]:
    """The night run's line."""
    lines = []
    night = _night_record(at)
    if night:
        lines += [night_line(night, con), ""]
    return lines


def _thread_line(r, prefix: str = "") -> str:
    return f"- {prefix}{_short(r['text'], WAKE_LINE)} (id {r['id'][:SHORT_ID]})"


def wake_text(con, at=None) -> str:
    """The file note (data/wake.md, write_wake), which only the Windows setup loads: everything, newest first. The
    newest conversation in full, the newest hand-over, the night and the
    queue, the sessions before, the open threads. Sessions get session_wake_text instead (docs/wake-and-rules.md)."""
    at = at or now()
    lines = [f"# Memory wake note ({_parse(at):%Y-%m-%d %H:%M})", ""]
    latest = latest_moments(con, limit=WAKE_MOMENTS)
    if latest:
        lines += _last_lines(latest[0], "Last time")
    h = next((r for r in latest_moments(con, limit=50) if json.loads(r["details"] or "{}").get("next_session")), None)
    if h is not None:
        lines += _handover_lines(h, latest[0] if latest else None)
    lines += _queue_lines(con, at)
    if len(latest) > 1:
        lines.append("**Before that:**")
        lines += [f"- {moment_started(r):%Y-%m-%d %H:%M} ({_where(r)}): {r['title']}" for r in latest[1:]]
    open_rows = list_threads(con, limit=WAKE_THREADS + 1, at=at)
    lines += ["", "**Open threads:**" if open_rows else "**Open threads:** none."]
    lines += [_thread_line(r) for r in open_rows[:WAKE_THREADS]]
    if len(open_rows) > WAKE_THREADS:
        lines.append("- …more: `threads`")
    lines += ["", "A snapshot from the last wrap-up, ingest or night run. `moments`, `threads` and `recall` have the rest."]
    return "\n".join(lines) + "\n"


def due_threads(con, at=None, days=WAKE_DUE_DAYS) -> list[sqlite3.Row]:
    """Open threads dated within `days` either side of today, soonest first; quiet ones too, since a reminder
    nobody mentions until its date has gone quiet by then."""
    at = at or now()
    since, until = ((_parse(at) + timedelta(days=d)).strftime("%Y-%m-%d") for d in (-days, days))
    return con.execute("SELECT * FROM threads WHERE status='open' AND due BETWEEN ? AND ? ORDER BY due",
                       (since, until)).fetchall()


def session_wake_text(con, folder: str, *, last=_UNSET, handover=None, at=None, compact=False) -> str:
    """A session's wake note, about the folder it opens in (docs/wake-and-rules.md): the last session there
    (last_moment_in, or `last`), the hand-over passed in, the project's undated threads; dated threads due from
    any project; the night and the queue in memory-layer only. compact: no session text, no undated threads."""
    at = at or now()
    key = folder_name(folder).lower()
    last = last_moment_in(con, folder) if last is _UNSET else last
    lines = [f"# Memory wake note ({_parse(at):%Y-%m-%d %H:%M})", "", CHECK_FIRST, ""]
    if last is not None:
        lines += _last_lines(last, "Last time here", full=not compact)
    if handover is not None:
        lines += _handover_lines(handover, last)
    if key == WAKE_HOME_PROJECT:
        lines += _queue_lines(con, at)
    due = due_threads(con, at)[:WAKE_DUE_THREADS]
    today = _parse(at).strftime("%Y-%m-%d")
    if due:
        lines.append("**Due soon, from any project:**")
        lines += [_thread_line(r, f"{'overdue since' if r['due'] < today else 'due'} {r['due']}: ") for r in due]
        lines.append("")
    here = [] if compact or not key else [r for r in list_threads(con, project=key, limit=None, at=at)
                                          if (r["project"] or "").lower() == key and not r["due"]]
    if here:  # a dated thread waits for its week, above
        lines.append("**Open threads for this project:**")
        lines += [_thread_line(r) for r in here[:WAKE_HERE_THREADS]]
        if len(here) > WAKE_HERE_THREADS:
            lines.append(f"- …{len(here) - WAKE_HERE_THREADS} more: `threads(project='{key}')`")
        lines.append("")
    if last is None and handover is None and not due and not here:
        lines += ["Nothing in memory is about this folder, and nothing is due.", ""]
    lines.append("That's all memory shows here. Other projects (`notes_read` '<project>/start-here.md'), recent "
                 "sessions (`moments`), every thread (`threads`), anything else (`recall`): ask.")
    return "\n".join(lines) + "\n"


def write_wake(con, at=None, path=None) -> str:
    """Rewrite the wake note. Never raises: a failed rewrite must not break a wrap-up or ingest."""
    path = path or WAKE_PATH
    try:
        text = wake_text(con, at=at)
        tmp = path.with_name(f"{path.stem}.{os.getpid()}.tmp")  # several sessions' servers may write at once
        try:
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
        return text
    except Exception as e:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).warning("wake note not written: %s", e)
        return ""


# ---------- formatting ----------

def _date(r) -> str:
    """The day a memory speaks for: a moment's session start, a fact's as_of (the day said), else when written."""
    started = json.loads(r["details"] or "{}").get("started", "") if r["kind"] == "moment" else ""
    return (started or (r["as_of"] if "as_of" in r.keys() else None) or r["created"] or "")[:10]


def gist(text: str, max_chars: int = 160) -> str:
    """First sentence of a summary, cut to max_chars."""
    first = text.split(". ")[0].strip()
    first = first if first.endswith(".") else first + "."
    return first if len(first) <= max_chars else first[: max_chars - 1].rstrip() + "…"


def written_by(r) -> str:
    """'by opus-5-5' for a memory whose writer is known, else ''. Shown so a reader can tell
    which memories its own model wrote."""
    m = r["model"] if "model" in r.keys() else None
    return f"by {m.removeprefix('claude-')}" if m else ""


def format_line(r, score: float | None = None, pushed: bool = False) -> str:
    """Short line for recall: facts in full, moments as title + gist. pushed: the memory is already in the
    session's context (the push hook put it there), so one short line is enough."""
    sc = f", score {score:.2f}" if score is not None else ""
    if pushed:
        return (f"- already in context (pushed with the user's message): "
                f"{r['title'] or gist(r['text'], RECALL_PUSHED_GIST_CHARS)}  (id {r['id'][:SHORT_ID]}{sc})")
    if r["kind"] == "fact":
        tags = ", ".join(t for t in (r["who"], r["status"], "meaningful" if r["meaningful"] else "",
                                     written_by(r)) if t)
        return f"- {r['text']}  ({tags + ', ' if tags else ''}{_date(r)}, id {r['id'][:SHORT_ID]}{sc})"
    return f"- [moment] {r['title']} ({_date(r)}): {gist(r['text'])}  (id {r['id'][:SHORT_ID]}{sc})"


# The next step down, named under every list of memory lines (recall, push) and every moment shown: a line is
# a gist, a moment a summary, a passage the exact words (docs/search-and-push.md, "Going deeper").
OPEN_HINT = ("A memory line not enough? Open it by its id: `moments` gives that session's summary, `passages` "
             "(with what you're looking for) its exact words.")
PASSAGES_HINT = ("Detail still missing? `passages` with a moment's id and what you're looking for has the exact "
                 "words.")


def format_moment(r, score: float | None = None, at=None) -> str:
    d = json.loads(r["details"] or "{}")
    when = d.get("started") or r["created"] or ""
    when = when[:16].replace("T", " ") if len(when) >= 16 else _date(r)
    cold = ", cold" if is_cold(r, at) else ""
    head = f"## {r['title']}  ({when}, {d.get('source', '')}{cold}"
    head += f", {d['cwd']}" if d.get("cwd") else ""
    head += f", written {written_by(r)}" if written_by(r) else ""
    head += f", id {r['id'][:SHORT_ID]}"
    head += f", score {score:.2f})" if score is not None else ")"
    parts = [head, r["text"]]
    if d.get("decisions"):
        parts.append("Decisions: " + "; ".join(d["decisions"]))
    if d.get("open_items"):
        parts.append("Open: " + "; ".join(d["open_items"]))
    return "\n".join(p for p in parts if p)
