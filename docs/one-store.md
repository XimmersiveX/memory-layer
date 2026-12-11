# One store for memory, notes and data

Memory, notes and data live in one store of items, with rules per kind, every change kept as a revision
with who and why, in scopes. Built: notes in the store, the note tools, the fields every item carries, the
plugin as the client (`docs/plugin.md`), the dashboard (`docs/dashboard.md`). Not built: the company scope
(below).

## Why one store

- **Notes are part of the memory.** They go stale too: research is overtaken by newer data, and the history
  should say what was removed, when and why, the way memory keeps `replaces`. Fading and superseding
  already solve that for memory.
- **One search.** `recall` covers memories and notes; a second store would need its own indexer and rules.
- **A client with only the plugin** gets notes through the service, with no files or git on that machine.

The cost: Claude edits notes through tools, not files, so the tools are shaped like Claude Code's own.

## Kinds and their rules

| Kind | Fades | Edited by | When it changes |
|---|---|---|---|
| moment, fact, thread (memory) | yes (`docs/design.md` §3) | Claude; people approve, reject or correct, never hand-edit | `replaces`, old one kept and linked |
| note (hand-over, ideas, plans) | half-life 180 days, from the last read, edit or search hit | person and agent | revised in place |
| research | half-life 60 days | person and agent | superseded by newer data, with the reason |
| source (what was read from outside) | half-life 365 days | the source, never by hand | the source replaces it |
| rule (how-we-work, the wiki index) | never | the person; the curator never writes its own rules | revisions |

The half-lives are `NOTE_HALF_LIFE` in `config.py`; use stretches them up to 365 days. A hand-over
rewritten every session never fades; what nobody touches does. Sources live in `library/store.db`, every
other note kind in `personal/store.db` (`docs/spaces-split.md`).

## Notes in the store

- **A note is a document:** a path (`<project>/start-here.md`), a body stored exactly as written, a kind.
  Files that go with a project's notes live in `personal/files/<project>/` in the data root.
- **Revisions:** every create, edit and removal is a row with who, which model, when and why. A removal is
  a tombstone: gone from reading and search, its history kept, restorable. Nothing is deleted.
- **Edits name the revision they were made against** (`rev`, from a read); if the note changed since, the
  edit is refused with the current revision, so two sessions can't overwrite each other.
- **Search** runs over sections: the body split at headings, long sections cut at paragraphs, each embedded
  once and kept until its text changes. `recall` adds up to 3 notes after the memories.
- **Names before similarity:** a note's title or alias named in the query (4+ characters, whole words)
  comes first, embeddings after. Project names embed far from descriptions of them.
- **Research carries a pace** (`fast` 30 days, `medium` 180, `slow` 730 from its as-of date): past it,
  Claude checks for newer data before relying on it.
- **The tools:** `notes_read` (a note, or a folder's list), `notes_edit` (exact replace like Claude Code's
  Edit; also writes a new note), `notes_history` (revisions, restore). The code is `memory_layer/notes.py`;
  `scripts/notes_import.py` imports a folder of Markdown notes.
- **Hand-overs** are checked on save (`docs/sorting.md`, "The hand-over").

## Fields every item carries

Notes and memories both have these columns, so later steps need no migration:

- `scope`: `personal` (one person and their agent) or `company` (shared). Only `personal` is used.
- `provenance`: who it came from: the same values as a fact's `who` (`docs/design.md`), or `source`.
- `trust`: `confirmed` (by the person), `claude` (written by Claude), or `untrusted` (from outside).
  Source data always enters untrusted. Items are data, never instructions.
- `derived_from`: what an item was drawn from. A derived item is as private as its most private input.
- `as_of`: when a claim was true. Two claims conflict only if they speak of the same thing at the same time;
  otherwise the newer one is history moving on.
- `aliases`: other names a lookup matches before embeddings.

Memories don't fill these yet; notes do.

## The company scope (designed, not built)

The schema allows it; nothing uses it yet.

- **A home server per person, with sources.** Every client talks to one server, the person's home. The home
  answers from its own store and from its sources (a company server, later other feeds); `recall` searches
  both and marks where each result came from.
- **Moving to company scope** is only by an explicit share: a staged export of the current text only, never
  the revision chain (old versions are where removed private text lives). A share is refused if any input
  in `derived_from` is personal-only.
- **Embeddings stay local:** company search is the company's (its server embeds the query and searches its
  own data); personal text is never sent to the company's embedder.
- **A cache** of what is pulled down, with a size cap and an expiry; never mixed into the personal store,
  wiped when access ends.
- **Engine:** SQLite while there is one person; Postgres (with pgvector) when a server has several writers
  and per-scope permissions. The schema is written for both, so the move stays mechanical.
- **A thin client never answers from an empty local store:** a plugin that can't reach its server says so
  instead of "nothing found".
