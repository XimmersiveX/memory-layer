"""Shared settings. What a user chooses comes from settings.toml (settings.py); the rest are constants here."""

import os
import shutil
from pathlib import Path

# All private data lives in the data root, outside the code, so an upgrade or a `git clean -fdx` can
# never touch it. Where it is, and the rule that nothing creates the live one: data_root.py.
from memory_layer import data_root, settings  # noqa: E402

DATA_DIR = data_root.root()
DATA_DIR_EXPLICIT = data_root.explicit()
SYSTEM_DIR = data_root.system(DATA_DIR)  # logs, the service token, hook notes, locks, the night's record
LAB_DIR = data_root.lab(DATA_DIR)        # private evidence and benchmark data (never read by the memory)
MEMORY_DB = data_root.store("memory", DATA_DIR)
if DATA_DIR_EXPLICIT:  # a test or scratch run; the live root is only ever made by the installer
    SYSTEM_DIR.mkdir(parents=True, exist_ok=True)

# How the prompts name the user (docs/settings.md). The installer asks; with no name they say "the user".
USER_GIVEN_NAME = settings.get("user.name")  # None when not set
USER_NAME = USER_GIVEN_NAME or "the user"


def as_user(value: str) -> str:
    """'user' for the user's own name, as a model or an older store may give `who` or provenance."""
    return "user" if USER_GIVEN_NAME and value == USER_GIVEN_NAME.strip().lower() else value


def for_user(text: str) -> str:
    """A prompt with `{user}` / `{user's}` filled in (plain replace: prompts hold JSON braces)."""
    possessive = USER_NAME + ("'" if USER_NAME.endswith("s") else "'s")
    return text.replace("{user's}", possessive).replace("{user}", USER_NAME)

# 127.0.0.1, not localhost: on Windows "localhost" tries IPv6 first and every call waited
# about 2 s for the fallback (measured).
OLLAMA_URL = settings.get("embeddings.ollama_url")
# Local derivative of qwen3:4b-instruct-2507-q4_K_M with num_ctx 12288.
# See ollama/memory-qwen3-4b.Modelfile for why. Used for summaries only when THINKER = "local".
LLM_MODEL = settings.get("thinker.local_model")
EMBED_MODEL = settings.get("embeddings.model")
# How long Ollama keeps the embedder loaded after a call. Its default, 5 minutes, unloaded it between
# messages, so the next push waited for a reload: embed p90 946 ms, median 42 ms (over 1,039
# pushes). 639 MB of VRAM; a day keeps it loaded through any working day.
EMBED_KEEP_ALIVE = settings.get("embeddings.keep_alive")
# Qwen3-Embedding expects a task instruction in front of search queries (not in front of
# stored memories). Without it, two generic facts landed in the top 3 of 36 of 89 past
# searches; with it, 2 of 89.
QUERY_INSTRUCTION = ("Instruct: Given a question or topic, retrieve the user's past conversations "
                     "and facts about them that are relevant\nQuery: ")

# How wrap_up's reply starts when the moment was saved. The transcript parser looks for it to tell
# a wrap-up that worked from one that failed (server.py writes it, transcript.py reads it).
WRAP_UP_REPLY = "Wrapped up as moment"
# An older version's reply said "episode"; some archived sessions have that wording.
WRAP_UP_REPLIES = (WRAP_UP_REPLY, "Wrapped up as episode")

# ---------- where a wrap-up came from ----------
# The memory service's unit (and Windows' stdio registration in ~/.claude.json) sets MEMORY_LAYER_CLIENT=code.
# "chat" is only the label of older wrap-ups, from a client that set nothing.
CLIENT = os.environ.get("MEMORY_LAYER_CLIENT", "").strip().lower()
# Claude Code writes each tool call to the session's transcript before the tool runs, so wrap_up can
# find its own session there (folder, cwd, session id). Only transcripts changed this recently are read.
CLAUDE_PROJECTS = Path(os.environ.get("MEMORY_LAYER_CLAUDE_PROJECTS", Path.home() / ".claude" / "projects"))
WRAP_UP_LOOKUP_MINUTES = 10
# The lookup can run before the call is on disk (a race): wrap_up retries for
# this many seconds, then keeps looking in the background this long and relabels the moment if it turns up.
WRAP_UP_RETRY_SECONDS = float(os.environ.get("MEMORY_LAYER_WRAP_UP_RETRY", 5))
WRAP_UP_RECHECK_SECONDS = float(os.environ.get("MEMORY_LAYER_WRAP_UP_RECHECK", 120))
# Where tool_call_hook.py (a PreToolUse hook) leaves the calling session's id and folder before
# wrap_up or remember runs; read first, with the transcript lookup as the fallback.
HANDOFF_DIR = SYSTEM_DIR / "handoff"
HANDOFF_STALE_HOURS = 24  # a hook note this old belongs to a call that never reached the server: removed
# One line per wrap-up lookup (and per background result): when, client, found, how long it took.
WRAP_UP_LOG = SYSTEM_DIR / "wrapups.jsonl"

# ---------- who does the night thinking (thinker.py) ----------
# "claude": `claude -p` on the user's subscription (default). "local": LLM_MODEL above, through Ollama.
THINKER = settings.get("thinker.backend")
# A session's summary is written by the model that had the session (its transcript says which): a
# summary by another model would be a stranger's account of the conversation.
# CLAUDE_MODEL is only the fallback when a transcript names no model, and the model for other thinker jobs.
CLAUDE_MODEL = settings.get("thinker.claude_model")
# The night's model for reading old facts against newer ones (still_true.py).
STILL_TRUE_MODEL = settings.get("thinker.still_true_model")
# How summaries are written (summarize.py): "conversation" (first person, both sides) or "standard"
# (the earlier style, focused on what the user said), kept as a switch.
SUMMARY_STYLE = settings.get("thinker.summary_style")
# The setting, else claude on PATH, else where Claude Code's own installer puts it (~/.local/bin, which
# systemd's user PATH lacks; a link it keeps current across updates).
_LOCAL_CLAUDE = Path.home() / ".local/bin/claude"
CLAUDE_EXE = (settings.get("thinker.claude_exe") or shutil.which("claude")
              or (str(_LOCAL_CLAUDE) if os.access(_LOCAL_CLAUDE, os.X_OK) else None))

# ---------- strength and fading (docs/design.md §3; starting guesses, tune with real use) ----------
# Starting half-life in days by tier.
HALF_LIFE = {tier: settings.get(f"fading.half_life_{tier}") for tier in ("detail", "normal", "key")}
# Meaningful memories fade very slowly, not never (even what matters can change;
# what keeps mattering stays strong through use). A meaningful memory's half-life is at least this.
MEANINGFUL_HALF_LIFE = settings.get("fading.meaningful_half_life")
COLD_BELOW = settings.get("fading.cold_below")  # below this strength a memory is cold: only a jog search finds it
USE_BOOST = 0.25           # a use moves strength this fraction of the way back to 100%
HALF_LIFE_STRETCH = 1.5    # a use multiplies the half-life by this, at most once per calendar day...
# ...up to a cap (past about 400 days, that much retention isn't needed; what is used often
# shouldn't fade). A memory that keeps coming up stays strong
# anyway, because every use boosts it; the cap only limits how long it lasts once it stops coming up.
# Without it the stretch compounded: a 30-day fact used on 7 days reached 513 days in a week.
HALF_LIFE_CAP = settings.get("fading.half_life_cap")  # everything except meaningful: cold ~7 months after its last use
MEANINGFUL_HALF_LIFE_CAP = 730.0  # meaningful: starts at MEANINGFUL_HALF_LIFE, stretches to at most this

# Starting half-life by kind of fact, used when a fact is saved without an explicit tier. Status
# 'lesson' marks a lesson from a mistake; 'correction' means saved with `replaces`. Lessons last long:
# a lesson is used each time it prevents a mistake, and that never shows up as a recall. Use still strengthens everything, up to HALF_LIFE_CAP.
# Every other kind starts at 30 days. Plans and done news once started at 5, decisions at 15: on a replay of the
# uses log those were the facts that came up most often, and most "done" facts are lasting records of how things
# are set up. A plan that goes stale is mostly replaced within days, which makes it cold anyway (docs/design.md §3).
KIND_HALF_LIFE = {
    "correction": 90.0, "lesson": 90.0,
    "decided": 30.0, "stated": 30.0,
    "planned": 30.0, "open": 30.0, "to_check": 30.0, "suggested": 30.0,
    "done": 30.0,
}

# Open threads: an open thread nobody mentions fades from
# this half-life and drops off the list once cold (about 5 weeks), without being marked done.
# Coming up again in a later wrap-up counts as a use, like a memory.
THREAD_HALF_LIFE = 15.0
USES_PER_SEARCH = 3        # a jog's top N results count as a use (recall's and moments' don't: wrap_up names them)...
# ...but only if they match at least this well (when any top hit counted, "banana bread"
# strengthened an unrelated fact at 0.40). Also what a search log line calls found.
USE_MIN_SCORE = 0.45
# Each memory a wrap-up named as used (`used`): one line per memory counted, so a second wrap-up of the
# same session counts it no more.
USED_LOG = SYSTEM_DIR / "used.jsonl"
DUPLICATE_SIMILARITY = 0.92  # remember / wrap_up: a fact this close to a live fact (warm or cold) strengthens it instead
# A stretch's facts: one this close to one the same session saved itself (a replaced one too) is that fact
# reworded. In one review two rewordings scored 0.85 and 0.93 (the 0.93 against a fact
# the session had replaced 17 seconds later), under or hidden from the 0.92 test above.
SAME_SESSION_DUPLICATE_SIMILARITY = 0.80
# Every recall / moments search, one line each: query, top scores, and whether anything reached
# USE_MIN_SCORE, so a search that found nothing leaves a trace too (uses logs only hits).
SEARCH_LOG = SYSTEM_DIR / "searches.jsonl"
# Each recall's transcript passages (session, turn, score, both ranks), and the index's catch-ups and errors.
PASSAGE_HITS_LOG = SYSTEM_DIR / "passage_hits.jsonl"
INDEX_LOG = SYSTEM_DIR / "transcript_index.jsonl"

# ---------- automatic recall, the push (docs/search-and-push.md) ----------
# push_hook.py runs on every message the user sends in Code. "on": it searches,
# logs, and puts what it picks into Claude's context. "shadow": searches and logs, pushes nothing.
# "off": does nothing. The cutoff was set from the shadow log.
PUSH_MODE = settings.get("push.mode")
PUSH_LOG = SYSTEM_DIR / "pushes.jsonl"
# The session's own judgment of each push, written by wrap_up.
PUSH_LABEL_LOG = SYSTEM_DIR / "push_labels.jsonl"
PUSH_MIN_SCORE = settings.get("push.min_score")  # push at this score or above (recall's use floor is 0.45)
# A moment needs this much: 0.71 (between 0.68 and 0.71 only 1 of 11 moments fit).
PUSH_MIN_SCORE_MOMENT = settings.get("push.min_score_moment")
# Feedback mode (docs/settings.md, section 4): Claude reports each push and labels them at wrap-up. How
# memory-layer was tuned; on for us, off by default.
FEEDBACK = settings.get("feedback.mode") == "on"
PUSH_MAX = settings.get("push.max")  # at most this many per message
PUSH_MIN_WORDS = 4         # shorter messages ("ok", "yes, do it") push nothing
PUSH_REPEAT_MINUTES = 30   # a memory pushed in this session less than this long ago isn't pushed again
PUSH_LOG_TOP = 8           # warm hits logged per message, so cutoffs and running scores can be replayed
PUSH_LOG_COLD = 3          # cold moments logged per message (point 12: they'll need a higher bar)
PUSH_EMBED_TIMEOUT = 5.0   # seconds; if Ollama is slower or down, push nothing rather than hold the message

# ---------- ingest ----------
# Ingest moments start weaker than wrap-up moments (which stay 'key'): Claude wrote a wrap-up with
# the whole conversation in view. Starting every ingest moment at 'key' (90 days) put one- or two-turn
# sessions level with a long design talk.
INGEST_TIER = "normal"         # 30 days
SHORT_SESSION_TURNS = 2        # sessions with this many turns or fewer...
SHORT_SESSION_TIER = "detail"  # ...start at 15 days. Nothing is skipped: use lifts what matters.
# A stretch ends after this many quiet minutes (docs/stretches.md): until then its last stretch is still going
# (otherwise ingest can summarize the very session that started it).
STRETCH_GAP_MINUTES = settings.get("capture.stretch_gap")
INGEST_MAX_TRIES = 3   # tries, a day apart, a session may fail (summary, saving its facts, reading it) before ingest gives up on it
INGEST_RETRY_HOURS = 20  # after a failure a session waits this long, so the worker's 10-minute runs count as one try a day
MIN_STRETCH_CHARS = 4000  # a later stretch with less new dialogue than this makes no moment of its own

# ---------- the night run and the finder (memory_layer/night.py, finder.py) ----------
NIGHT_LOCK_STALE_HOURS = 12  # a lock this old is a crash's; a catch-up night can run for hours, the timer once a day
NIGHT_WAIT_OLLAMA_S = 60     # how long the night waits for Ollama it started (Windows)
FINDER_LIMIT = 5             # merges applied a night (or a finder run); GBrain caps at five
RESUMED_MIN_SHARED = 20      # shared messages before two transcripts count as one conversation
RESUMED_MIN_CONTAINED = 0.8  # ...and the shorter one's share of its messages found in the longer one
# The still-true pass (memory_layer/still_true.py, docs/sorting.md; on a replay, settling memories
# scored 0.67-0.85 among the 4 nearest newer ones)
STILL_TRUE_MIN_AGE_DAYS = 7  # a fact younger than this isn't read yet
STILL_TRUE_NEAR = 4          # newer memories shown per fact
STILL_TRUE_MIN_SCORE = 0.65  # a newer memory below this isn't on the same subject; none above it: no read
STILL_TRUE_BATCH = 10        # facts per Claude call
STILL_TRUE_CALLS = 3         # calls a night; the rest wait a night
# The second look: facts the pass answered `check` read again in one call with read-only tools (thinker.Tools).
# On a replay (26 facts) the tools left 0 of 6 checks open, at about 3x a plain call's tokens.
STILL_TRUE_TOOL_FACTS = settings.get("still_true.tool_facts")  # facts a night; 0: no second look
# Folders it may read, separated like PATH (":", on Windows ";"; default: memory-layer's own code), and extra
# commands, ","-separated.
STILL_TRUE_TOOL_DIRS = tuple(Path(d).expanduser() for d in (settings.get("still_true.tool_dirs") or "").split(os.pathsep)
                             if d.strip()) or (Path(__file__).resolve().parent.parent,)
STILL_TRUE_TOOL_COMMANDS = tuple(c.strip() for c in (settings.get("still_true.tool_commands") or "").split(",")
                                 if c.strip())

# ---------- the thinker and summaries (memory_layer/thinker.py, summarize.py, stretch_facts.py) ----------
CLAUDE_TIMEOUT_S = 900  # one claude -p call
# ~4 chars per token. Local model: 12,288 tokens of context; leave room for the prompt and the answer.
# Claude: 200k tokens of context; ~100k of dialogue leaves plenty of room. Nearly every session fits whole.
CHUNK_CHARS = {"local": 24_000, "claude": 400_000}
MIN_QUOTE_WORDS = 2  # a stretch fact's quote this long at least; 4 dropped true facts with short quotes ("Yes, 75-80%")

# ---------- the push hook's log and the wrap-up lookup (push_hook.py, server.py, transcript.py) ----------
RECALL_NOTE_MINUTES = 1            # recall takes only a hook note this fresh (queries repeat; a stray note must not cross sessions)
RECALL_PUSHED_GIST_CHARS = 80      # recall's one line for a memory just pushed into the session: this much of it
PUSH_LOG_PROMPT_CHARS = 500         # how much of the message the push log keeps (the full text is in the archived transcript)
PUSH_REPEAT_TAIL_BYTES = 1_000_000  # bytes of pushes.jsonl read for the repeat check (PUSH_REPEAT_MINUTES)
PUSH_WRAP_UP_MAX_WORDS = 30         # "let's wrap up" pushes nothing only in a message this short
WRAP_UP_TAIL_BYTES = 1_000_000      # the wrap_up call looked for was written seconds ago, at the end of the transcript

# ---------- the store: ids, review, nearby lines, the wake note (memory_layer/memory.py) ----------
SHORT_ID = 8                # characters of the id shown in recall lines and accepted by `replaces`
NEAR_THREADS = 5            # open threads shown to a wrap-up as maybe finished by it
NEAR_THREAD_SCORE = 0.40    # ...at least this close to the session's moment
NEAR_FACTS = 2              # live facts shown under a newly saved fact or decision, as maybe made wrong by it
NEAR_FACT_SCORE = 0.75      # a new fact against any live fact
NEAR_DECISION_SCORE = 0.65  # a wrap-up's decision against decided facts (decision lines score lower)
REPEAT_LESSON_SCORE = 0.80  # a new lesson this close to a lesson from another session: learned before.
                            # Checked on 112 lessons: 4 pairs at 0.80+ from different
                            # sessions, all real repeats; 0.79 was already two different lessons. Most repeats score
                            # lower (0.40-0.70: same mistake, other topic), so the night's repeat step reads for those.
REVIEW_DAYS = 14            # an unanswered proposal expires after this
REVIEW_MAX_FACTS = 6        # facts saved from one stretch at most
INGEST_LOCK_STALE_HOURS = 3   # an ingest lock this old is a crashed run's (a whole night's ingest takes well under that)
NIGHT_INGEST_WAIT_S = 1800  # the night's ingest waits this long for a day worker's run to finish (memory_layer/worker.py)
REPEAT_MAX_LINKS = 5        # repeat groups linked a night (memory_layer/repeats.py); the first night links all it finds
NIGHT_SHOWN_HOURS = 36      # the wake note shows the last night run this long after it finished
WAKE_MOMENTS = 5            # sessions in the wake note
WAKE_THREADS = 8            # open threads in the wake note
WAKE_LINE = 150             # characters per thread line in the wake note
WAKE_LOCK_WAIT_MS = 2000    # a session's hand-over claim waits this long for another writer, then shows unclaimed
# A session's wake (docs/wake-and-rules.md): about the folder it opens in.
WAKE_HERE_THREADS = 5       # this project's open threads in a session's wake note
WAKE_LEFT_OPEN = 4          # open items shown from an unwrapped session's moment (memory.handover_items)
WAKE_DUE_DAYS = 7           # a dated thread from any project shows from this many days before its date to as many after
WAKE_DUE_THREADS = 3        # at most this many of those
WAKE_HOME_PROJECT = settings.get("wake.home_project")  # the folder whose sessions also see the night run
WAKE_RULES_NOTE = settings.get("wake.rules_note")  # the rules every session gets with its wake note
WAKE_MAX_CHARS = 9000       # the whole hook text; Claude Code cuts a hook's context at 10,000 (measured)
WAKE_RULES_WARN_CHARS = 6000  # notes_edit on the rules note says so past this, so the note keeps room

# ---------- passages: exact words from an archived transcript (memory_layer/passages.py) ----------
PASSAGE_CHUNK_CHARS = 1500      # a long turn is split into pieces this long; each piece is embedded and ranked
PASSAGE_NEIGHBOR_CHARS = 400    # the turns either side of a hit, trimmed to this much, for context
PASSAGE_MAX = 8                 # most passages one call returns
EMBED_BATCH = 64                # texts per Ollama call in memory.embed_many (the longest session's 259 turns took 9.5 s)

# ---------- the transcript index: every session's words, searched by recall (memory_layer/transcript_index.py) ----------
# Replayed on 30 "memory doesn't have it" claims and 315 logged searches (docs/service.md, "The index").
RECALL_PASSAGES = settings.get("recall.transcript_passages")  # passages recall adds after its hits; 0: none
RECALL_PASSAGE_CHARS = 1000     # each shown up to this long (a piece is up to PASSAGE_CHUNK_CHARS)
INDEX_CANDIDATES = 30           # the best this many by meaning and by keyword are fused (reciprocal rank)
INDEX_RRF_K = 60                # reciprocal-rank constant: 1 / (K + rank)
INDEX_EMBED_BATCH = 16          # pieces per Ollama call while indexing: a push's embedding waits behind one batch at most

# ---------- the memory service (memory_layer/service.py, docs/service.md) ----------
# One process serving the MCP tools over HTTP and the push, on this machine by default (on
# another machine, the host becomes its LAN address). Clients send the token in a header.
SERVICE_HOST = settings.get("service.host")
SERVICE_PORT = settings.get("service.port")
SERVICE_STOP_SECONDS = 3  # on stop, open connections (Claude Code's MCP stream) get this long, then close
SERVICE_URL = os.environ.get("MEMORY_LAYER_URL", f"http://{SERVICE_HOST}:{SERVICE_PORT}")
SERVICE_TOKEN_FILE = SYSTEM_DIR / "service.token"  # made on the service's first start; never committed (data/)
PUSH_CLIENT_TIMEOUT = 6.0  # the push hook's wait for the service: above PUSH_EMBED_TIMEOUT, which bounds Ollama inside it

# ---------- /turns: the service's copy of each session (docs/service.md, "Transcripts") ----------
TURNS_RESULT_CAP = 16384       # a tool result's bytes kept whole; longer ones are cut, their length noted (19 of 2,425 cut)
TURNS_BATCH_BYTES = 4_000_000  # most converted bytes one /turns request carries; a long session goes in several
TURNS_STOP_TIMEOUT = 5.0       # the Stop hook's wait for each /turns reply (it runs after a reply, nobody waits on it)
TURNS_END_TIMEOUT = 1.2        # SessionEnd's (Claude Code gives the hook about 1.5 s); a miss is caught up later
TURNS_CATCHUP_DAYS = 30        # SessionStart's catch-up looks at session files changed this recently

# ---------- notes in the store (ADR-001, docs/one-store.md) ----------
# Notes are documents: a path, a body, every change kept as a revision. They fade by kind from their last
# read, edit or recall hit (notes go stale too, research fastest); a rule never fades.
# Starting values, to be tuned from use.
NOTE_KINDS = ("note", "research", "source", "rule")
NOTE_HALF_LIFE = {"note": 180.0, "research": 60.0, "source": 365.0, "rule": None}
NOTE_HALF_LIFE_CAP = 365.0       # how far use may stretch a note's half-life
NOTE_CHUNK_CHARS = 1500          # a section longer than this is cut at paragraph breaks for search
RECALL_NOTES = 3                 # notes recall adds after the memories (score USE_MIN_SCORE or exact name)
# The search order. A research page's `pace:` says how fast its subject
# moves: past this many days from its as-of (`checked:`), Claude checks for newer before relying on it.
PACE_DAYS = {"fast": 30, "medium": 180, "slow": 730}
NAME_MIN_CHARS = 4               # a title or alias this long or longer, found in a query as whole words, comes first
NAMES_IN_QUERY = 2               # at most this many notes come first that way, longest names first
NOTE_READ_LIMIT = 2000           # lines notes_read returns when no limit is given (like Claude Code's Read)
NOTE_FIND_PARTS = 3              # parts (sections, long ones cut as search cuts them) notes_read returns for a query
NOTE_FIND_LINES = 80             # lines shown of each; a longer part says where it ends
NOTE_PROVENANCE = ("user", "claude", "both", "source")   # who it came from
NOTE_TRUST = ("confirmed", "claude", "untrusted")        # confirmed by the user / written by Claude / from outside
# Where the importer finds a notes home to import (scripts/notes_import.py), e.g. the archived one in backups/.
# Nothing writes notes out as files.
NOTES_HOME = Path(os.environ.get("MEMORY_LAYER_NOTES_HOME", Path(__file__).resolve().parent.parent.parent / "notes"))
