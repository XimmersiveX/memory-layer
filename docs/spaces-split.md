# The spaces: how the data root is laid out

The data root holds three spaces, each its own SQLite store, searched together: `memory/` (memories),
`personal/` (notes) and `library/` (outside sources). Paths come only from `memory_layer/data_root.py`;
no path is written out anywhere else.

## The layout

```
<data root>/
  settings.toml
  spaces.toml             each space's `store` and `searched_by_default`
  memory/store.db         memories, links, uses, review, changes, threads, sessions, wake_claims, ingest_failures
  memory/transcripts/     one converted copy per session (docs/service.md); a fixed path, not read from spaces.toml
  personal/store.db       notes (kind note / research / rule), note_revisions, note_chunks, note_uses,
                          note_exports, store_settings, projects
  personal/files/         each project's files folder (memory_layer/note_files.py)
  library/store.db        the four note tables, holding kind = source
  system/                 logs, the service token, hook notes, locks, the night's record
  lab/                    experiments and evidence, never read by the memory itself
```

Without a `spaces.toml` entry a space uses the default store path (`data_root.STORES`). Recall searches
`memory` and `personal` by default and `library` only when asked or when nothing else is found
(`docs/search-and-push.md`). Transcripts sit at a fixed path so the archive hook, which runs after every
turn, doesn't parse `spaces.toml`.

## Rules the code depends on

- **A note's space follows its kind:** `source` in library, everything else in personal. The space isn't
  stored; it's where the row is. Paths (`wiki/sources/...`) are unique across both stores, checked on
  create, so `notes_read` needs no space argument. A note can't change space: turning a removed source
  into a note (or the reverse) is refused, and a row never moves between stores.
- **One connection, the other stores attached.** `memory.connect()` opens `memory/store.db` and
  `ATTACH`es `personal` and `library`. `notes`, `note_revisions`, `note_chunks` and `note_uses` are temp
  views over both note stores (`SELECT 'personal' AS space, * ... UNION ALL ... library`), so readers see
  both spaces as one table and each row says its `space`. The views name their columns from personal's
  table, and a column one store lacks reads as NULL, so a migration that reaches one store first can't
  break every connection. Writes in `notes.py` name the store from the `space` column; a write to a view
  fails.
- **The library holds only the four note tables.** `note_exports`, `store_settings` and `projects` are in
  personal only (`PERSONAL_SCHEMA`); an unqualified name resolves to the one store that has it.
- **One store per transaction.** In WAL mode SQLite commits each attached file on its own, so a transaction
  spanning two stores could half-commit after a crash. No operation writes two stores at once; a test
  enforces this for `notes.py`.
- **Links are bare ids** (uuid hex, unique everywhere); a lookup checks each space. No link crosses
  spaces. Space-qualified links would only be needed once a space can be remote.
- **The push hook stays fast:** `connect_read_only()` opens the memory store alone and attaches nothing.
  `connect(path)` also opens one memory store on its own (scripts, copies).
- **Never an empty live memory.** A live root missing any store refuses to start; only an explicit
  `MEMORY_LAYER_DATA` (a test, a scratch run) gets the missing stores made empty.

## Backups

`scripts/snapshot_stores.py <data root> <dest>` copies every store listed in `spaces.toml`, so a store
added later can't be left out. Each goes through `data_root.backup()`: SQLite's backup API (safe while the
service writes), `integrity_check`, written as `.part` then renamed. The stores are copied one after
another, seconds apart, not at one instant; that's fine while nothing links across spaces. A file-level
copy of the rest of the root must leave out the raw `store.db`, `-wal` and `-shm` files.
