# The dashboard

A look into the memory for a person in a browser, served by the memory service at `/ui`. It shows what the
assistant's tools show, without SQLite by hand.

It only reads, except for two writes: undoing a change and deciding an open proposal.

## Open it

```bash
~/.local/share/memory-layer/venv/bin/python -m memory_layer.dashboard_http
```

This prints a sign-in link, `http://127.0.0.1:8730/ui/login#<token>`. Open it once per browser.

- The token rides in the URL fragment, which a browser never sends anywhere.
- The page posts it to `/ui/login` and gets a cookie good for 30 days.
- Without the link, `/ui/login` takes the token pasted. It is in `system/service.token`.

After a code change:

```bash
systemctl --user restart memory-service
```

## What it shows

| Page | What is on it |
|---|---|
| Overview | Counts, last night's line, the spread of strengths, activity per day (45 days by default), what is about to go cold, the most used, the newest, which model wrote what. |
| Memories | Facts and moments, with filters and a text search. A page per memory. |
| Threads | Open, done and dropped, with due dates. |
| Changes | What memory changed on its own, each with an Undo ([changes.md](changes.md)). |
| Review | Any open proposal, to approve or reject. |
| Notes | By project, rendered, with their revisions. |

A memory's page shows:

- its strength curve;
- its use log;
- its links;
- the chain of what it replaced and what replaced it;
- its source moment;
- its writer.

The page's files are in `memory_layer/dashboard_ui/`: plain JavaScript and CSS, no build step.

## Rules it keeps

### Reading is not use

- `dashboard.py` opens all three stores read-only (`mode=ro`, `query_only`).
- It never calls `memory.use`, a search that counts uses, or a note read that does.
- Looking at a memory doesn't make it stronger. Strength is computed for display with `memory.strength`.
- A test checks that no strength, `last_used`, half-life or use row moves.

### Every GET only reads; two POSTs change memory

Both writes are in `dashboard_write.py`:

| Route | What it does | Function |
|---|---|---|
| `POST /ui/api/undo` | Takes back one change. | `memory.undo_change` |
| `POST /ui/api/decide` | Approves or rejects one open proposal. | `memory.decide_review` |

- They are the functions the `review` tool calls, with the same checks and messages.
- They rewrite the wake file as the tool does.

### What a write needs

- the sign-in cookie or the token;
- the CSRF value from `GET /ui/api/session`, in an `X-CSRF` header;
- a JSON body;
- no foreign `Origin`.

Refusals:

- Memory refusing (already undone, already decided, no longer applies) is a 409 with the reason.
- Ollama down is a 503.

### The page asks twice

- First the choice, then what will happen written out, and a confirm.
- Nothing is sent before the confirm.

### A decision on an open proposal can't be undone from the page

- `decide_review` logs no change.
- Changes applied at once, sorts, replacements and settings have an Undo.

### Never read

Embeddings, transcripts, the token.

### Nothing inline, nothing from outside

- A strict Content-Security-Policy: scripts and styles only from `/ui/static/`. No CDN.
- The page builds its DOM from text, never from HTML strings. A test greps its files for `innerHTML` and
  the like.
- The reason: memories and notes hold whatever was said or pasted.

### Its own door

- A browser can't send the bearer token on a page load. So `/ui` accepts a cookie holding a keyed hash of
  the token (HttpOnly, SameSite=Strict, path `/ui`).
- The cookie opens `/ui` and nothing else. The MCP tools and the hooks' routes still need the bearer token.
- A `Host` header that doesn't name this machine gets 421 (DNS rebinding).
- A foreign `Origin` can't sign in.
- Five bad tries in a minute make the door wait, for everyone.

### Signing out only drops the browser's cookie

The cookie is a fixed hash of the token, so rotating `system/service.token` is what revokes one.

## The API

`GET /ui/api/<view>` answers JSON with `Cache-Control: no-store`. `dashboard.py` documents each shape.

| View | Parameters | Answers |
|---|---|---|
| `overview` | | counts, strength bins, mixes by status, model and who, going cold, most used, recent, last night |
| `activity` | `days` (1 to 366) | per day: moments and facts made, recalls, pushes used, prompts, pushes |
| `nights` | | the last 30 night runs, newest first |
| `facets` | | the values the filters offer (projects as `{slug, name, hint, scratch, date}`) |
| `memories` | `kind status who model project state q sort min_strength max_strength limit offset` | a page of memories (50, at most 200); see the values below |
| `memory` | `id` (whole, or a prefix of 4 or more characters) | one memory in full: curve, uses, links, chain, source |
| `graph` | `id`, `depth` (1 or 2) | the memories linked to one, out to `depth` steps, at most 60: nodes with their distance, the links and replacements between them |
| `replaced` | `limit` (at most 50), `offset` | memories that gave way to a newer one, newest first: old and new text whole, the link, why |
| `changes` | `action limit offset` | the change log a page at a time, and every kind of action in it |
| `threads` | `status`: `open` (default), `done`, `dropped`, `all` | up to 300 threads, with strength and due dates |
| `review` | | open proposals and the last 25 decided rows |
| `notes` | `project kind q` | the note list, without bodies |
| `note` | `path`, `rev` | one note, at that revision if given, with its revisions |
| `session` | | the CSRF value a write sends back |

Values for `memories`:

| Parameter | Values |
|---|---|
| `state` | `live` (default), `cold`, `superseded`, `all` |
| `sort` | `recent` (default), `strength`, `used`, `oldest`, `cold_soon` |
| `min_strength`, `max_strength` | 0 to 1 |

### The two writes

Both are POSTs of JSON, and both answer `{ok, message}`.

| Write | Body |
|---|---|
| `undo` | `{id, note}` |
| `decide` | `{id, approve, note}` |

### Projects

Every memory carries `project` (the slug a filter sends back) and `project_info` (the name for people).

### Errors

Errors are `{"error": ...}`:

| Status | Meaning |
|---|---|
| 400 | bad parameter |
| 401 | not signed in |
| 404 | no such thing |

### Paging

A page of memories is filtered and sorted in Python over the whole table. A very large store would need
paging in SQL.

## Not in it

- Editing notes or memories.
- A graph of the whole store. The memory page draws the links two steps out from one memory.
- A live feed.

## Where to look

| Part | Code |
|---|---|
| The read-only views | `memory_layer/dashboard.py` |
| Routes, the sign-in, the guards | `memory_layer/dashboard_http.py` |
| The two writes | `memory_layer/dashboard_write.py` |
| The page | `memory_layer/dashboard_ui/` |
| `app`, where `/ui` gets its own guard | `memory_layer/service.py` |
| Tests | `scripts/dashboard_test.py` |
