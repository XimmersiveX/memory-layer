# Settings

memory-layer was tuned on one person's logs. Settings are where someone else's choices go: one file, checked
values, defaults that suit someone new, and a tool to change them that is logged and undoable.

## 1. Three kinds of setting

**Chosen by the user, in `settings.toml` in the data root** (26 keys in 9 sections). It travels and is
backed up with the memory, next to `spaces.toml`.
- `user`: the user's name, as the prompts use it (`user.name`, through `config.for_user`).
- `thinker`: who thinks, which is also what it costs: `claude` or `local`; the summary model; the night's
  model for still-true (`judge_model`, named for an older night judge); the summary style.
- `embeddings`: the Ollama address and model, how long it stays loaded.
- `push`: on, shadow or off; how many per message; the cut-offs for facts and moments.
- `feedback`: feedback mode (section 4).
- `capture`: the stretch gap (`docs/stretches.md`).
- `wake`: the home project and the rules note.
- `service`: host and port.
- `fading`: the half-lives and the cold line (`docs/design.md` §3).

**Tuned on real logs, overridable.** The push cut-offs (`push.min_score` 0.65 facts, `push.min_score_moment`
0.71 moments) and the stretch gap (30) are settings with the measured numbers as defaults. Another embedder
or a weaker model may need the cut-offs higher; retuning them needs labels (feedback mode). The similarity
thresholds (duplicates, near facts, repeats) belong to the embedding model and stay in code.

**Internal, staying in code** (`config.py`): byte limits, lock timeouts, chunk sizes, retry waits, log
tails. No one should need to know these exist.

## 2. The file and the loader (step 1)

`memory_layer/settings.py` reads `<data root>/settings.toml` once per process. Each key's type, default,
allowed values, range and environment variable are in one place, `SCHEMA`; `config.py` passes only the
name.

- **Precedence:** an environment variable (tests and one-off runs rely on these) > `settings.toml` > the
  code's default. Both are checked the same way.
- **It never raises:** an unreadable file, an unknown key or a bad value is a line in
  `settings.problems()`, shown at the top of every wake note, and the default is used.
- **The template** is `templates/settings.toml`, every key commented out with its default; a test checks it
  against `SCHEMA`.
- **Prompts that name the user** (summaries, keep pass, repeats, still-true, the push header, `remember`'s
  description) use `config.for_user`'s `{user}` / `{user's}`; with no name they say "the user". A repeat's
  fix thread goes under `wake.home_project`.
- Hooks and the worker read the file afresh (each is a new process); the service needs
  `systemctl --user restart memory-service`.

## 3. The `settings` tool and the night's cost ("Step 3")

**The `settings` MCP tool:**
- no arguments: every setting with its value and where it comes from (environment, the file, default);
- `key` and `value`: checked by the loader's own `_check`, then written into `settings.toml` in place,
  comments kept (it replaces the key's line, or uncomments its template line, or adds it under its
  section). Logged in the `changes` table (`docs/changes.md`) with an undo step, so `review`
  lists it and `review(undo=[id])` takes it back. The tool says when the service needs a restart.

**Keys the tool won't change** carry a `fixed` reason in `SCHEMA`: `embeddings.model` (changing it means
re-embedding every memory); `embeddings.ollama_url` and `thinker.claude_exe` (a session talked into it could
send every message elsewhere or run another program); `service.host` / `port`. Those are set in the file
by hand.

**How it is built.** `settings.write(name, value)` puts a value in the file as is (read back with
`tomllib` before the file is replaced); `in_file`, `source`, `describe` (the template's comment lines above
each key) and `listing` serve the tool. `memory.change_setting` checks the value as the loader does, then
logs the row and writes the file in one transaction (`changes.action = 'setting'`, no review id; undo step
`{"setting", "was", "now"}`); `undo_change` puts back what the file had and refuses one changed again since.

**The cost, in the night line.** The token log (`system/thinker_calls.jsonl`) has every Claude call.
`thinker.usage(since, until)` sums what was used since the night before, the day worker included; the night
run keeps it as `claude` in `night.json`, and `night_line` adds it only when there were calls (a local-model
user sees nothing): "Claude: 14 calls, 210k tokens read, 18k written". Tokens, not dollars: on a
subscription they are quota, and a price table would go out of date. A busy night is about 40 calls, 600k
read, 60k written; a quiet one 3 calls, 40k read.

Tests: `scripts/settings_test.py` (the writer, refusals, change and undo, the tool, usage, the line).

**Nothing is retuned by the night.** Learning the stretch gap from the user's own gaps (the p98 of typed
gaps over 30 days) was replayed nightly over a month:
- with no guard it moved 7 times in a month (30 → 60 → 55 → 45 → 50 → 45 → 35 → 30): the first week's p98
  is 44–60, and a 14-day window swings 25–35 even later;
- with 14 days of history, 300 gaps and a 5-minute hold it never moved;
- and the number hardly matters: 30, 45 and 60 minutes give 398, 374 and 354 stretches in the month; from
  20 up no cut lands in Claude's own work.

So the stretch gap is a plain setting, and nothing else qualified either: the push cut-offs need labels,
the similarity thresholds belong to the embedding model. A change is made on the user's yes, through the
tool.

## 4. Feedback mode

Labelling each push and being told about each push are how memory-layer was tuned. For most users they are
noise, so they are **feedback mode** (`feedback.mode`), off by default. On, the push header asks Claude to
mention each push it uses and wrap-up asks for labels (`push_hook.PUSH_FEEDBACK_ASK`). Known cost of off: a
label is also how a used push counts as a use (`push_used`), so pushed memories stay warm only through
recall and ordinary use.
