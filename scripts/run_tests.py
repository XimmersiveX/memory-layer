"""Run every test, one after another, and say which failed. Run after changing the server, store, parser,
ingest or the night run. Each test uses its own throwaway data folder; real memory is untouched.
Needs Ollama (the embedding model) for most of them.

Run with the project's Python:
  Linux:   ~/.local/share/memory-layer/venv/bin/python scripts/run_tests.py
Add -v to see each test's full output. MEMORY_LAYER_OFF is cleared for the tests (wake_test and
transcript_test drive the real hooks, which do nothing while it is set) and the run says so.
"""

import os
import subprocess
import sys
import time
from pathlib import Path

TESTS = ["smoke_test", "strength_test", "mcp_roundtrip", "two_process_test", "transcript_test",
         "review_test", "finder_test", "night_test", "stretch_facts_test", "open_edits_test", "one_step_test",
         "repeats_test", "session_test", "passages_test", "transcript_index_test", "service_test", "turns_test", "wake_test", "notes_test", "notes_import_test", "note_files_test", "settings_test", "check_replay_test", "skills_test", "invariants_test", "sorting_test", "still_true_test", "dashboard_test", "install_test"]


def main() -> int:
    verbose = "-v" in sys.argv[1:]
    here = Path(__file__).resolve().parent
    failed = []
    env = dict(os.environ)
    if env.pop("MEMORY_LAYER_OFF", None) is not None:
        print("MEMORY_LAYER_OFF was set: cleared for the tests (the hooks they drive would do nothing)\n")
    for name in TESTS:
        t = time.perf_counter()
        r = subprocess.run([sys.executable, str(here / f"{name}.py")], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=env)
        out = (r.stdout + r.stderr).strip()
        last = next((ln for ln in reversed(out.splitlines()) if ln.strip()), "")
        print(f"{'ok  ' if r.returncode == 0 else 'FAIL'} {name:18} {time.perf_counter() - t:5.1f}s  {last[:70]}")
        if verbose or r.returncode != 0:
            print("\n".join("     " + ln for ln in out.splitlines()[-40:]))
        if r.returncode != 0:
            failed.append(name)
    print(f"\n{len(TESTS) - len(failed)}/{len(TESTS)} passed" + (f"; failed: {', '.join(failed)}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
