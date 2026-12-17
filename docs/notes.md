# Notes: the layout the skills and the wake note expect

Notes are documents in the store, read with `notes_read` and changed with `notes_edit`.

This page is the layout: which note goes where, and what reads it.

Nothing here is enforced except where it says so. It is what the wake note, the tools' replies and the
skills assume.

More: how notes are stored, their kinds and revisions, [one-store.md](one-store.md).

## The paths

| Path | What it holds | What reads it |
|---|---|---|
| `how-we-work.md` | The rules every session gets. A new install starts with a short one (`templates/how-we-work.md`). | Every wake ([wake-and-rules.md](wake-and-rules.md)). |
| `<project>/start-here.md` | The project's start-here note: what it is, how to run it, gotchas, what's settled, and a short Open list. | The wake note's last line points at it; the wrap-up skill keeps it current, and a stretch with no wrap-up updates its Open list ([changes.md](changes.md)); `notes_edit` says when it grows past 80 lines or reads as a status log. |
| `<project>/history.md` | What got done: an entry per piece of work, each under its own dated `##` heading so the outline and search point into it; earlier months move to `history-<year>-<month>.md`. | The wrap-up skill adds to it; `notes-lint` flags a section over 15k characters. |
| `<project>/ideas.md` | Ideas, discussion, decisions not yet taken. | Search. |
| `wiki/<Page>.md` | Research worth keeping across projects. | Search; a page past its `pace` says to check for newer data. |
| `wiki/index.md` | The wiki's contents page. A rule: it never fades. | Search. |
| `wiki/sources/<name>.md` | What was read from outside, kept as it was. Entered as untrusted. | Reached through the research page that cites it. |

### The project name

`<project>` is the project folder's last part. It is the same name the wake note matches a session's
folder by: a session opened in `~/code/garden` reads `garden/start-here.md`.

Code: `memory.folder_name`.

### A note's kind

A note's kind comes from its path:

| Path | Kind |
|---|---|
| `how-we-work.md`, `wiki/index.md` | rule (the two rules above) |
| under `wiki/sources/` | source |
| the rest of `wiki/`, dated file names, `research.md`, `research-*.md` | research |
| everything else | a plain note |

Any other path works; it is a plain note.

Code: `notes.kind_for`.

## The start-here note

`start-here.md` is the one note a project should have. It holds what stays true, and what is open:

- what the project is, how to run and test it, the gotchas, what's settled;
- **Open:** one line each: what, waiting on whom, how to check.

What stays out of it:

- Finished work goes to `history.md`.
- How things stand lives in the thing itself (the code, `git log`, the logs). So the start-here note doesn't
  repeat it and can't go stale on it.

Every session in the project starts with it: a SessionStart hook of its own sends it in full
([wake-and-rules.md](wake-and-rules.md), "The start-here note"). Every read of it comes with a line
saying it is a snapshot.

It changes at wrap-up (the `memory-wrap-up` skill), not mid-session: results go to `history.md` as they
come. It is not the wake note's hand-over, the short message one session leaves the next
([wake-and-rules.md](wake-and-rules.md), "The hand-over").

More: [sorting.md](sorting.md), "The start-here note".

## Front matter

A note may start with front matter between `---` lines. The store reads these keys from it on every
write. The rest is kept as written.

| Key | For |
|---|---|
| `aliases` | Other names the note is found by. |
| `updated`, `checked`, `researched`, `fetched`, `read` | The as-of date shown with the note. |
| `pace` | For research: `fast` (30 days), `medium` (180) or `slow` (730) from the as-of date. |
| `sources` | On a research page: links to the sources it rests on, `"[[sources/name]]"`. |
| `for` | On a source: the research page it was read for, `"[[Page]]"`. |

The notes-lint skill also reads a start-here note's `status`: it checks projects marked `active`.

## Files that aren't notes

- A project's fixtures, mockups and other files live in `personal/files/<project>/` in the data root.
- A git-ignored `notes` link in the project's folder can point there.
- A Markdown file left in it becomes the note at that path on the worker's next run, and the file is
  removed.

Code: `note_files.adopt`.

## Where to look

| Where | What is there |
|---|---|
| `memory_layer/notes.py` | `kind_for`, `start_here_problems`, the front matter readers |
| `skills/memory-wrap-up/`, `skills/memory-keep/`, `skills/notes-lint/` | What each does with these notes |
| `templates/how-we-work.md` | The starter rules; `scripts/install.sh` puts it in a new data root |
