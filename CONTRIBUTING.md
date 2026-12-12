# Contributing

memory-layer is a small project with one maintainer. What helps most is hearing where it goes wrong on
setups that aren't mine: other Linux distributions, other Python and Ollama versions, a clone in another
folder, a second machine with only the plugin.

## Report a bug

[Open an issue](https://github.com/XimmersiveX/memory-layer/issues) and include:

- What you did, what you expected, and what happened instead.
- Your distribution, and the output of `bash scripts/install.sh --check` (it changes nothing, and spends
  one small model call). If the install itself failed, its whole output instead.
- Your `python3 --version`, `claude --version` and `ollama --version`.
- Which part it is, if you can tell: the install, the service, a hook (session start, each message), the
  worker or the night run.
- Anything odd in `journalctl --user -u memory-service` (or `-u memory-worker`, `-u memory-night`).

Look every log over before you paste it: it can hold your project names, paths and lines from your
sessions. Never attach anything from the data root (the stores, the transcripts, `service.token`).

Search the open issues first. If yours is there, add what you saw to it instead of opening a new one.

## Ideas and features

Open an issue that describes the problem before writing code. memory-layer stays small on purpose, so a
feature may be turned down even when it works well. Asking first saves your time.

## Pull requests

- **Fix one problem.** Include everything that fix needs (code, tests, docs), and nothing else.
  Cleanups, refactors and a second fix go in their own pull requests.
- **Show that it works.** Say how you found the bug, how you checked the fix in a real session, and what
  you saw. "Tests pass" isn't enough on its own. For anything you can see in the dashboard, add a before
  and after screenshot to the pull request. Don't commit them.
- **Run the tests:** `~/.local/share/memory-layer/venv/bin/python scripts/run_tests.py` (most need Ollama
  running). Each test uses its own throwaway data folder; a new test must too.
- **Say what you measured.** A commit that touches `memory_layer/`, `skills/` or
  `templates/settings.toml` needs a line in its message: `Replay: <what you replayed, and the result>`
  for a change meant to improve how memory behaves, or `Replay: none, <why not>` for a bug fix, a
  refactor, wording or a test. `scripts/check_replay.py --install` sets up the check as your clone's
  commit-msg hook.
- **Keep the docs true.** `docs/` say how it works now; a change to how something works changes its doc.
- **No private data** in code, tests or fixtures: no real names, emails, paths, tokens or session text.
- **Written with an agent?** That's fine. Say which one, and check its work yourself before you open
  the pull request. `AGENTS.md` has what an agent needs to know about this repo.

A pull request that follows all of this can still be closed. It isn't owed a merge, but it will get an
answer.

## License

By contributing, you agree that your work is released under the [Apache-2.0 license](LICENSE).
