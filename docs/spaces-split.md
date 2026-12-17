# The spaces: how the data root is laid out

The data root holds three spaces. Each is its own SQLite store, and they are searched together:

| Space | Holds |
|---|---|
| `memory/` | moments, facts, threads |
| `personal/` | notes |
| `library/` | outside sources |

They are split by owner and trust, so restoring one never rolls back another.

Paths come only from `memory_layer/data_root.py`. No path is written out anywhere else.

## The layout

The data root is `~/.local/share/memory-layer/data` unless `MEMORY_LAYER_DATA` names another.

```
<data root>/
  settings.toml           the user's settings (settings.md)
  spaces.toml             each space's `store` and `searched_by_default`
  memory/store.db         memories, links, uses, review, changes, threads, sessions, wake_claims,
                          ingest_failures
  memory/transcripts/     one converted copy per session (service.md); a fixed path, not in spaces.toml
  personal/store.db       notes (kind note / research / rule), note_revisions, note_chunks, note_uses,
                          note_exports, store_settings, projects
  personal/files/         each project's files folder (memory_layer/note_files.py)
  library/store.db        the four note tables, holding kind = source
  system/                 logs (*.jsonl), service.token, handoff/ (hook notes), locks, night.json,
                          rules.md, wake.md, thinker/ (the model calls' empty working folder)
  lab/                    experiments and evidence, never read by the memory itself
```

- Without a `spaces.toml` entry, a space uses its default store path.
- `recall` searches `memory` and `personal` by default. It searches `library` only when asked, or when
  nothing else is found.
- Transcripts sit at a fixed path, so the transcript hook, which runs after every reply, never parses
  `spaces.toml`.

More: [search-and-push.md](search-and-push.md). Code: `data_root.STORES`, `data_root.searched_by_default`.

## Rules the code depends on

### Never an empty live memory

- Nothing creates the live root or a missing store on its own. A wrong path would start a second, empty
  memory unnoticed.
- With no root, a hook only talks to the service.
- `memory.connect()` refuses when any space's store is missing.
- Only an explicit `MEMORY_LAYER_DATA` (a test, a scratch run) gets missing stores made empty.

### Functions, not constants

- `data_root.root()` reads the environment on each call. So a script can point `MEMORY_LAYER_DATA` at a
  copy before importing the rest.
- `data_root.py` is standard library only, so every hook can import it.

### One connection, the other stores attached

- `memory.connect()` opens `memory/store.db` in WAL mode and `ATTACH`es `personal` and `library`.
- `notes`, `note_revisions`, `note_chunks` and `note_uses` are temp views over both note stores
  (`SELECT 'personal' AS space, * ... UNION ALL ... library`).
- So readers see both spaces as one table, and each row says its `space`.

### Writes name their store

- `notes.py` writes `{space}.notes`. The space is taken from the row or, for a new note, from its kind.
- A write to a view fails loudly.

### A note's space follows its kind

- `source` goes in library, everything else in personal.
- The space isn't stored; it is where the row is.
- A path is unique across both stores, so `notes_read` needs no space argument.
- A row never moves between stores.

Code: `notes.space_for`.

### A column one store lacks reads as NULL

- The views name their columns from personal's table. So a migration that reaches one store first can't
  break every connection.
- `connect()` adds columns a store was made without.

Code: `_add_columns`.

### The library holds only the four note tables

- `note_exports`, `store_settings` and `projects` are in personal only.
- An unqualified table name resolves to the first attached store that has it, in the order of
  `data_root.STORES`.

Code: `PERSONAL_SCHEMA`.

### One store per transaction

- In WAL mode SQLite commits each attached file on its own. A transaction spanning two stores could
  half-commit after a crash.
- No operation writes two stores at once.

### No link crosses spaces

- Ids are uuid hex.
- The `links` table is in the memory store and links memories.
- Notes cite each other by name in their front matter.

### The push stays fast

| Call | What it opens |
|---|---|
| `connect_read_only()` | The memory store alone. It attaches nothing, runs no schema script and waits at most a second for a lock. |
| `connect_read_only(notes=True)` | The same, with the note stores attached read-only and the same note views as `connect()`. The wake and the start-here note use it when the store is locked. |
| `connect(path)` | One memory store file on its own (scripts, copies). |
| `dashboard.view` | All three, read-only, for the dashboard. |

## Backups

Backups live outside the data root.

```bash
scripts/snapshot_stores.py <data root> <dest>
```

This copies every space's store, at the path `spaces.toml` gives it, to the same relative path under
`<dest>`. So a store added later can't be left out.

- Each store goes through `data_root.backup()`:
  - SQLite's backup API, safe while the service writes;
  - `integrity_check`;
  - written as `.part` and renamed only when sound.
- The stores are copied one after another, seconds apart, not at one instant. That is fine while nothing
  links across spaces.
- A file-level copy of the rest of the root must leave out the raw `store.db`, `-wal` and `-shm` files.
- A restore replaces a store; it never merges two.

## Where to look

| File | What is there |
|---|---|
| `memory_layer/data_root.py` | `root`, `store`, `system`, `transcripts`, `files`, `searched_by_default`, `missing`, `backup` |
| `memory_layer/memory.py` | `connect`, `connect_read_only`, `SCHEMA`, `NOTES_SCHEMA`, `PERSONAL_SCHEMA` |
| `memory_layer/notes.py` | `space_for`, and every write |
| `scripts/snapshot_stores.py` | The backup script |
| `scripts/notes_test.py` | Tests (the spaces section) |
