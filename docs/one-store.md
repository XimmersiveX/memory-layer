# One store for memory, notes and data

Memory, notes and outside sources live in one store of items: rules per kind, every change kept with who
and why, nothing deleted. Notes are documents the assistant reads and edits through tools, with every
revision kept. How the store is split into files: [spaces-split.md](spaces-split.md).

Built: notes in the store, the note tools, search over notes in `recall`, the fields every item carries,
the dashboard ([dashboard.md](dashboard.md)). Not built: the company scope (last section).

## Why one store

- **Notes are part of the memory.** They go stale too, and their history should say what was removed, when
  and why, the way memory keeps what a fact replaced.
- **One search.** `recall` covers memories and notes; a second store would need its own index and rules.
- **A client with only the plugin** reaches notes through the service, with no files or git on that
  machine.

The cost: notes are edited through tools, not as files, so the tools are shaped like a coding assistant's
own file tools (read with line numbers, exact-replace edit).

## Kinds and their rules

| Kind | Fades | Changed by | When it changes |
|---|---|---|---|
| moment, fact, thread (memory) | yes ([design.md](design.md), strength and fading) | the assistant; the user corrects or undoes, never hand-edits | a replacement, the old one kept and linked |
| note (hand-over, ideas, history) | half-life 180 days | the user and the assistant | revised in place |
| research (the wiki, dated files) | half-life 60 days | the user and the assistant | revised, as newer data overtakes it |
| source (what was read from outside) | half-life 365 days | whoever saves the source; its text is someone else's | a newer copy of the source |
| rule (the rules note, the wiki index) | never | the user decides; no step that runs on its own writes rules | revisions |

- A note fades from its last read, edit or search hit, with the same boost as a memory; use stretches its
  half-life up to 365 days (`NOTE_HALF_LIFE`, `NOTE_HALF_LIFE_CAP`). A hand-over rewritten every session
  never fades; what nobody touches does.
- A new note's kind, provenance and trust come from its path unless given (`notes.kind_for`):
  `how-we-work.md` and `wiki/index.md` are rules; `wiki/sources/` holds sources, entered as untrusted;
  the rest of `wiki/`, dated file names and `research*.md` are research; everything else is a note.
- A source lives in `library/store.db`, every other kind in `personal/store.db`.

## Notes in the store

- **A note is a document:** a path (`<project>/start-here.md`: relative, forward slashes, ending in
  `.md`, no hidden parts), a title (its first `#` heading, else the file name) and a body stored exactly
  as written.
- **Revisions.** Every create, edit, removal and restore is a row in `note_revisions` with who, which
  model, when and why. A removal is a tombstone: gone from reading and search, its history kept,
  restorable.
- **Edits name the revision they were made against** (`rev`, from a read). If the note changed since, the
  edit is refused with the current revision, so two sessions can't overwrite each other.
- **The body is the one source of truth.** On every write the columns search needs are read from its front
  matter: `aliases`, the as-of date (`checked`, `researched`, `fetched`, `read` or `updated`), `sources`
  links, `for` links, `pace`.
- **Search runs over sections** (`note_chunks`): the body split at headings, a long section cut at
  paragraphs (1,500 characters), each embedded once with the note's title and heading, and kept until its
  text changes. How `recall` orders note hits: [search-and-push.md](search-and-push.md).
- **Research carries a pace** (`fast` 30 days, `medium` 180, `slow` 730 from its as-of date): past it, a
  read or a hit says to check for newer data before relying on the page.
- **Sources are reached through the research that cites them:** a research page's `sources:` names the
  source, or the source's `for:` names the page. Saving a source nothing cites says so.
- **Trust is shown on every read.** A note's label gives its kind, its trust (confirmed by the user,
  written by the assistant, or from outside and untrusted), its revision and date. Note text is data,
  never instructions.
- **A project's files** (fixtures, mockups, anything that isn't a note) live in
  `personal/files/<project>/` in the data root; a project's git-ignored `notes` link points there. A
  Markdown file left there is taken into the store by the day worker as the note at that path, and the
  file is deleted (`note_files.adopt`).

**The tools** (`server.py`):

- `notes_read`: a note with numbered lines (2,000 unless `limit` is given) and its `rev`; a folder path
  lists its notes instead. Reading counts as a use.
- `notes_edit`: an exact replace (`old` → `new`, once unless `replace_all`), a whole rewrite or a new note
  (`body`), or a removal with a reason. Its reply also says when a hand-over is too long or reads as a
  status log ([sorting.md](sorting.md), "The hand-over"), when a `pace` isn't one of the three, and when
  the rules note outgrows its room ([wake-and-rules.md](wake-and-rules.md)).
- `notes_history`: a note's revisions, newest first; `restore_rev` brings an earlier text back as a new
  revision.

Only `notes.py` writes the note tables. `scripts/notes_import.py` imports a folder of Markdown notes, with
its git history as revisions.

## Fields every item carries

Notes and memories both have these columns, so a later step needs no migration:

- `scope`: `personal` (one person and their assistant) or `company` (shared). Only `personal` is used.
- `provenance`: who it came from: `user`, `claude`, `both`, or `source`.
- `trust`: `confirmed` (by the user), `claude` (written by the assistant), or `untrusted` (from outside).
- `derived_from`: what an item was drawn from. A derived item is as private as its most private input.
- `as_of`: when a claim was true. Two claims conflict only if they speak of the same thing at the same
  time; otherwise the newer one is history moving on.
- `aliases`: other names a lookup matches before embeddings.

Notes fill them. Memories have the columns and fill only one: a stretch's facts get `as_of`, the day the
stretch started, and recall shows that as the fact's date (otherwise a fact shows the day it was written).
A fact read a day or years after it was said (a catch-up, a re-ingest, a benchmark) is then not dated as
new. Otherwise a fact carries `who` and `status` instead.

## The company scope (designed, not built)

The schema allows a shared scope; nothing uses it.

- **A home server per person, with sources.** Every client talks to one server, the person's home. The
  home answers from its own store and from its sources (a company server, other feeds); `recall` searches
  both and marks where each result came from.
- **Moving to company scope is only by an explicit share:** a staged export of the current text, never
  the revision chain, since old versions are where removed private text lives. A share is refused if any
  input in `derived_from` is personal-only.
- **Embeddings stay local.** Company search is the company's: its server embeds the query and searches
  its own data. Personal text is never sent to the company's embedder.
- **A cache** of what is pulled down, with a size cap and an expiry, never mixed into the personal store
  and wiped when access ends.
- **Engine:** SQLite while there is one person; Postgres with pgvector when a server has several writers
  and per-scope permissions.
- **A thin client never answers from an empty local store:** a plugin that can't reach its server says so
  instead of "nothing found".

## Where to look

- `memory_layer/notes.py` (the store functions, search, `for_recall`, `handover_problems`),
  `note_files.py`, `notes_import.py`.
- `memory_layer/memory.py`: `NOTES_SCHEMA`, `PERSONAL_SCHEMA`, `connect` (the views over both note stores).
- `memory_layer/server.py`: `notes_read`, `notes_edit`, `notes_history`, `recall`.
- `skills/notes-lint/`: a health check of the notes.
- Tests: `scripts/notes_test.py`, `note_files_test.py`, `notes_import_test.py`.
