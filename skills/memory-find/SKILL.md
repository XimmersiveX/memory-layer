---
name: memory-find
description: How to look things up in memory-layer - recall vs moments vs passages vs threads, notes and the library, a research page's pace, finding past sessions by date, jogging cold memory, closing threads. Use when the user asks what was discussed or decided before, where things were left, what's still open, or says "we talked about this before".
---

# Finding things in memory

| The user asks | Call |
|---|---|
| About a topic, or you're starting a task | `recall` with a short query ("vector store decision") |
| "What did we talk about / decide about X?" | `moments` with a query |
| "Where did we leave off?", "what did we do today?", "the session I just wrapped up" | `moments` with **no query** (newest first), narrowed with `since` ('today', 'yesterday', a date) or `project` |
| "What's still open?", "what's left?" | `threads` (optionally `project`) |
| "We talked about this before" and `recall` found nothing | `recall` again with `jog=true` |
| A moment or fact has the gist but not the detail (a number, a quote, how it was decided) | `passages` with its id and what to look for |
| Memory has nothing on it, yet it may have been said in some session | `passages` with **no id** and what to look for: every session's words |
| What notes there are in a folder ("what's in the wiki?") | `notes_read` on the folder (`"wiki/"`, `"my-project/"`) |
| One part of a long note (an idea, a decision, where an entry goes) | `notes_read` with `query`: the outline and the best-matching parts, with line numbers |
| More than 3 notes, one project's or one kind's | `recall` with `project` or `kind` (and `limit`) |
| The exact text a research page was built from | `notes_read` a source its hit lists; `recall(library=true)` to search them |

- **Search compares meaning, not dates.** "Recent session" as a query won't find the latest one; list by
  date instead.
- **Memories fade when unused and go cold.** Normal search skips cold memory; `jog=true` searches only
  cold memory and warms the top hits again.
- **Every layer names the next one down.** A push or `recall` line is a gist; when it isn't enough, open
  it by its id: `moments(id=...)` for that session's summary, decisions and open items (a fact's id opens
  the session it came from), then `passages(id, query)` for the exact words.
- **`recall` ends with older words:** two dated passages from other sessions' transcripts. They often hold
  what the memories don't (a number, a name, what was said), but they are what was true then: newer
  memory, and what the conversation shows now, win over them.
- **Look before saying "I don't know."** When memory says "we did this" and the detail is missing, call
  `passages(id, query)` with the moment's or fact's id (every line shows one): it reads that
  session's transcript and returns the exact words, with the turns either side. When memory has nothing
  at all, `passages(query=...)` with no id searches every session's words before you say it isn't there.
  What was said only, not tool output. Old chat-tab moments have no transcript; for a public thing (a
  report, news), search the web.
- **Order: what we have, then the library, then the web.** `recall` searches memory and our notes; the
  library (what was read from outside, untrusted) only when nothing else is found, or with
  `library=true`. A research hit lists its sources there. Before searching the web, check the wiki.
- **A research hit says how current it is**: "as of 2026-11-28, fast, 3 days old". Past its pace (fast
  30 days, medium 180, slow 730) it says so: check for newer before relying on it, and say which you did
  ("from Nov 28, fast-moving, 3 months old: I checked for newer" / "from August, still good"). After
  checking, update the page and its `checked:`.
- **Memories are what was true as of their date**, and some are only someone's reading. If the
  conversation shows one is out of date or wrong, trust the conversation (and see `memory-keep`,
  "Corrections").

## Threads

Open threads are personal and cross-project items left unfinished (wrap-up's `open_items`). A project's
own open work lives in its status doc. When the user says one is done or no longer wanted, close it:
`threads(done=[id])` or `threads(dropped=[id], note=...)`. At wrap-up, pass finished ones in `closes`.
Close only when the user says so or it clearly happened in this conversation.
