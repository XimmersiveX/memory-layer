# Sorting memory by how fast it goes stale

Claude organizes its own memory so that what it reads stays true.

## Why

When Claude makes a wrong claim, it usually comes from current state stored as prose. Of 20 lessons about
wrong claims, about 10 started from a hand-over line, the wake note, a pushed memory or a summary that had
gone stale. Stale facts also keep getting pushed: one fact about a notes setup that had been dropped was
pushed 10 more times over the following days.

## The shape

1. **Things that stay true** are kept as facts: who the person is, their preferences, decisions with
   their reasons, and lessons.
2. **Current state is never stored as prose.** A fact says what happened and when ("on <date> notes moved
   into the store"), or it points to where the live state is (a command, a file, a tool), never "X is Y now".
3. **History** is moments: dated, never edited, and read as the past.
4. **The hand-over is a short structured list** (step 3).

## Sorting a fact

`memory.sort_fact` does one of two things to a live fact:
- **Rewrite** (`text=`): the fact becomes the dated history that stays true. The old fact goes cold,
  linked as a correction. The new fact keeps its writer and status, unless `status` is given, for example
  when an open question is now settled.
- **Retire** (`by=`): the fact goes cold behind a live fact that already says what came of it.

Each sort is a `sorted` row in `changes`, like every change made at once (`docs/changes.md`). `review` lists it and
`review(undo=[id])` takes it back. An undone rewrite brings the old fact back and puts the new one cold
behind it. Nothing is deleted. Test: `scripts/sorting_test.py`.

The rule is the one for every change (`docs/changes.md`): Claude decides and applies, logged and undoable. A fact holding
the user's own words or decisions changes only when newer memory shows the user changed it.

## Keeping it sorted (step 2)

Pushes already show each fact's date and say "true as of their date", and stale facts still misled.
Preferring facts that stay true in pushes wouldn't help either: "done" facts were used about as often as
"stated" ones (34 of 70 against 36 of 83). The gap was that nothing went back and replaced an old fact once
things changed. Three parts close it:

1. **The still-true pass** (`memory_layer/still_true.py`, night step 3c, after repeats).
   - **What it reads:** live facts at least 7 days old, not lessons, that are worded as a snapshot
     (`memory.SNAPSHOT_WORDING`) or have a state status (done, open, planned, to_check). A fact is read
     only if a newer memory scores 0.65 or more among its 4 nearest; with nothing newer nearby, memory
     can't settle it.
   - **How:** one `claude -p` call per 10 facts, at most 3 calls a night, each fact with its newer
     memories in full.
   - **The answers:** keep, rewrite (the dated history that stays true), retire (a newer live fact already
     says what came of it), or check (only the machine or the code can tell).
   - **What happens:** a rewrite or retire goes through `sort_fact`, logged and undoable. The prompt carries
     `memory.USER_DECISIONS_RULE`.
   - **The log:** every verdict goes to `system/still_true.jsonl`. A fact is read again only when a newer
     memory has come since. The morning line gives the counts.
   - **By hand:** `python -m memory_layer.still_true --list` lists the candidates; `--dry-run` decides
     without changing or logging anything.
2. **`remember(replaces=…)` is logged** as a `replaced` change (`memory.log_replacement`, the same undo as
   a sort), so a correction made during a session can be undone from `review` too.
3. **`remember` and `wrap_up` note snapshot wording.** A new fact that reads like "Since X, Y is…" gets a
   short note suggesting dated history or a pointer to the live state. It's mechanical, at the moment a fact
   is written: replays showed that rule lines alone don't change behaviour. The night's facts prompt for
   sessions without a wrap-up (`summarize.facts_prompt`) asks for dated history too. The measure is the
   share of new facts with snapshot wording (17% when this went in).

Tests: `scripts/still_true_test.py`; the night order in `scripts/night_test.py`.

**What it doesn't cover.** Of the 13 facts ever labelled stale when pushed, the pass reads 7: 5 by their
wording, 2 by their status. Most of the other 6 are decisions reversed later, and decided facts aren't read.

**Notes as evidence: replayed, not added.** Over 60 facts, adding the best two note sections per fact didn't
fix the one wrong rewrite the pass had made (the settling line sat in a long section of other dated lines
and ranked 11th), and surfaced 4 stale facts the pass had kept. About 5% of verdicts differ between runs
anyway. Similarity over sections is too loose to add for 4 in 60; matching single dated history lines would
need its own replay first.

## The hand-over (step 3)

A project's hand-over (`<project>/start-here.md`) is what the wake note and a new session read first.
Measured: 6 of 13 hand-overs were over 80 lines, mostly finished work told in status words ("LIVE",
"deployed", counts), which go stale the day after.

**The shape:** What this is; **Open**, one line each: what, waiting on whom (the user, Claude, a date), how
to check; Running it; Gotchas; Settled (decisions not to bring up again). How things stand lives in the
thing itself (git log, the live site, the logs). A finished item is deleted and gets a line in the
project's `history.md`. Open items stay in the hand-over, not in memory threads.

**The check** (`notes.handover_problems`): when `notes_edit` saves a `start-here.md` that is over 80 lines
or has more than 3 status words, its reply says so, with the shape (`notes.HANDOVER_HINT`). It never
refuses. The `memory-wrap-up` and `notes-lint` skills describe the same shape.

## Measured, nothing built

**One home per claim.** Every current home (notes, each repo's `AGENTS.md` and `CLAUDE.md`, `docs/`; history
left out) was split into paragraphs and compared with every fact by embedding. 46 of 734 live facts (6%)
had a near-copy (0.80+) elsewhere, mostly project facts written both in memory and in the project. None of
the 95 replaced facts still had its old wording in a current home, so the copies hadn't drifted. Wrong
claims came from status prose, not from claims kept twice.

**How many facts a wrap-up saves** (0 to 6). Over 573 wrap-up facts:
- **They are used like other facts:** 42% ever used (recall, or a push its session drew on), against 52% of
  `remember` facts.
- **The moment can't stand in for them:** 16% are said in their moment's summary, decisions or open items.
  Rerunning the 211 searches that used one, without wrap-up facts, found the fact's moment in the top 5
  only 10% of the time. 175 used facts were carried by nothing else, mostly about the person, and lessons.
- **Nothing known when a fact is written predicts its use.** Cutting state statuses and snapshot wording
  would drop 131 facts used at 49%, against 40% for the rest. Position in the wrap-up, its size and who
  it is about all range 27-51% with no pattern. An unused fact costs little: it reaches a session only
  through a search or a push.

So the count stays; the wording changed (snapshot notes, above).
