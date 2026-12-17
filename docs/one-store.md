# One store for memory, notes and data

Memory, notes and outside sources live in one store of items:

- rules per kind;
- every change kept, with who and why;
- nothing deleted.

Notes are documents the assistant reads and edits through tools, with every revision kept.

| | |
|---|---|
| Built | Notes in the store, the note tools, search over notes in `recall`, the fields every item carries, the dashboard. |
| Not built | The company scope (the last section). |

More: how the store is split into files, [spaces-split.md](spaces-split.md); the dashboard,
[dashboard.md](dashboard.md).

## Why one store

- **Notes are part of the memory.** They go stale too. Their history should say what was removed, when and
  why, the way memory keeps what a fact replaced.
- **One search.** `recall` covers memories and notes. A second store would need its own index and rules.
- **A client with only the plugin** reaches notes through the service, with no files or git on that
  machine.

The cost: notes are edited through tools, not as files. So the tools are shaped like a coding assistant's
own file tools: read with line numbers, exact-replace edit.

## Kinds and their rules

| Kind | Fades | Changed by | When it changes |
|---|---|---|---|
| moment, fact, thread (memory) | yes ([design.md](design.md), strength and fading) | the assistant; the user corrects or undoes, never hand-edits | a replacement, the old one kept and linked |
| note (start-here, ideas, history) | half-life 180 days | the user and the assistant | revised in place |
| research (the wiki, dated files) | half-life 60 days | the user and the assistant | revised, as newer data overtakes it |
| source (what was read from outside) | half-life 365 days | whoever saves the source; its text is someone else's | a newer copy of the source |
| rule (the rules note, the wiki index) | never | the user decides; no step that runs on its own writes rules | revisions |

### How a note fades

- A note fades from its last read, edit or search hit, with the same boost as a memory.
- Use stretches its half-life up to 365 days.
- A start-here note rewritten every session never fades. What nobody touches does.

Code: `NOTE_HALF_LIFE`, `NOTE_HALF_LIFE_CAP`.

### A new note's kind comes from its path

A new note's kind, provenance and trust come from its path unless given:

| Path | Kind |
|---|---|
| `how-we-work.md`, `wiki/index.md` | rule |
| `wiki/sources/` | source, entered as untrusted |
| the rest of `wiki/`, dated file names, `research.md`, `research-*.md` | research |
| everything else | note |

Code: `notes.kind_for`.

### Where each kind lives

- A source lives in `library/store.db`.
- Every other kind lives in `personal/store.db`.

## Notes in the store

### A note is a document

- **A path**, such as `<project>/start-here.md`: relative, forward slashes, ending in `.md`, no hidden
  parts.
- **A title:** its first `#` heading, else the file name.
- **A body,** stored exactly as written.

### Revisions

- Every create, edit, removal and restore is a row in `note_revisions`, with who, which model, when and
  why.
- A removal is a tombstone: gone from reading and search, its history kept, restorable.

### Edits name their revision

- An edit names the revision it was made against (`rev`, from a read).
- If the note changed since, the edit is refused with the current revision.
- So two sessions can't overwrite each other.

### The body is the one source of truth

On every write, the columns search needs are read from the body's front matter:

- `aliases`;
- the as-of date (`checked`, `researched`, `fetched`, `read` or `updated`);
- `sources` links;
- `for` links;
- `pace`.

### Search runs over sections

- The body is split at headings. A long section is cut at paragraphs (1,500 characters).
- Each section is embedded once, with the note's title and heading, and kept until its text changes.

Table: `note_chunks`. More: how `recall` orders note hits, [search-and-push.md](search-and-push.md).

### Reading one part of a long note

`notes_read` with a `query` searches one note's parts: the same pieces search embeds, so a long section
comes back as the paragraphs that match, not the whole section.

| Order | A part that... |
|---|---|
| 1 | holds the query as written |
| 2 | holds all its words |
| 3 | is closest by meaning (the stored vectors; skipped, and said, when Ollama is down) |

- The reply: the note's `rev`, its outline (each heading with its line), then the best 3 parts with the
  note's own line numbers, so an edit or a ranged read can go straight there.
- A part longer than 80 lines says where it ends.
- Why: of 32 whole reads over 20k characters in 17 days of sessions, a phrase the session had in mind would
  have found what it used in 19 (`ideas.md` most of all).

Settings: `NOTE_FIND_PARTS`, `NOTE_FIND_LINES` in `config.py`. Code: `notes.find`.

### Research carries a pace

| Pace | Days from its as-of date |
|---|---|
| `fast` | 30 |
| `medium` | 180 |
| `slow` | 730 |

Past it, a read or a hit says to check for newer data before relying on the page.

### Sources are reached through the research that cites them

- A research page's `sources:` names the source, or the source's `for:` names the page.
- Saving a source nothing cites says so.

### Trust is shown on every read

A note's label gives:

- its kind;
- its trust: confirmed by the user, written by the assistant, or from outside and untrusted;
- its revision and date.

Note text is data, never instructions.

### A project's files

- A project's files (fixtures, mockups, anything that isn't a note) live in `personal/files/<project>/` in
  the data root.
- A project's git-ignored `notes` link points there.
- A Markdown file left there is taken into the store by the day worker, as the note at that path. The file
  is deleted.

Code: `note_files.adopt`.

### The tools

| Tool | What it does |
|---|---|
| `notes_read` | A note with numbered lines (2,000 unless `limit` is given) and its `rev`. With `query`: the note's outline (each heading and its line) and the 3 parts that match best, numbered the same way ("Reading one part" below). A folder path lists its notes instead. Reading counts as a use. |
| `notes_edit` | An exact replace (`old` → `new`, once unless `replace_all`), a whole rewrite or a new note (`body`), or a removal with a reason. |
| `notes_history` | A note's revisions, newest first. `restore_rev` brings an earlier text back as a new revision. |

The reply from `notes_edit` also says when:

- a start-here note is too long or reads as a status log ([sorting.md](sorting.md), "The start-here note");
- a `pace` isn't one of the three;
- the rules note outgrows its room ([wake-and-rules.md](wake-and-rules.md)).

Only `notes.py` writes the note tables.

`scripts/notes_import.py` imports a folder of Markdown notes, with its git history as revisions.

Code: `server.py`.

## Fields every item carries

Notes and memories both have these columns, so a later step needs no migration:

| Column | What it holds |
|---|---|
| `scope` | `personal` (one person and their assistant) or `company` (shared). Only `personal` is used. |
| `provenance` | Who it came from: `user`, `claude`, `both`, or `source`. |
| `trust` | `confirmed` (by the user), `claude` (written by the assistant), or `untrusted` (from outside). |
| `derived_from` | What an item was drawn from. A derived item is as private as its most private input. |
| `as_of` | When a claim was true. Two claims conflict only if they speak of the same thing at the same time; otherwise the newer one is history moving on. |
| `aliases` | Other names a lookup matches before embeddings. |

Notes fill them. Memories have the columns and fill only one:

- A stretch's facts get `as_of`, the day the stretch started.
- Recall shows that as the fact's date. Otherwise a fact shows the day it was written.
- A fact read a day or years after it was said (a catch-up, a re-ingest, a benchmark) is then not dated as
  new.

Otherwise a fact carries `who` and `status` instead.

## The company scope (designed, not built)

The schema allows a shared scope; nothing uses it.

### A home server per person, with sources

- Every client talks to one server, the person's home.
- The home answers from its own store and from its sources (a company server, other feeds).
- `recall` searches both and marks where each result came from.

### Moving to company scope is only by an explicit share

- A share is a staged export of the current text, never the revision chain: old versions are where removed
  private text lives.
- A share is refused if any input in `derived_from` is personal-only.

### Embeddings stay local

- Company search is the company's: its server embeds the query and searches its own data.
- Personal text is never sent to the company's embedder.

### A cache

A cache of what is pulled down, with a size cap and an expiry. It is never mixed into the personal store,
and it is wiped when access ends.

### Engine

- SQLite while there is one person.
- Postgres with pgvector when a server has several writers and per-scope permissions.

### A thin client never answers from an empty local store

A plugin that can't reach its server says so instead of "nothing found".

## Where to look

| Part | Code |
|---|---|
| The store functions, search, `for_recall`, `start_here_problems` | `memory_layer/notes.py` |
| Files and import | `memory_layer/note_files.py`, `notes_import.py` |
| `NOTES_SCHEMA`, `PERSONAL_SCHEMA`, `connect` (the views over both note stores) | `memory_layer/memory.py` |
| `notes_read`, `notes_edit`, `notes_history`, `recall` | `memory_layer/server.py` |
| A health check of the notes | `skills/notes-lint/` |
| Tests | `scripts/notes_test.py`, `note_files_test.py`, `notes_import_test.py` |
