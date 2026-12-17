"""The dashboard's data: a read-only view of the memory (docs/dashboard.md).

Everything here only reads. The stores are opened `mode=ro` and nothing calls `memory.use`, `search` or
`notes.get`-with-a-use, so looking at a memory never makes it stronger and never fades it either: a
dashboard that changed what it shows would be no dashboard. Embeddings, transcripts and the service token
are never read. Every function takes the connection `view()` returns and returns plain dicts and lists
(JSON-ready); dashboard_http.py serves them and the page in dashboard_ui/ draws them.

Strength is computed here the way memory.strength does (the same function): a memory's stored strength at
its last use, faded by the days since, over its half-life. Nothing is cached.
"""

import json
import math
import re
import sqlite3
from functools import lru_cache
from collections import Counter
from datetime import timedelta
from pathlib import Path

from memory_layer import data_root, memory
from memory_layer.config import COLD_BELOW, DATA_DIR, REVIEW_DAYS, SHORT_ID, SYSTEM_DIR

PAGE = 50                 # memories per page
PAGE_MAX = 200
NOTE_BODY_MAX = 400_000   # characters of a note body sent in one reply (the largest live note is ~110k)
LOG_TAIL_BYTES = 2_000_000  # the most of a jsonl log read from its end
CURVE_DAYS = 365
ACTIVITY_DAYS_MAX = 366
SORTS = ("strength", "recent", "used", "oldest", "cold_soon")
STATES = ("live", "cold", "superseded", "all")


class NotFound(LookupError):
    pass


class BadRequest(ValueError):
    pass


# ---------- opening the stores ----------

def view(data_dir=None) -> sqlite3.Connection:
    """The memory store with the personal and library stores attached, all read-only. No schema script,
    no migrations: a store that is missing is an error here, not something to make."""
    base = Path(data_dir) if data_dir else DATA_DIR
    paths = {space: data_root.store(space, base) for space in data_root.SPACES}
    con = sqlite3.connect(paths["memory"].resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=5000")
    con.execute("PRAGMA query_only=ON")
    for space in data_root.SPACES[1:]:
        if paths[space].exists():
            con.execute(f"ATTACH DATABASE ? AS {space}", (paths[space].resolve().as_uri() + "?mode=ro",))
    return con


def _attached(con) -> list[str]:
    return [r[1] for r in con.execute("PRAGMA database_list") if r[1] in data_root.SPACES[1:]]


# ---------- small helpers ----------

def _json(text, default):
    try:
        return json.loads(text) if text else default
    except ValueError:
        return default


def _clip(text: str, n: int) -> str:
    """The text whole if it fits, else cut at a word and marked with an ellipsis (a list row, not a summary)."""
    if len(text) <= n:
        return text
    return text[:n].rsplit(None, 1)[0].rstrip(".,;:") + "…"


_SCRATCH = re.compile(r"scratch-(\d{4}-\d{2}-\d{2})(?:-(.*?))?(?:-[0-9a-f]{6,8})?$")
_HEX_WORD = re.compile(r"^[0-9a-f]{6,8}$")


@lru_cache(maxsize=512)
def project_info(slug) -> dict | None:
    """A project slug as the page names it: {slug, name, hint, scratch, date}. The slug is what a filter sends back;
    the rest is for people ('-mnt-games-dev-memory-layer' is 'memory-layer'; a scratch session says its day and topic)."""
    if not slug:
        return None
    m = _SCRATCH.search(slug)
    if m:
        words = _HEX_WORD.sub("", m.group(2) or "").replace("-", " ").strip()
        return {"slug": slug, "name": "scratch", "hint": words, "scratch": True, "date": m.group(1)}
    drive = re.match(r"^([A-Z])--", slug)
    rest = re.sub(r"^-", "", re.sub(r"^[A-Z]--", "", slug))
    rest = re.sub(r"^mnt-[^-]+-", "", rest)
    worktree = bool(re.search(r"--claude-worktrees-.*$", rest))
    rest = re.sub(r"--claude-worktrees-.*$", "", rest)
    m = re.search(r"(?:^|-)(?:dev|Work|Games|games)-(.+)$", rest)
    name = m.group(1) if m else (re.sub(r"^(?:home|Users)-[^-]+-?", "", rest) or rest)
    name = re.sub(r"^games-", "", name)
    hints = ([f"{drive.group(1)}:"] if drive else []) + (["worktree"] if worktree else [])
    return {"slug": slug, "name": name or slug, "hint": " ".join(hints), "scratch": False, "date": None}


def _page(limit, offset, cap=PAGE_MAX) -> tuple[int, int]:
    """A page's size and start, kept in range."""
    return max(1, min(int(limit), cap)), max(0, int(offset))


def _round(x, n=4):
    return None if x is None else round(x, n)


def _days_to_cold(r, at) -> float | None:
    """Days from `at` until the memory falls below COLD_BELOW with no further use (0 if already there)."""
    s = memory.strength(r, at)
    if r["superseded_by"] or r["half_life"] is None:
        return None
    if s < COLD_BELOW:
        return 0.0
    return r["half_life"] * math.log2(s / COLD_BELOW)


def _state(r, at) -> str:
    if r["superseded_by"]:
        return "superseded"
    return "cold" if memory.strength(r, at) < COLD_BELOW else "live"


def _tail_jsonl(path: Path, limit: int) -> list[dict]:
    """The last `limit` records of a jsonl log, read from its end (the push log is megabytes)."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - LOG_TAIL_BYTES))
            raw = f.read()
    except OSError:
        return []
    lines = raw.splitlines()
    if size > LOG_TAIL_BYTES:
        lines = lines[1:]  # the first line is cut
    out = []
    for ln in lines[-limit:]:
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


_push_cache: dict = {}


def _push_days() -> dict[str, tuple[int, int]]:
    """Day -> (prompts the push hook handled, prompts it pushed for) over the whole push log (system/pushes.jsonl,
    megabytes: a tail would silently drop the older days). Counted again only when the file changes."""
    path = SYSTEM_DIR / "pushes.jsonl"
    try:
        st = path.stat()
    except OSError:
        return {}
    key = (st.st_mtime_ns, st.st_size)
    if _push_cache.get("key") == key:
        return _push_cache["days"]
    days: dict[str, list[int]] = {}
    with open(path, "rb") as f:
        for line in f:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if rec.get("mode") == "on" and isinstance(rec.get("at"), str):
                c = days.setdefault(rec["at"][:10], [0, 0])
                c[0] += 1
                c[1] += bool(rec.get("would_push"))
    out = {d: (c[0], c[1]) for d, c in days.items()}
    _push_cache.update(key=key, days=out)
    return out


def _use_counts(con) -> dict[str, tuple[int, str | None]]:
    return {r[0]: (r[1], r[2]) for r in con.execute("SELECT memory_id, COUNT(*), MAX(at) FROM uses GROUP BY memory_id")}


_COLS = ("id, kind, text, title, details, who, status, tier, meaningful, strength, last_used, half_life, "
         "superseded_by, source_id, session_id, origin, created, updated, model, model_from")


def _projects(con) -> dict[str, str]:
    """Moment id -> its project, so a fact shows the project of the moment it came from."""
    out = {}
    for mid, d in con.execute("SELECT id, details FROM memories WHERE kind='moment'"):
        dd = _json(d, {})
        p = dd.get("project") or memory.folder_name(dd.get("cwd", ""))
        if p:
            out[mid] = p
    return out


def _card(r, at, uses=None, full=False, proj=None) -> dict:
    """One memory as the page shows it."""
    d = _json(r["details"], {}) if r["kind"] == "moment" else {}
    text = r["text"]
    n, last = (uses or {}).get(r["id"], (0, None))
    s = memory.strength(r, at)
    project = d.get("project") or memory.folder_name(d.get("cwd", "")) or (proj or {}).get(r["source_id"]) or None
    return {
        "id": r["id"], "short": r["id"][:SHORT_ID], "kind": r["kind"],
        "title": r["title"] if r["kind"] == "moment" else None,
        "text": text if full else _clip(text, 280), "text_cut": not full and len(text) > 280,
        "who": r["who"], "status": r["status"], "tier": r["tier"], "meaningful": bool(r["meaningful"]),
        "strength": _round(s), "strength_at_use": _round(r["strength"]), "half_life": _round(r["half_life"], 1),
        "state": _state(r, at), "days_to_cold": _round(_days_to_cold(r, at), 1),
        "last_used": r["last_used"], "created": r["created"], "updated": r["updated"],
        "model": r["model"], "model_from": r["model_from"], "origin": r["origin"],
        "superseded_by": r["superseded_by"], "source_id": r["source_id"], "session_id": r["session_id"],
        "project": project, "project_info": project_info(project),
        "started": d.get("started"), "ended": d.get("ended"),
        "uses": n, "last_use": last,
    }


# ---------- overview ----------

def overview(con, at=None) -> dict:
    at = at or memory.now()
    rows = con.execute(f"SELECT {_COLS} FROM memories").fetchall()
    uses, proj = _use_counts(con), _projects(con)
    cards = [_card(r, at, uses, proj=proj) for r in rows]
    live = [c for c in cards if c["state"] == "live"]
    by = lambda key, src: dict(Counter((c[key] or "unknown") for c in src).most_common())  # noqa: E731
    bins = [0] * 10
    for c in live:
        bins[min(9, int(c["strength"] * 10))] += 1
    soon = sorted((c for c in live if c["days_to_cold"] is not None), key=lambda c: c["days_to_cold"])[:8]
    used = sorted((c for c in cards if c["state"] != "superseded" and c["uses"]), key=lambda c: -c["uses"])[:8]
    recent = sorted((c for c in cards if c["state"] != "superseded"), key=lambda c: c["created"], reverse=True)[:8]
    night = memory.last_night()
    n_open = memory.count_open_reviews(con, at)
    notes = {}
    for space in _attached(con):
        notes[space] = con.execute(f"SELECT COUNT(*) FROM {space}.notes WHERE removed IS NULL").fetchone()[0]
    return {
        "at": at, "cold_below": COLD_BELOW,
        "counts": {
            "live_facts": sum(c["kind"] == "fact" for c in live), "live_moments": sum(c["kind"] == "moment" for c in live),
            "cold": sum(c["state"] == "cold" for c in cards), "superseded": sum(c["state"] == "superseded" for c in cards),
            "threads_open": con.execute("SELECT COUNT(*) FROM threads WHERE status='open'").fetchone()[0],
            "reviews_open": n_open, "notes": notes,
            "uses": con.execute("SELECT COUNT(*) FROM uses").fetchone()[0],
        },
        "strength_bins": bins,
        "live_by_status": by("status", [c for c in live if c["kind"] == "fact"]),
        "live_by_model": by("model", live), "live_by_who": by("who", [c for c in live if c["kind"] == "fact"]),
        "going_cold": soon, "most_used": used, "recent": recent,
        "night": {"record": night, "line": memory.night_line(night, con) if night else None},
    }


def activity(con, days=45, at=None) -> dict:
    """Per day for the last `days`: memories made (moments, facts), uses by how, and the push log's prompts and pushes."""
    at = at or memory.now()
    days = max(1, min(int(days), ACTIVITY_DAYS_MAX))
    start = (memory._parse(at) - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    day = {}
    for i in range(days):
        d = (memory._parse(start + "T00:00:00") + timedelta(days=i)).strftime("%Y-%m-%d")
        day[d] = {"day": d, "moments": 0, "facts": 0, "recall": 0, "push_used": 0, "open": 0, "prompts": 0, "pushed": 0}
    for kind, d, n in con.execute("SELECT kind, substr(created,1,10), COUNT(*) FROM memories WHERE created >= ? "
                                  "GROUP BY 1,2", (start,)):
        if d in day:
            day[d]["moments" if kind == "moment" else "facts"] += n
    for how, d, n in con.execute("SELECT how, substr(at,1,10), COUNT(*) FROM uses WHERE at >= ? GROUP BY 1,2", (start,)):
        if d in day and how in ("recall", "recall_used", "push_used", "open"):
            day[d]["recall" if how == "recall_used" else how] += n  # older rows counted a recall when found
    for d, (prompts, pushed) in _push_days().items():
        if d in day:
            day[d]["prompts"], day[d]["pushed"] = prompts, pushed
    return {"days": list(day.values())}


def nights(con, limit=30) -> dict:
    return {"runs": list(reversed(_tail_jsonl(SYSTEM_DIR / "night_runs.jsonl", limit)))}


# ---------- memories ----------

def _unit(value, name):
    """A strength bound: None if absent, else a number from 0 to 1."""
    if value in (None, ""):
        return None
    try:
        x = float(value)
    except (TypeError, ValueError):
        raise BadRequest(f"{name} must be a number from 0 to 1") from None
    if not 0 <= x <= 1:
        raise BadRequest(f"{name} must be a number from 0 to 1")
    return x


def memories(con, *, kind="", status="", who="", model="", project="", state="live", q="", sort="recent",
             min_strength=None, max_strength=None, limit=PAGE, offset=0, at=None) -> dict:
    at = at or memory.now()
    lo, hi = _unit(min_strength, "min_strength"), _unit(max_strength, "max_strength")
    if state not in STATES:
        raise BadRequest(f"state must be one of {', '.join(STATES)}")
    if sort not in SORTS:
        raise BadRequest(f"sort must be one of {', '.join(SORTS)}")
    limit, offset = _page(limit, offset)
    where, args = [], []
    for col, val in (("kind", kind), ("status", status), ("who", who), ("model", model)):
        if val:
            where.append(f"{col} = ?")
            args.append(val)
    if q:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        idq = q if re.fullmatch(r"[0-9a-fA-F]{4,}", q) else ""  # only a hex word of 4+ is tried as an id prefix
        where.append("(text LIKE ? ESCAPE '\\' OR title LIKE ? ESCAPE '\\'" + (" OR id LIKE ?)" if idq else ")"))
        args += [like, like] + ([idq.lower() + "%"] if idq else [])
    sql = f"SELECT {_COLS} FROM memories" + (" WHERE " + " AND ".join(where) if where else "")
    uses, proj = _use_counts(con), _projects(con)
    cards = [_card(r, at, uses, proj=proj) for r in con.execute(sql, args)]
    if project:
        cards = [c for c in cards if c["project"] == project]
    if state != "all":
        cards = [c for c in cards if c["state"] == state]
    if lo is not None:
        cards = [c for c in cards if c["strength"] >= lo]
    if hi is not None:
        cards = [c for c in cards if hi >= 1 or c["strength"] < hi]
    key = {"strength": lambda c: -c["strength"], "recent": lambda c: c["created"], "oldest": lambda c: c["created"],
           "used": lambda c: -c["uses"],
           "cold_soon": lambda c: c["days_to_cold"] if c["days_to_cold"] is not None else 1e9}[sort]
    cards.sort(key=key, reverse=(sort == "recent"))
    return {"total": len(cards), "offset": offset, "limit": limit, "items": cards[offset:offset + limit]}


def facets(con) -> dict:
    """The values the filters offer."""
    def col(name, extra=""):
        return [r[0] for r in con.execute(f"SELECT {name} FROM memories WHERE {name} IS NOT NULL AND {name} != '' {extra} "
                                          f"GROUP BY {name} ORDER BY COUNT(*) DESC")]
    projects = Counter(_projects(con).values())
    return {"status": col("status"), "who": col("who"), "model": col("model"), "origin": col("origin"),
            "project": [project_info(p) for p, _ in projects.most_common()]}


def _resolve(con, ref: str):
    """The one memory a full id or a prefix of 4+ characters names, or NotFound."""
    ref = (ref or "").strip()
    rows = con.execute(f"SELECT {_COLS} FROM memories WHERE id = ?", (ref,)).fetchall() if len(ref) == 32 else \
        con.execute(f"SELECT {_COLS} FROM memories WHERE id LIKE ? ESCAPE '\\' LIMIT 3",
                    (ref.replace("\\", "").replace("%", "").replace("_", "") + "%",)).fetchall() if len(ref) >= 4 else []
    if len(rows) != 1:
        raise NotFound("no such memory" if not rows else "more than one memory starts with that")
    return rows[0]


def _changes_for(con, mid: str, limit: int):
    """The change-log rows that name a memory (by its short id), newest first."""
    return con.execute("SELECT id, at, action, what, why, model, undone FROM changes WHERE what LIKE ? ORDER BY at DESC LIMIT ?",
                       (f"%{mid[:SHORT_ID]}%", limit)).fetchall()


def memory_detail(con, ref: str, at=None) -> dict:
    at = at or memory.now()
    r = _resolve(con, ref)
    uses, proj = _use_counts(con), _projects(con)
    card = _card(r, at, uses, full=True, proj=proj)
    d = _json(r["details"], {}) if r["kind"] == "moment" else {}
    card["decisions"] = d.get("decisions") or []
    card["open_items"] = d.get("open_items") or []
    card["keep"] = d.get("keep") or ""
    card["cwd"] = d.get("cwd")

    def brief(mid, full=False):
        o = con.execute(f"SELECT {_COLS} FROM memories WHERE id=?", (mid,)).fetchone()
        return _card(o, at, uses, full=full, proj=proj) if o else {"id": mid, "short": mid[:SHORT_ID], "text": "(missing)", "missing": True}

    links = []
    for a, b, kind, reason, created in con.execute("SELECT a, b, kind, reason, created FROM links WHERE a=? OR b=? "
                                                   "ORDER BY created DESC LIMIT 60", (r["id"], r["id"])):
        other = b if a == r["id"] else a
        links.append({"kind": kind, "direction": "out" if a == r["id"] else "in", "reason": reason, "created": created,
                      "memory": brief(other)})
    replaced = [brief(x[0], True) for x in con.execute("SELECT id FROM memories WHERE superseded_by=? ORDER BY updated DESC LIMIT 20",
                                                 (r["id"],))]
    out = {
        "memory": card, "links": links, "replaces": replaced,
        "replaced_by": brief(r["superseded_by"], True) if r["superseded_by"] else None,
        "source": brief(r["source_id"]) if r["source_id"] else None,
        "facts_from_here": [brief(x[0]) for x in con.execute(
            "SELECT id FROM memories WHERE source_id=? AND superseded_by IS NULL ORDER BY created LIMIT 40", (r["id"],))]
        if r["kind"] == "moment" else [],
        "uses": [dict(x) for x in con.execute("SELECT at, how, score, query FROM uses WHERE memory_id=? ORDER BY at DESC LIMIT 60",
                                              (r["id"],))],
        "changes": [dict(x) for x in _changes_for(con, r["id"], 10)],
    }
    # Where the strength goes from here if nothing uses it again.
    hl = r["half_life"]
    if hl and not r["superseded_by"]:
        s0 = memory.strength(r, at)
        out["curve"] = [{"day": d_, "strength": _round(s0 * 0.5 ** (d_ / hl))} for d_ in range(0, CURVE_DAYS + 1, 5)]
    else:
        out["curve"] = []
    return out


# ---------- threads, review, changes ----------

def threads(con, status="open", at=None) -> dict:
    at = at or memory.now()
    if status not in ("open", "done", "dropped", "all"):
        raise BadRequest("status must be open, done, dropped or all")
    where = "" if status == "all" else "WHERE status = ?"
    out = []
    for r in con.execute(f"SELECT * FROM threads {where} ORDER BY opened DESC LIMIT 300", () if status == "all" else (status,)):
        s = memory.strength(r, at) if r["status"] == "open" else None
        out.append({"id": r["id"], "short": r["id"][:SHORT_ID], "text": r["text"], "project": r["project"] or None,
                    "status": r["status"], "opened": r["opened"], "closed": r["closed"], "note": r["note"],
                    "strength": _round(s), "quiet": s is not None and s < COLD_BELOW, "origin": r["origin"],
                    "due": memory.due_from_text(r["text"]), "source_id": r["source_id"]})
    return {"items": out}


def review(con, at=None) -> dict:
    """Proposals still open, those decided lately (older ones with the judge's view), and what changed on its own."""
    at = at or memory.now()
    cutoff = memory._review_cutoff(at)

    def row(r):
        a = _json(r["payload"], {})
        try:
            would = memory._would(con, r["kind"], a)
        except Exception as e:  # noqa: BLE001  a payload from an older shape: show it plain
            would = f"(could not describe: {e})"
        left = REVIEW_DAYS - memory.days_between(r["created"], at)
        return {"id": r["id"], "short": r["id"][:SHORT_ID], "kind": r["kind"], "status": r["status"], "created": r["created"],
                "decided": r["decided"], "source": r["source"], "reason": r["reason"], "would": would, "note": r["note"],
                "expires_in_days": max(0, round(left)) if r["status"] == "open" else None,
                "judge": {"view": r["judged"], "why": r["judge_why"], "fix": r["judge_fix"], "at": r["judged_at"],
                          "model": r["judge_model"]} if r["judged"] else None}

    open_ = [row(r) for r in con.execute("SELECT * FROM review WHERE status='open' AND created >= ? ORDER BY created, id", (cutoff,))]
    decided = [row(r) for r in con.execute("SELECT * FROM review WHERE status IN ('approved','rejected') "
                                           "ORDER BY decided DESC LIMIT 25")]
    return {"open": open_, "decided": decided}


def changes(con, action="", limit=PAGE, offset=0) -> dict:
    """The change log, newest first, a page at a time; `actions` lists every kind of change in the whole log."""
    limit, offset = _page(limit, offset)
    where, args = ("WHERE action = ?", [action]) if action else ("", [])
    total = con.execute(f"SELECT COUNT(*) FROM changes {where}", args).fetchone()[0]
    items = [{"id": c["id"], "short": c["id"][:SHORT_ID], "at": c["at"], "action": c["action"], "what": c["what"],
              "why": c["why"], "model": c["model"], "undone": c["undone"]}
             for c in con.execute(f"SELECT * FROM changes {where} ORDER BY at DESC, id LIMIT ? OFFSET ?", (*args, limit, offset))]
    actions = [r[0] for r in con.execute("SELECT action FROM changes GROUP BY action ORDER BY COUNT(*) DESC")]
    return {"total": total, "offset": offset, "limit": limit, "actions": actions, "items": items}


def replaced(con, limit=10, offset=0, at=None) -> dict:
    """Memories that gave way to a newer one, the latest first, each with the old and the new text whole and why:
    one read for the 'was, now' list."""
    at = at or memory.now()
    limit, offset = _page(limit, offset, 50)
    uses, proj = _use_counts(con), _projects(con)
    total = con.execute("SELECT COUNT(*) FROM memories WHERE superseded_by IS NOT NULL").fetchone()[0]
    out = []
    for r in con.execute(f"SELECT {_COLS} FROM memories WHERE superseded_by IS NOT NULL ORDER BY updated DESC, id LIMIT ? OFFSET ?",
                         (limit, offset)).fetchall():
        n = con.execute(f"SELECT {_COLS} FROM memories WHERE id=?", (r["superseded_by"],)).fetchone()
        link = con.execute("SELECT kind, reason FROM links WHERE (a=? AND b=?) OR (a=? AND b=?) LIMIT 1",
                           (r["superseded_by"], r["id"], r["id"], r["superseded_by"])).fetchone()
        change = next(iter(_changes_for(con, r["id"], 1)), None)
        out.append({"old": _card(r, at, uses, full=True, proj=proj),
                    "new": _card(n, at, uses, full=True, proj=proj) if n else None,
                    "link": dict(link) if link else None,
                    "why": (change["why"] if change and change["why"] else None) or (link["reason"] if link else None),
                    "undone": change["undone"] if change else None})
    return {"total": total, "offset": offset, "limit": limit, "items": out}


GRAPH_NODES = 60


def graph(con, ref: str, depth=2, at=None) -> dict:
    """The memories linked to one, out to `depth` steps (1 or 2), at most GRAPH_NODES of them: nodes with their
    distance from it, and every link or replacement between the nodes shown."""
    at = at or memory.now()
    depth = max(1, min(int(depth), 2))
    start = _resolve(con, ref)["id"]
    uses, proj = _use_counts(con), _projects(con)
    dist = {start: 0}
    frontier = [start]
    cut = False
    for step in range(1, depth + 1):
        marks = ",".join("?" * len(frontier))
        found = []
        for a, b in con.execute(f"SELECT a, b FROM links WHERE a IN ({marks}) OR b IN ({marks})", (*frontier, *frontier)):
            found += [a, b]
        for mid, sup in con.execute(f"SELECT id, superseded_by FROM memories WHERE id IN ({marks}) OR superseded_by IN ({marks})",
                                    (*frontier, *frontier)):
            found += [mid, sup]
        frontier = []
        for x in dict.fromkeys(found):  # in the order met, once each
            if not x or x in dist:
                continue
            if len(dist) >= GRAPH_NODES:
                cut = True
                continue
            dist[x] = step
            frontier.append(x)
        if not frontier:
            break
    marks = ",".join("?" * len(dist))
    nodes = []
    for r in con.execute(f"SELECT {_COLS} FROM memories WHERE id IN ({marks})", tuple(dist)):
        c = _card(r, at, uses, proj=proj)
        c["distance"] = dist[r["id"]]
        nodes.append(c)
    nodes.sort(key=lambda n: (n["distance"], n["created"]))
    ids = {n["id"] for n in nodes}
    marks = ",".join("?" * len(ids))
    edges = [{"a": a, "b": b, "kind": kind, "reason": reason}
             for a, b, kind, reason in con.execute(f"SELECT a, b, kind, reason FROM links WHERE a IN ({marks}) AND b IN ({marks})",
                                                   (*ids, *ids))]
    for n in nodes:
        if n["superseded_by"] in ids:
            edges.append({"a": n["superseded_by"], "b": n["id"], "kind": "replaced", "reason": None})
    return {"center": start, "depth": depth, "limit": GRAPH_NODES, "cut": cut, "nodes": nodes, "edges": edges}


# ---------- notes ----------

def _note_rows(con, where="", args=()):
    for space in _attached(con):
        for r in con.execute(f"SELECT '{space}' AS space, id, path, kind, title, rev, project, provenance, trust, as_of, pace, "
                             f"strength, last_used, half_life, created, updated, LENGTH(body) AS size "
                             f"FROM {space}.notes WHERE removed IS NULL {where}", args):
            yield r


def notes(con, *, project="", kind="", q="", at=None) -> dict:
    at = at or memory.now()
    where, args = "", []
    if project:
        where += " AND project = ?"
        args.append(project)
    if kind:
        where += " AND kind = ?"
        args.append(kind)
    if q:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where += " AND (path LIKE ? ESCAPE '\\' OR title LIKE ? ESCAPE '\\' OR body LIKE ? ESCAPE '\\')"
        args += [like, like, like]
    items = []
    for r in _note_rows(con, where, args):
        s = memory.strength(r, at)
        items.append({"path": r["path"], "title": r["title"], "kind": r["kind"], "project": r["project"], "space": r["space"],
                      "rev": r["rev"], "size": r["size"], "updated": r["updated"], "trust": r["trust"], "as_of": r["as_of"],
                      "provenance": r["provenance"], "pace": r["pace"], "strength": _round(s)})
    items.sort(key=lambda n: n["updated"], reverse=True)
    projects = sorted({n["project"] for n in items if n["project"]})
    return {"total": len(items), "projects": projects, "items": items}


def note(con, path: str, rev=None) -> dict:
    path = (path or "").strip()
    for space in _attached(con):
        r = con.execute(f"SELECT * FROM {space}.notes WHERE path = ?", (path,)).fetchone()
        if r is None:
            continue
        body = r["body"]
        if rev not in (None, "", r["rev"]):
            old = con.execute(f"SELECT body FROM {space}.note_revisions WHERE note_id=? AND rev=?", (r["id"], int(rev))).fetchone()
            if old is None:
                raise NotFound("no such revision")
            body = old["body"]
        revs = [dict(x) for x in con.execute(
            f"SELECT rev, action, who, model, at, reason, LENGTH(body) AS size FROM {space}.note_revisions "
            "WHERE note_id=? ORDER BY rev DESC LIMIT 200", (r["id"],))]
        return {"path": r["path"], "title": r["title"], "kind": r["kind"], "project": r["project"], "space": space,
                "rev": r["rev"], "shown_rev": int(rev) if rev not in (None, "") else r["rev"], "trust": r["trust"],
                "provenance": r["provenance"], "as_of": r["as_of"], "pace": r["pace"], "removed": r["removed"],
                "created": r["created"], "updated": r["updated"], "strength": _round(memory.strength(r, memory.now())),
                "body": body[:NOTE_BODY_MAX], "truncated": len(body) > NOTE_BODY_MAX, "revisions": revs}
    raise NotFound("no such note")
