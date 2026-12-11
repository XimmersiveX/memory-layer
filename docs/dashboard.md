# The dashboard

A look into the memory, served by the memory service at `/ui`: what Claude's tools show, for a person in a
browser, without SQLite by hand. It only reads, except for deciding a proposal or undoing a change.

## Open it

```
~/.local/share/memory-layer/venv/bin/python -m memory_layer.dashboard_http
```

prints a sign-in link, `http://127.0.0.1:8730/ui/login#<token>`: open it once per browser. The token rides in
the URL fragment, which a browser never sends anywhere; the page posts it to `/ui/login` and gets a cookie
(30 days). Without the link, `/ui/login` takes the token pasted (it is in `system/service.token`). After a
code change: `systemctl --user restart memory-service`.

## What it shows

Overview (counts, the night's line, strength spread, activity over 45 days, what is about to go cold, most used,
recent, which model wrote what), memories (facts and moments: filters, search, a page per memory with its
strength curve, use log, links, replaced-by chain, source moment, writer model), threads, what memory changed on its own
(each undoable) and any proposal left open from before, and notes (by project, rendered, with revision history).
It is the page to look at when the question is "what does memory know, how strong is it, what changed, what
needs a yes or no". The page's files are in `memory_layer/dashboard_ui/`.

## Rules it keeps

- **Reading is not use.** `dashboard.py` opens the stores `mode=ro` and never calls `memory.use`, `search`
  or `notes.get` with a use, so looking at a memory doesn't make it stronger and doesn't fade it. A test
  checks that no strength, `last_used`, half-life or use row moves (`scripts/dashboard_test.py`).
- **Reading never writes; two routes do.** Every GET only reads. The writes are `POST /ui/api/decide` (approve or
  reject one open proposal) and `POST /ui/api/undo` (take back one change or a setting), both in
  `dashboard_write.py`, which calls `memory.decide_review` and `memory.undo_change`: the same code, checks and
  messages as the `review` tool, so a decision from the page is the same as one by asking Claude. `dashboard.py`
  itself never writes. Each write needs the sign-in cookie (or token), the CSRF value from `GET /ui/api/session` in
  an `X-CSRF` header, a JSON body and no foreign `Origin` (a page on another origin can't read the value). Memory
  refusing (already decided, no longer applies, already undone) is a 409 with the reason; Ollama down is a 503.
  The page asks twice: the choice, then what will happen written out and a confirm. **A decision made on the page
  can't be undone from it** (`decide_review` logs no change); only changes applied at once, sorts and settings have an Undo.
  The other POSTs are `/ui/login` and `/ui/logout`, which write a cookie.
- **Never read:** embeddings, transcripts, the token. Transcripts are cold storage (`AGENTS.md`).
- **Nothing inline, nothing from outside.** A strict Content-Security-Policy (scripts and styles only from
  `/ui/static/`), no CDN, no build step; the page builds its DOM from text, never from HTML strings (a test
  greps the page's files for `innerHTML` and the like). Memories and notes hold whatever was said or pasted.
- **Its own door.** A browser can't send the bearer token, so `/ui` accepts a cookie holding a keyed hash of
  the token (HttpOnly, SameSite=Strict, `/ui` only); the cookie opens `/ui` and nothing else (the MCP tools and
  hooks still need the bearer token). A foreign `Host` header gets 421 (DNS rebinding), a foreign `Origin` can't
  sign in, and five bad tries a minute make the door wait (for everyone: a local process could hold it shut).
  Signing out only drops the browser's cookie; the cookie is a fixed hash of the token, so rotating
  `system/service.token` is what revokes one.

## The API

`GET /ui/api/<view>`, JSON, `Cache-Control: no-store`; `dashboard.py` documents each shape. The two writes are POSTs of JSON: `decide` `{id, approve, note}`, `undo` `{id, note}`; both answer `{ok, message}`.

| View | Parameters | Answers |
|---|---|---|
| `overview` | | counts, strength bins, mixes by status/model/who, going cold, most used, recent, last night |
| `activity` | `days` | per day: moments and facts made, recalls, pushes used, prompts, pushes |
| `nights` | | the night run's record, newest first |
| `facets` | | the values the filters offer (projects as `{slug, name, hint, scratch, date}`) |
| `memories` | `kind status who model project state q sort min_strength max_strength limit offset` | a page of memories (`who`: `user`, `claude` or `both`); `state` live (default), cold, superseded, all; strength bounds 0 to 1 (a top bound of 1 includes 1) |
| `memory` | `id` (a prefix of 4+ characters) | one memory in full: curve, uses, links, chain (the replaced and replacing text whole), source |
| `graph` | `id`, `depth` (1 or 2) | the memories linked to one, out to `depth` steps, at most 60: nodes with their distance, links and replacements between them |
| `replaced` | `limit` `offset` | memories that gave way to a newer one, newest first: old and new text whole, the link, why |
| `changes` | `action limit offset` | the change log a page at a time, with every kind of change |
| `threads` | `status` open, done, dropped, all | threads with due dates |
| `review` | | open proposals and the last decided |
| `notes` | `project kind q` | note list without bodies |
| `note` | `path`, `rev` | one note with its revisions |

Every memory carries `project` (the slug a filter sends) and `project_info` (the clean name for people). Errors are `{"error": ...}` with 400 (bad parameter), 404 (no such thing), 401 (not signed in). A page of
memories is computed in Python over the whole table (about 1,400 rows, 40 ms); past tens of thousands of
rows it would need SQL-side paging.

## Not in it

Editing notes, a graph of the whole store (the memory page draws the links two steps out from one), a live
feed, embedded fonts. Ideas taken from other memory dashboards: URL as state, a one-line freshness sentence
per item, an attention dot instead of banners, "was X, now Y" history.
