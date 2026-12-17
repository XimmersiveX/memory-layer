---
name: notes-lint
description: Health check of the notes in memory-layer's store, Karpathy's "lint" step. Use when the user asks to lint, health-check or tidy the notes, the wiki or the projects' start-here notes, or asks what in the notes is stale, broken or contradictory. Reports findings and proposes fixes; edits only what the user approves.
---

# Notes lint

The notes drift the way instructions do: start-here notes fall behind the code, decisions stay buried
in `ideas.md`, wiki pages go stale, links break. This finds that, in two passes, and changes nothing
until the user says which fixes to make. It is separate from the night run, which looks after the memory
store's facts and moments.

## 1. The mechanical pass

Run the script next to this file (Windows `python`, Linux and macOS `python3`; don't use `python3` on
Windows, it can open the Microsoft Store). It reads the notes, read-only, from the personal and library
stores in the data root (or the one at `MEMORY_LAYER_DATA`):

    python <memory-layer>/skills/notes-lint/lint_notes.py

It lists broken or ambiguous links, missing properties, files over their line limit, sections over
about 15,000 characters (search can't point into them; wiki sources excepted), active projects
gone quiet (14+ days), wiki pages to check again (180+ days), sources nothing links to, and project
names without a `start-here.md`. Exit 0 means none.

## 2. The reading pass

Read, don't skim (`notes_read`). For each project with `status: active` (from the
`start-here.md` properties):

- **start-here vs reality.** Find the repo (the folder whose `notes` link points at `personal/files/<project>`: often
  under a projects folder such as `~/Work/<repo>` or `C:\dev\<project>`). Compare `git log --since=<updated>` with the start-here note: work done but
  not recorded, Open items already done, status prose that belongs in `history.md` or in the thing
  itself (`notes.start_here_problems` flags size and status words).
- **start-here vs AGENTS.md.** Anything that contradicts how the repo says to work.
- **ideas.md.** Decisions sitting in the discussion that should have moved to `AGENTS.md` or
  `start-here.md`; discussion of things long settled.
- **history.md.** One entry per finished step, each under its own dated heading (`## 12-17, what`), a line or
  two each, no pasted start-here notes; past about 100k characters, earlier months move to
  `history-<year>-<month>.md`.

For the wiki:

- Claims a later session overturned (search memory-layer with `recall` on the page's topic).
- Pages with no saved source in `wiki/sources/`, where the source is still reachable.
- `summary`, `area` and `checked` still fitting the page.

For `how-we-work.md`: rules that no longer match what's done, and "still to do" items already done.


## 3. The report

One list for the user, grouped by file, most useful first. Each finding: what's wrong, the evidence (a
line, a commit, a memory), and the fix proposed. Say what wasn't checked (a repo not found, a source
offline). Keep it to what matters: a missing comma is not a finding.

Then wait. Make only the fixes the user picks, each through `notes_edit`, run the script again, and add one line to the
touched project's `history.md` if a start-here note changed.
