# Settings

What a user chooses lives in one file, `settings.toml` in the data root:

- checked values;
- defaults that suit someone new;
- a tool to change them that is logged and undoable.

The defaults were tuned on one person's sessions. This file is where someone else's choices go.

## 1. Three kinds of setting

### Chosen by the user, in `settings.toml`

30 keys in 11 sections. The file travels and is backed up with the memory, next to `spaces.toml`.

| Key | Default | What it does |
|---|---|---|
| `user.name` | none | How the prompts name the user. Without one they say "the user". |
| `thinker.backend` | `"claude"` | Who answers the model calls: `claude` (`claude -p`) or `local` (`local_model` through Ollama). |
| `thinker.claude_model` | `"sonnet"` | The model for calls that aren't a session's own summary (repeats, ingest's check), and for a summary when the transcript names no model. |
| `thinker.still_true_model` | `"opus"` | The model for the night's still-true pass. |
| `thinker.local_model` | `"memory-qwen3-4b"` | The Ollama model for the `local` backend (`ollama/memory-qwen3-4b.Modelfile`). |
| `thinker.summary_style` | `"conversation"` | `conversation` (first person, both sides) or `standard` (third person). |
| `thinker.claude_exe` | none | The `claude` program, if it isn't on the PATH. |
| `still_true.tool_facts` | `10` | Facts the still-true pass reads again with read-only tools each night (0 to 30, 0: off; [sorting.md](sorting.md)). |
| `still_true.tool_dirs` | none | Folders that look may read, separated like PATH (`:`, on Windows `;`). None: memory-layer's own code. |
| `still_true.tool_commands` | none | More read-only commands it may run, `,`-separated permission patterns (`"pacman -Q *"`). |
| `embeddings.ollama_url` | `"http://127.0.0.1:11434"` | Where Ollama is. `127.0.0.1`, not `localhost`, which can try IPv6 first and wait. |
| `embeddings.model` | `"qwen3-embedding:0.6b"` | The embedding model. Changing it means re-embedding every memory. |
| `embeddings.keep_alive` | `"24h"` | How long Ollama keeps the embedder loaded after a call. |
| `recall.transcript_passages` | `2` | Passages of past sessions' own words that recall adds after its hits (0 to 8; [service.md](service.md), "The index"). |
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

### Tuned on real sessions, overridable

The push cut-offs and the stretch gap are settings with the measured numbers as defaults.

- Another embedding model, or a model that takes weak pushes as relevant, may need the cut-offs higher.
- Retuning the cut-offs needs labels (feedback mode).
- The stretch gap has a floor of 20 minutes. Under it, cuts land inside the assistant's own long tool
  runs.

### Internal, staying in code

These stay in `config.py`:

- the similarity thresholds (duplicates, near facts, repeated lessons), which belong to the embedding
  model;
- byte limits, lock timeouts, chunk sizes, retry waits, log tails.

No one should need to know these exist.

## 2. The file and the loader

- `settings.py` reads `<data root>/settings.toml` once per process.
- Each key's type, default, allowed values, range and environment variable are in one place, `SCHEMA`.
- `config.py` passes only the name: `settings.get("push.max")`.

### Precedence

1. An environment variable.
2. `settings.toml`.
3. The code's default.

A value from either place is checked the same way. An empty variable counts as unset.

Tests and one-off runs rely on the variables:

- `MEMORY_LAYER_THINKER`
- `MEMORY_LAYER_CLAUDE_MODEL`
- `MEMORY_LAYER_STILL_TRUE_MODEL`
- `MEMORY_LAYER_SUMMARY_STYLE`
- `CLAUDE_EXE`
- `OLLAMA_HOST_URL`
- `MEMORY_LAYER_PUSH`
- `MEMORY_LAYER_HOST`
- `MEMORY_LAYER_PORT`

### It never raises

The hooks import it on every message, and a broken hook would break every session.

- An unreadable file, an unknown key or a bad value becomes a line in `settings.problems()`.
- That line is shown at the top of every wake note until it is fixed.
- The default is used.

### Standard library only

`tomllib` is imported only when there is a file.

### The template

- The template is `templates/settings.toml`: every key commented out with its default.
- A test checks it against `SCHEMA`.
- The `settings` tool's description of each key is read from the template's comment lines
  (`settings.describe`).

### Prompts that name the user

These prompts name the user: summaries, the stretch's facts, repeats, still-true, the push header and
`remember`'s description.

- `config.for_user` fills them in: `{user}` and `{user's}` become `user.name`, or "the user".
- A fact's `who` given as the user's own name is read as `user` (`config.as_user`).

### When a change takes effect

- Hooks, the worker and the night run read the file afresh, since each is a new process.
- The service reads it at start:

  ```bash
  systemctl --user restart memory-service
  ```

## 3. The `settings` tool and the cost line

### The `settings` MCP tool

**With no arguments** it lists every setting with:

- its value;
- where it comes from (environment, `settings.toml` or default);
- what it does.

Any problems follow the list.

**With `key` and `value`** it changes one setting:

- The value is checked as the loader checks it.
- It is then written into `settings.toml` in place, comments kept.
- `unset=true` takes the key out, so its default applies.
- `note` says why.
- The reply says the service needs a restart, and says so when an environment variable still wins.

### Every change is logged and undoable

- `memory.change_setting` logs a row in the `changes` table: `action = 'setting'`, no review id, an undo
  step `{"setting", "was", "now"}`.
- It writes the file in the same transaction, so there is never a change in the file without its undo.
- `review` lists the change.
- `review(undo=[id])` puts back what the file had. It refuses if the key was changed again since.

More: [changes.md](changes.md).

### Keys the tool won't change

These carry a `fixed` reason in `SCHEMA` and are set in the file by hand:

| Key | Why |
|---|---|
| `embeddings.model` | Changing it means re-embedding every memory. |
| `embeddings.ollama_url` | Every message's text goes there. |
| `thinker.claude_exe` | It is the program the worker and the night run. |
| `still_true.tool_dirs`, `still_true.tool_commands` | They widen what the night may read or run. |
| `service.host`, `service.port` | The service's and every client's address change together. |

A session talked into changing `ollama_url`, `claude_exe` or the `still_true` tool keys could send every
message elsewhere, run another program, or let the night read more.

### How the writer works

`settings.write(name, value)` puts the value in one of three places:

- it replaces the key's line;
- or it puts the value under its commented template line;
- or it adds it to its section.

A missing file starts from the template.

- The result is read back with `tomllib` before the file is replaced (written aside, then swapped in).
- A write that wouldn't read back as given leaves the file unchanged.
- `in_file`, `source`, `describe` and `listing` serve the tool.

### The cost, in the night line

- Every model call is a line in `system/thinker_calls.jsonl`.
- `thinker.usage(since, until)` sums the `claude` backend's calls since the night before, the worker's
  included.
- The night run keeps the sum as `claude` in `night.json`.
- `memory.night_line` adds it only when there were calls: "Claude since the night before: 14 calls, 210k
  tokens read, 18k written".
- It counts tokens, not money: on a subscription they are quota, and a price table would go out of date.
- The local backend is logged but not counted.

### Nothing retunes itself

No setting is changed by the worker or the night.

- **The stretch gap** isn't learned from the user's own gaps. Above the 20-minute floor the number hardly
  changes what is captured, and learning it needed guards to keep it from swinging.
- **The push cut-offs** need labels.
- **The similarity thresholds** belong to the embedding model.

A setting changes when the user says so, through the tool or by hand.

## 4. Feedback mode

Feedback mode is off by default.

When it is on:

- The push header asks the assistant to say in one line which memory each push brought and whether it
  fits.
- It also asks the assistant to label every push at wrap-up.
- The labels go to `system/push_labels.jsonl`.

It is how the push cut-offs are tuned. For most users it is noise.

**The cost of leaving it off:** a label is also how a used push counts as a use (`push_used`). With it
off, pushed memories stay warm only through `recall` and ordinary use.

Setting: `feedback.mode`. More: [search-and-push.md](search-and-push.md). Code:
`push_hook.PUSH_FEEDBACK_ASK`, `wrap_up`'s `push_labels`.

## Where to look

| Part | Where |
|---|---|
| `SCHEMA`, the loader (`get`, `problems`, `source`), the writer (`write`), `describe` and `listing` | `memory_layer/settings.py` |
| Reads each setting once per process; holds the constants that aren't settings | `memory_layer/config.py` |
| The commented file | `templates/settings.toml` |
| The `settings` tool | `memory_layer/server.py` |
| `change_setting`, `undo_change`, `night_line` | `memory_layer/memory.py` |
| `usage` | `memory_layer/thinker.py` |
| Tests | `scripts/settings_test.py` |
