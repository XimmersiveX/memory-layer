"""The night's repeat step: lessons Claude learned again.

A lesson saved again means the first one didn't stick, and the fix is something stronger than memory
(how-we-work, "While working"). `remember` and `wrap_up` catch a lesson that says an
earlier one again in close words (REPEAT_LESSON_SCORE). Most repeats don't: measured once, lessons about
the same mistake scored 0.40-0.70 against each other, because each is about another topic ("check memory
first" about a game project, AI news, transcripts). An embedding sees the topic; a reader sees the mistake.

So once a night, if lessons were saved since the last check, one Claude call reads the new lessons
against all live lessons and names the groups that are the same mistake made again in another session.
Each group is linked at once as repeats, logged and undoable (memory.apply_now, docs/changes.md), and a
thread asks a live session to put a stronger fix in place: one thread per mistake, joined by later repeats
of the same lessons (or lessons one earlier repeat away), and saying so when an earlier fix didn't hold (memory._repeat_thread). Groups already linked, or linked and undone,
aren't linked again. The first
run reads every lesson as new (there is no earlier check), so it also finds the repeats from before.
"""

from memory_layer import memory, thinker
from memory_layer.config import REPEAT_MAX_LINKS, for_user

SOURCE = "repeats"

SYSTEM = for_user("""You read lessons Claude saved in its long-term memory after its own mistakes, working with {user}.
Find lessons that are the same mistake made again: the same cause, so one fix would have prevented both,
in different sessions. A shared topic is not enough (two lessons about one project can be different
mistakes), and a shared mistake doesn't need a shared topic ("answered without checking memory first"
can be about any subject).

Only groups that include at least one NEW lesson. Each lesson in at most one group: the mistake it is
most plainly about. For each group give the lesson ids (new and earlier) and the mistake in a few plain
words. Leave out lessons that only resemble each other. Few or no groups
is a normal answer.""")

SCHEMA = {"type": "object", "required": ["groups"], "properties": {"groups": {"type": "array", "items": {
    "type": "object", "required": ["lessons", "mistake"], "properties": {
        "lessons": {"type": "array", "items": {"type": "string"}}, "mistake": {"type": "string"}}}}}}


def _line(r) -> str:
    return f"{r['id'][:memory.SHORT_ID]} ({r['created'][:10]}): {r['text']}"


def find(con, since: str, *, ask=thinker.ask) -> list[dict]:
    """Groups of live lessons that are one mistake made again, at least one saved since `since` ('' = all
    are new). One call, none if nothing is new. Checked against the store: real live lessons, at least two
    sessions, not already linked as repeats. Returns [{"lessons": [full ids], "mistake": str}]."""
    lessons = memory.live_lessons(con)
    new = [r for r in lessons if r["created"] >= since]  # same second as the check: read again, not missed
    if not new or len(lessons) < 2:
        return []
    user = ("NEW LESSONS\n" + "\n".join(_line(r) for r in new)
            + "\n\nALL LESSONS\n" + "\n".join(_line(r) for r in lessons))
    ans = ask(SYSTEM, user, SCHEMA, purpose="repeats")
    by_short = {r["id"][:memory.SHORT_ID]: r for r in lessons}
    new_ids = {r["id"] for r in new}
    out = []
    for g in ans.get("groups") or []:
        keys = {i[:memory.SHORT_ID] for i in g.get("lessons") or [] if isinstance(i, str)} & by_short.keys()
        rows = [by_short[k] for k in sorted(keys)]
        ids = [r["id"] for r in rows]
        mistake = (g.get("mistake") or "").strip()
        if (len(ids) < 2 or not mistake or not new_ids & set(ids)
                or len({memory.conversation(con, r) for r in rows}) < 2 or memory.linked_repeats(con, ids)):
            continue
        out.append({"lessons": ids, "mistake": mistake})
    return out


def run(con, since: str, *, ask=thinker.ask, limit=REPEAT_MAX_LINKS) -> str:
    """Find and link, largest groups first; returns the night record's line for this step. The first
    run (since '') links every group: a later night reads only new lessons, so a group left out of the
    first would never come back."""
    groups = sorted(find(con, since, ask=ask), key=lambda g: -len(g["lessons"]))
    made = 0
    for g in groups:
        if since and made >= limit:
            break
        try:
            done = memory.apply_now(con, "repeat", g, cites=g["lessons"], source=SOURCE, why=(
                f"{len(g['lessons'])} lessons, saved in different sessions, read as one mistake made again: "
                f"{g['mistake']}."))
        except ValueError:  # a lesson replaced since it was read: the other groups still go
            continue
        made += done is not None
    return f"{made} linked" + (f" ({len(groups)} found)" if len(groups) != made else "")
