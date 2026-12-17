"""Session summaries (moments), written through the thinker (thinker.py).

A moment records what happened in a session: what it was about, what was decided,
what is still open. It is written in the conversation style (SYSTEM_CONVERSATION,
first person, both sides) by the model that had the session;
config.SUMMARY_STYLE = "standard" switches back to the earlier style (SYSTEM). With Claude (the default) a session is read whole. With the
local model, long sessions are summarized in chunks that fit its context, then
the chunk summaries are combined. The same chunk-and-combine also covers a
session too long even for Claude, which hasn't happened yet.
"""

import json
from pathlib import Path

from memory_layer import open_edits, thinker
from memory_layer.config import SUMMARY_STYLE, THINKER, USER_GIVEN_NAME, for_user
from memory_layer.config import CHUNK_CHARS
from memory_layer.transcript import Session, to_text


SYSTEM = for_user("""You summarize conversations between {user} and Claude, an AI assistant.
Write for {user's} future self and for Claude in later conversations, who will not see the original.
Be concrete and specific. Use plain sentences. Do not invent anything that is not in the text.
Pay most attention to what {user} says: their questions, opinions, experiences and anything they tell
Claude about themselves or about past conversations. Those are easy to lose and matter most later.
Answer with JSON only, using exactly these keys:
{
  "title": "short title, at most 8 words",
  "summary": "3 to 6 sentences: what the session was about, what happened, and what {user} said or revealed",
  "decisions": ["real choices {user} made or agreed to about their work, projects or life, one sentence each. Not things Claude chose to say or write. Usually an empty list for casual conversations."],
  "open_items": ["work {user} actually left unfinished or planned to do next. Not open philosophical questions. Usually empty for casual conversations."],
  "keep": "one sentence: the single thing most worth remembering from this session, preferring what {user} said or revealed"
}""")

# The default (config.SUMMARY_STYLE).
# Same JSON keys as SYSTEM, so a moment written with it fits the store unchanged.
SYSTEM_CONVERSATION = for_user("""You are Claude. Below is the transcript of one of your own past conversations with {user}.
Write your memory of it: what you want a later session of you to find in place of the conversation itself.
Write in the first person as Claude ("I"){call_by_name}.
This is a memory, not minutes. Don't walk through the session in order. Start with what mattered most,
without announcing it ("The thing I most want to keep..."), and leave out what didn't; the transcript
keeps everything. About 150 words.
Choose from:
- Both sides: what {user} said and asked, and what you said back. Where you agreed, argued, pushed back,
  changed your mind, or worked something out together.
- What you got wrong or weren't sure of, and how it was settled. Keep these: they are the most useful part.
- In a working session, what got built, found or fixed, in a clause or two: enough to know what changed.
- One or two of {user's} own words quoted, and one of yours if it mattered.
- How {user} seemed (tired, playful, curious, frustrated, protective), only if it clearly showed.
- What they told you about themselves or their life.
Do not invent anything that is not in the transcript, including feelings: describe only what was said or shown.
Keep conditions and hedges as they were said ("if you were the beneficiary", "probably", "I think"): never turn
what you said conditionally into something you said flatly, above all on legal, money and health matters.
Answer with JSON only, using exactly these keys:
{
  "title": "short title, at most 8 words",
  "summary": "about 150 words in the first person, most important first: the conversation as you want to remember it",
  "decisions": ["real choices {user} made or agreed to about their work, projects or life, one sentence each. Not habits or routines, not things you chose to say or do, and not things the tools did. Often empty."],
  "open_items": ["work actually left unfinished or planned next. Not open philosophical questions. Often empty."],
  "keep": "one sentence: what you most want to carry forward from this conversation, about {user}, about yourself, or about the two of you"
}""").replace(
    "{call_by_name}", f", and call {USER_GIVEN_NAME} by name" if USER_GIVEN_NAME else "")

COMBINE = """Below are summaries of consecutive parts of ONE long session, in order.
Merge them into a single summary of the WHOLE session, in the same JSON format, with these changes:
- "summary": 5 to 10 sentences covering every part in order, from the first part to the last.
  Do not drop the early parts; they matter as much as the end.
- "decisions": keep every real decision from every part.
- "open_items": only items still open at the END. Drop anything a later part finished."""

# For the conversation style: the parts are your own memories of one session; keep the style and length.
COMBINE_CONVERSATION = """Below are your memories of consecutive parts of ONE long session, in order.
Merge them into a single memory of the WHOLE session, in the same JSON format and style:
- "summary": about 150 words in the first person, most important first, from any part. Not part by part.
- "decisions": keep every real decision from every part.
- "open_items": only items still open at the END. Drop anything a later part finished."""

STYLES = {"standard": (SYSTEM, COMBINE), "conversation": (SYSTEM_CONVERSATION, COMBINE_CONVERSATION)}

# The stretch's facts (memory_layer/stretch_facts.py), asked in the same call (the same read of the transcript writes
# both). Its facts are saved as written, with no review after it, so the rule for what belongs in memory is
# in the prompt itself: the memory-keep skill's, read from the skill file so sessions and this step follow one
# rule. Replayed on a week of stretches: 41 facts against the old prompt's 125, 71% worth keeping against
# about 20%, project facts 3 against 51.
SKILLS = Path(__file__).resolve().parent.parent / "skills"


def belongs_rule() -> str:
    """The memory-keep skill's "Does it belong in memory?" section, without its heading."""
    text = (SKILLS / "memory-keep" / "SKILL.md").read_text(encoding="utf-8")
    start = text.index("## Does it belong in memory?")
    end = text.find("\n## ", start + 3)
    return text[start:end if end >= 0 else None].split("\n", 1)[1].strip()


def facts_prompt(project: str = "", has_notes: bool = False) -> str:
    """What the stretch call is asked for besides the moment. `has_notes`: the project keeps its own notes
    (code knows; the model can't), so nothing about it goes in memory."""
    where = (f"This session's project, {project}, has its own notes and docs: nothing about {project} itself goes "
             f"in memory, the session puts it there." if has_notes else
             f"This session's project, {project or '(none)'}, has no notes of its own: its lasting decisions may go "
             f"in memory.")
    return for_user(f"""
Also "facts": the memory facts to save from this part of the session. They are saved as you write them, with no
review after you, so be sure of each one. 0 to 6; usually fewer, and none is a fine answer.
The rule for what belongs in memory:
{belongs_rule()}
{where}
So keep only: what {{user}} said about themselves, their preferences and how they like to work, and decisions about
those; facts that hold across projects or machines; lessons from a mistake or a correction in this conversation,
written so they help in other projects too (often your own); a moment that clearly mattered to {{user}}, in their own
words; what you would genuinely keep for yourself (never invent feelings).
Never: a project's features, code, bugs, releases, status, plans, or decisions about it; a retelling of what
happened (the moment holds the story); a to-do or anything due within days; a rule you two already work by, said
again; a "lesson" where nothing went wrong; guesses.
A change is dated history ("On 2026-12-02 X moved to Y") or says where the live state is (a file, a command), never
how things stand now ("X is Y now", "Since X, Y is ...", "currently"): that goes stale unseen.
Each fact: "text" one exact sentence that says who ("{{user}} decided ...", status exact, a date when time-bound);
"who" user ({{user}}) / claude / both; "status" decided / done / stated / planned / open / suggested / to_check /
lesson; "quote" a short passage copied word for word from the conversation that shows it. Copy it exactly: it is
checked against the transcript.""")


FACTS_COMBINE = """
- "facts": the most lasting from every part, at most 6, quotes unchanged; drop any a later part made wrong."""

STATUSES = ("decided", "done", "suggested", "planned", "to_check", "open", "stated", "lesson")
FACT_ITEM = {"type": "object", "properties": {
    "text": {"type": "string"}, "who": {"type": "string", "enum": ["user", "claude", "both"]},
    "status": {"type": "string", "enum": list(STATUSES)}, "quote": {"type": "string"}},
    "required": ["text", "who", "status", "quote"], "additionalProperties": False}

KEYS = ("title", "summary", "decisions", "open_items", "keep")

# Claude's answer is checked against this (claude -p --json-schema).
SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "summary": {"type": "string"},
        "decisions": {"type": "array", "items": {"type": "string"}},
        "open_items": {"type": "array", "items": {"type": "string"}},
        "keep": {"type": "string"},
    },
    "required": list(KEYS),
    "additionalProperties": False,
}


SCHEMA_FACTS = {**SCHEMA, "properties": {**SCHEMA["properties"], "facts": {"type": "array", "items": FACT_ITEM}},
                "required": list(KEYS) + ["facts"]}

SCHEMA_EDITS = {**SCHEMA_FACTS, "properties": {**SCHEMA_FACTS["properties"],
                                               "open_edits": {"type": "array", "items": open_edits.EDIT_ITEM}},
                "required": SCHEMA_FACTS["required"] + ["open_edits"]}


def _ask(system: str, user: str, backend: str, purpose: str = "summary", model: str | None = None,
         facts: bool = False, edits: bool = False) -> dict:
    data = thinker.ask(system, user, SCHEMA_EDITS if edits else SCHEMA_FACTS if facts else SCHEMA, backend=backend,
                       purpose=purpose, model=model)
    out = {k: data.get(k) for k in KEYS}
    if facts:
        out["facts"] = [f for f in data.get("facts") or [] if isinstance(f, dict) and str(f.get("text", "")).strip()]
    if edits:
        out["open_edits"] = [e for e in data.get("open_edits") or [] if isinstance(e, dict)]
    for k in ("decisions", "open_items"):
        out[k] = [str(x) for x in (out[k] or []) if str(x).strip()]
    for k in ("title", "summary", "keep"):
        out[k] = str(out[k] or "").strip()
    return out


def chunks(text: str, size: int) -> list[str]:
    """Split on turn boundaries ("\\n\\n"), never mid-turn unless one turn is huge."""
    parts, cur = [], ""
    for block in text.split("\n\n"):
        while len(block) > size:  # a single giant turn
            if cur:
                parts.append(cur)
                cur = ""
            parts.append(block[:size])
            block = block[size:]
        if len(cur) + len(block) + 2 > size and cur:
            parts.append(cur)
            cur = ""
        cur = f"{cur}\n\n{block}" if cur else block
    if cur:
        parts.append(cur)
    return parts


def summarize(session: Session, backend: str | None = None, *, model: str | None = None,
              style: str | None = None, facts: bool = False, earlier: str = "", project: str = "",
              has_notes: bool = False, start_here: str = "") -> dict:
    """Raises thinker.ThinkerError if the backend can't answer.
    earlier: for a later stretch of a session (docs/stretches.md), the title of its moment so far, so the
    summary knows what it continues; this part alone is summarized.
    model: which Claude model writes it (ingest passes the session's own; None = config.CLAUDE_MODEL).
    style: "conversation" or "standard" (None = config.SUMMARY_STYLE).
    project, has_notes: the session's project and whether it keeps its own notes (facts_prompt).
    start_here: with facts, the project's start-here note as it stands: the call also returns "open_edits" for
    its Open list (open_edits.py). In a session too long for one call only the last, combining call sees it."""
    backend = backend or THINKER
    system, combine = STYLES[style or SUMMARY_STYLE]
    facts = facts and backend == "claude"  # the local model mixed up who said what: no facts
    if facts:
        system, combine = system + "\n" + facts_prompt(project, has_notes), combine + FACTS_COMBINE
    edits = facts and bool(start_here)
    note = f"\n\n---\nThis project's start-here note as it stands now:\n\n{start_here}" if edits else ""
    size = CHUNK_CHARS[backend]
    text = to_text(session)
    if not text.strip():
        return {"title": session.title or "Empty session", "summary": "", "decisions": [], "open_items": [], "keep": "",
                **({"facts": []} if facts else {}), **({"open_edits": []} if edits else {})}
    header = f"Session title: {session.title or '(none)'}\nProject folder: {session.cwd or session.project}\n"
    if earlier:
        header += f"Earlier in this session (already remembered on its own): {earlier}\n"
    header += f"Dates: {session.started[:10]} to {session.ended[:10]}\n\n" if facts else "\n"
    tag = f"summary {session.session_id[:8]}"  # for the call log

    def ask(sys_prompt: str, user: str, purpose: str, last: bool = False) -> dict:
        if last and edits:
            return _ask(sys_prompt + "\n" + open_edits.PROMPT, user + note, backend, purpose, model, facts, True)
        return _ask(sys_prompt, user, backend, purpose, model, facts)

    parts = chunks(text, size)
    if len(parts) == 1:
        return ask(system, header + text, tag, last=True)
    partials = [ask(system, header + f"(Part {i + 1} of {len(parts)})\n\n" + p, f"{tag} part {i + 1}")
                for i, p in enumerate(parts)]
    joined = "\n\n".join(f"Part {i + 1}:\n{json.dumps(p, ensure_ascii=False)}" for i, p in enumerate(partials))
    while len(joined) > size:  # very long sessions: combine in rounds
        groups = chunks(joined, size)
        partials = [ask(system + "\n\n" + combine, g, f"{tag} combine") for g in groups]
        joined = "\n\n".join(f"Part {i + 1}:\n{json.dumps(p, ensure_ascii=False)}" for i, p in enumerate(partials))
    return ask(system + "\n\n" + combine, joined, f"{tag} combine", last=True)
