# Settings

What a user chooses lives in one file, `settings.toml` in the data root: checked values, defaults that suit
someone new, and a tool to change them that is logged and undoable. The defaults were tuned on one
person's sessions; this file is where someone else's choices go.

## 1. Three kinds of setting

**Chosen by the user, in `settings.toml`** (26 keys in 9 sections). The file travels and is backed up with
the memory, next to `spaces.toml`.

| Key | Default | What it does |
|---|---|---|
| `user.name` | none | How the prompts name the user. Without one they say "the user". |
| `thinker.backend` | `"claude"` | Who answers the model calls: `claude` (`claude -p`) or `local` (`local_model` through Ollama). |
| `thinker.claude_model` | `"sonnet"` | The model for calls that aren't a session's own summary (repeats, ingest's check), and for a summary when the transcript names no model. |
| `thinker.judge_model` | `"opus"` | The model for the night's still-true pass. The key's name is older than its use. |
| `thinker.local_model` | `"memory-qwen3-4b"` | The Ollama model for the `local` backend (`ollama/memory-qwen3-4b.Modelfile`). |
| `thinker.summary_style` | `"conversation"` | `conversation` (first person, both sides) or `standard` (third person). |
| `thinker.claude_exe` | none | The `claude` program, if it isn't on the PATH. |
| `embeddings.ollama_url` | `"http://127.0.0.1:11434"` | Where Ollama is. `127.0.0.1`, not `localhost`, which can try IPv6 first and wait. |
| `embeddings.model` | `"qwen3-embedding:0.6b"` | The embedding model. Changing it means re-embedding every memory. |
| `embeddings.keep_alive` | `"24h"` | How long Ollama keeps the embedder loaded after a call. |
| `push.mode` | `"on"` | `on`, `shadow` (searched and logged, nothing shown) or `off`. |
| `push.max` | `3` | Memories pushed per message at most (0 to 20). |
| `push.min_score` | `0.65` | How well a fact must match the message to be pushed (0 to 1). |
| `push.min_score_moment` | `0.71` | The same for a moment. |
| `feedback.mode` | `"off"` | Feedback mode (section 4). |
| `capture.stretch_gap` | `30` | Quiet minutes that end a stretch (20 to 120; [stretches.md](stretches.md)). |
| `wake.home_project` | `"memory-layer"` | The project whose sessions also see the night's line in their wake note, and where a repeat's fix thread is filed. |
| `wake.rules_note` | `"how-we-work.md"` | The note every session gets as its rules. |
| `service.host` | `"127.0.0.1"` | Where the service listens. |
| `service.port` | `8730` | Its port. |
| `fading.half_life_detail` | `15.0` | Days for strength to halve, tier detail ([design.md](design.md) §3). |
| `fading.half_life_normal` | `30.0` | The same, tier normal. |
| `fading.half_life_key` | `90.0` | The same, tier key. |
| `fading.half_life_cap` | `90.0` | The most a half-life grows through use (meaningful memories excepted). |
| `fading.meaningful_half_life` | `365.0` | The starting half-life of a meaningful memory. |
| `fading.cold_below` | `0.2` | Below this strength a memory is cold. |

**Tuned on real sessions, overridable.** The push cut-offs and the stretch gap are settings with the
measured numbers as defaults. Another embedding model, or a model that takes weak pushes as relevant, may
need the cut-offs higher; retuning them needs labels (feedback mode). The stretch gap has a floor of 20
minutes: under it, cuts land inside the assistant's own long tool runs.

**Internal, staying in code** (`config.py`): the similarity thresholds (duplicates, near facts, repeated
lessons), which belong to the embedding model; byte limits, lock timeouts, chunk sizes, retry waits, log
tails. No one should need to know these exist.

## 2. The file and the loader

`settings.py` reads `<data root>/settings.toml` once per process. Each key's type, default, allowed
values, range and environment variable are in one place, `SCHEMA`; `config.py` passes only the name
(`settings.get("push.max")`).

- **Precedence:** an environment variable, then `settings.toml`, then the code's default. Tests and
  one-off runs rely on the variables: `MEMORY_LAYER_THINKER`, `MEMORY_LAYER_CLAUDE_MODEL`,
  `MEMORY_LAYER_JUDGE_MODEL`, `MEMORY_LAYER_SUMMARY_STYLE`, `CLAUDE_EXE`, `OLLAMA_HOST_URL`,
  `MEMORY_LAYER_PUSH`, `MEMORY_LAYER_HOST`, `MEMORY_LAYER_PORT`. A value from either place is checked the
  same way; an empty variable counts as unset.
- **It never raises.** The hooks import it on every message, and a broken hook would break every session.
  An unreadable file, an unknown key or a bad value becomes a line in `settings.problems()`, shown at the
  top of every wake note until it is fixed, and the default is used.
- **Standard library only,** and `tomllib` is imported only when there is a file.
- **The template** is `templates/settings.toml`: every key commented out with its default. A test checks
  it against `SCHEMA`. The `settings` tool's description of each key is read from the template's comment
  lines (`settings.describe`).
- **Prompts that name the user** (summaries, the stretch's facts, repeats, still-true, the push header,
  `remember`'s description) are filled in by `config.for_user`: `{user}` and `{user's}` become
  `user.name`, or "the user". A fact's `who` given as the user's own name is read as `user`
  (`config.as_user`).
- **When a change takes effect:** hooks, the worker and the night run read the file afresh, since each is
  a new process. The service reads it at start: `systemctl --user restart memory-service`.

## 3. The `settings` tool and the cost line

**The `settings` MCP tool:**

- no arguments: every setting with its value, where it comes from (environment, `settings.toml` or
  default) and what it does, then any problems;
- `key` and `value`: the value is checked as the loader checks it, then written into `settings.toml` in
  place, comments kept. `unset=true` takes the key out, so its default applies. `note` says why. The
  reply says the service needs a restart, and says so when an environment variable still wins.

**Every change is logged and undoable.** `memory.change_setting` logs a row in the `changes` table
(`action = 'setting'`, no review id, an undo step `{"setting", "was", "now"}`) and writes the file in one
transaction, so there is never a change in the file without its undo ([changes.md](changes.md)). `review`
lists it; `review(undo=[id])` puts back what the file had, and refuses if the key was changed again
since.

**Keys the tool won't change** carry a `fixed` reason in `SCHEMA` and are set in the file by hand:

- `embeddings.model`: changing it means re-embedding every memory;
- `embeddings.ollama_url`: every message's text goes there;
- `thinker.claude_exe`: it is the program the worker and the night run;
- `service.host` and `service.port`: the service's and every client's address change together.

A session talked into changing the middle two could send every message elsewhere or run another program.

**How the writer works.** `settings.write(name, value)` replaces the key's line, or puts the value under
its commented template line, or adds it to its section; a missing file starts from the template. The
result is read back with `tomllib` before the file is replaced (written aside, then swapped in), and a
write that wouldn't read back as given leaves the file unchanged. `in_file`, `source`, `describe` and
`listing` serve the tool.

**The cost, in the night line.** Every model call is a line in `system/thinker_calls.jsonl`.
`thinker.usage(since, until)` sums the `claude` backend's calls since the night before, the worker's
included; the night run keeps the sum as `claude` in `night.json`, and `memory.night_line` adds it only
when there were calls: "Claude since the night before: 14 calls, 210k tokens read, 18k written". Tokens,
not money: on a subscription they are quota, and a price table would go out of date. The local backend
is logged but not counted.

**Nothing retunes itself.** No setting is changed by the worker or the night. The stretch gap isn't
learned from the user's own gaps: above the 20-minute floor the number hardly changes what is captured,
and learning it needed guards to keep it from swinging. The push cut-offs need labels, and the similarity
thresholds belong to the embedding model. A setting changes when the user says so, through the tool or
by hand.

## 4. Feedback mode

`feedback.mode`, off by default. On, the push header asks the assistant to say in one line which memory
each push brought and whether it fits, and to label every push at wrap-up (`push_hook.PUSH_FEEDBACK_ASK`,
`wrap_up`'s `push_labels`); the labels go to `system/push_labels.jsonl`
([search-and-push.md](search-and-push.md)). It is how the push cut-offs are tuned; for most users it is
noise.

The cost of leaving it off: a label is also how a used push counts as a use (`push_used`), so with it off
pushed memories stay warm only through `recall` and ordinary use.

## Where to look

- `memory_layer/settings.py`: `SCHEMA`, the loader (`get`, `problems`, `source`), the writer (`write`),
  `describe` and `listing`.
- `memory_layer/config.py`: reads each setting once per process and holds the constants that aren't
  settings.
- `templates/settings.toml`: the commented file.
- `memory_layer/server.py` (the `settings` tool), `memory.py` (`change_setting`, `undo_change`,
  `night_line`), `thinker.py` (`usage`).
- Tests: `scripts/settings_test.py`.
