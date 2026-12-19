"""Wake note per session test (docs/wake-and-rules.md).

  1. A wrap-up's hand-over goes to the first session opened in its project's folder, once; a session in
     another folder gets nothing of that project; the same project on the other system (same folder name) counts.
  2. A resumed or compacted session gets its own hand-over again; the session that wrote it doesn't get it.
  3. A newer session in the folder without a hand-over (ingest) replaces the old hand-over.
  4. A read-only store shows the hand-over without claiming it.
  5. The SessionStart client with the service down builds the note itself, claim and log included.
  6. The file (data/wake.md) keeps the newest hand-over, as before.
  7. Scoped to the folder: a project's own threads only there; dated threads from anywhere within a
     week (overdue too, quiet ones too); the night line only in memory-layer; due dates read from the text.
  8. The rules (how-we-work.md) come first, the whole stays under WAKE_MAX_CHARS (compact, then cut), the rules
     are saved as the last good copy, and the client sends that copy alone when the store can't be opened.
  9. The second hook: the folder's start-here note in full (any case), counted as a use and logged; nothing for
     a folder without one; cut at a line when too long; the client sends it with the service down; a subfolder
     or git worktree gets its project's note, the nearest name first; front matter left out; count=False sends
     it uncounted; a locked store reads it from the note store directly.
Uses a throwaway data folder (data/wake-test). Needs Ollama (embeddings); no Claude calls.
Run: ~/.local/share/memory-layer/venv/bin/python scripts/wake_test.py
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "wake-test"
shutil.rmtree(TEST_DATA, ignore_errors=True)
TEST_DATA.mkdir(parents=True)
os.environ["MEMORY_LAYER_DATA"] = str(TEST_DATA)  # before importing memory_layer
os.environ["XDG_STATE_HOME"] = str(TEST_DATA / "state")  # the /turns hook's cursors (the catch-up wake_client starts)
os.environ["MEMORY_LAYER_CLAUDE_PROJECTS"] = str(TEST_DATA / "claude-projects")  # never the real sessions
os.environ["MEMORY_LAYER_URL"] = "http://127.0.0.1:9"  # nothing listens: the client must work alone
sys.path.insert(0, str(ROOT))

from memory_layer import memory, wake_hook  # noqa: E402

results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  -> {detail}"))


def wake(con, folder, sid):
    h = memory.find_handover(con, folder, sid)
    if h is not None and not memory.claim_handover(con, h["id"], sid):
        h = None
    return memory.session_wake_text(con, folder, handover=h)


con = memory.connect()
memory.upsert_moment(con, "s-garden", title="Garden beds planned", summary="Planned the raised beds.",
                     cwd="/home/x/dev/garden", started="2026-11-28T10:00:00", origin="wrap_up",
                     next_session="Order the cedar boards first.", code_session="s-garden")
memory.upsert_moment(con, "s-shop", title="Shop shelves", summary="Measured the shelves.",
                     cwd="/home/x/dev/shop", started="2026-11-28T11:00:00", origin="wrap_up",
                     next_session="Buy brackets.", code_session="s-shop")

other = wake(con, "/home/x/dev/notes", "s-other")
check("another folder: nothing of other projects", "What I left" not in other and "Shop shelves" not in other
      and "Garden" not in other and "Nothing in memory is about this folder" in other, other[:400])
first = wake(con, r"C:\code\garden", "s-new")
check("the same project on the other system: its hand-over",
      "Order the cedar boards" in first and "Buy brackets" not in first, first[:600])
check("...claimed by that session", memory._claimed_by(con, memory.find_handover(
    con, "/home/x/dev/garden", "s-new")["id"]) == "s-new")
check("the note opens with the check-first line (2026-12-06)", first.split("\n")[2] == memory.CHECK_FIRST
      and memory.CHECK_FIRST in other, first[:300])
import asyncio  # noqa: E402
from memory_layer import notes, server  # noqa: E402
notes.create(con, "garden/start-here.md", "# Garden\n\nBeds built.\n", reason="test")
notes.create(con, "garden/ideas.md", "# Ideas\n\nA pond.\n", reason="test")
con.commit()
start_here, idea = (asyncio.run(server.notes_read(p)) for p in ("garden/start-here.md", "garden/ideas.md"))
check("notes_read: a start-here note carries the check-first line, other notes don't",
      memory.CHECK_FIRST in start_here and "Beds built." in start_here and memory.CHECK_FIRST not in idea,
      start_here[:300] + " | " + idea[:200])
found = asyncio.run(server.notes_read("garden/start-here.md", query="beds"))
check("notes_read with a query: the rev, the check-first line, the outline, the part with its lines",
      "rev=1" in found and memory.CHECK_FIRST in found and "1  # Garden" in found
      and "lines 1-3 (has the words)" in found and "3\tBeds built." in found, found)
check("...a query on a folder says it searches one note", "searches one note" in
      asyncio.run(server.notes_read("garden/", query="beds")))
second = wake(con, "/home/x/dev/garden", "s-second")
check("a second session in the folder: no hand-over", "What I left" not in second, second[:400])
again = wake(con, "/home/x/dev/garden", "s-new")
check("the same session again (resumed, compacted): its hand-over again", "Order the cedar boards" in again)
own = wake(con, "/home/x/dev/shop", "s-shop")
check("the session that wrote it (after a compaction): not its own hand-over", "Buy brackets" not in own)

memory.upsert_moment(con, "s-shop2", title="Shop lights", summary="Hung the lights.", cwd="/home/x/dev/shop",
                     started="2026-11-28T12:00:00")
later = wake(con, "/home/x/dev/shop", "s-third")
check("a newer session in the folder without a hand-over: the old one is spent", "Buy brackets" not in later)

# Wrap-up is optional: a session nobody wrapped up hands on the open items ingest found in it.
memory.upsert_moment(con, "s-barn", title="Barn roof", summary="Patched the roof.", cwd="/home/x/dev/barn",
                     started="2026-11-28T14:00:00", origin="ingest",
                     open_items=["Seal the ridge cap.", "Buy flashing.", "Check the gutter.", "Paint the trim.",
                                 "Fix the door."])
barn = wake(con, "/home/x/dev/barn", "s-barn-next")
check("not wrapped up: its open items handed on, at most WAKE_LEFT_OPEN, the rest pointed to",
      "Left open last time" in barn and "- Seal the ridge cap." in barn and "- Paint the trim." in barn
      and "Fix the door." not in barn and "1 more: `moments`" in barn, barn[:700])
check("...claimed once, like a wrap-up's", "Left open last time" not in wake(con, "/home/x/dev/barn", "s-barn-3"))
check("...never to the session it came from", "Left open" not in wake(con, "/home/x/dev/barn", "s-barn"))
memory.upsert_moment(con, "s-silo", title="Silo", summary="Measured.", cwd="/home/x/dev/silo",
                     started="2026-11-28T15:00:00", origin="wrap_up", open_items=["Call the county."],
                     code_session="s-silo")
silo = wake(con, "/home/x/dev/silo", "s-silo-next")
check("a wrap-up without a note: its open items are threads, not a hand-over",
      "Left open" not in silo and "What I left" not in silo, silo[:500])

file_text = memory.wake_text(con)
check("the file: the newest hand-over, as before (Shop shelves is the newest with one)",
      "Buy brackets" in file_text, file_text[:600])

memory.upsert_moment(con, "s-yard", title="Yard drainage", summary="Dug the trench.", cwd="/home/x/dev/yard",
                     started="2026-11-28T13:00:00", origin="wrap_up", next_session="Lay the pipe.",
                     code_session="s-yard")
con.close()
ro = memory.connect_read_only()
shown = memory.find_handover(ro, "/home/x/dev/yard", "s-ro")
check("read-only: the hand-over shown, not claimed", shown is not None and memory._claimed_by(ro, shown["id"]) is None)
ro.close()

out = subprocess.run([sys.executable, "-I", str(ROOT / "memory_layer" / "wake_client.py")],
                     input=json.dumps({"session_id": "s-hook", "cwd": "/home/x/dev/yard", "source": "startup"}).encode(),
                     capture_output=True, timeout=60, env=os.environ.copy())
try:
    ctx = json.loads(out.stdout)["hookSpecificOutput"]
except (ValueError, KeyError):
    ctx = {}
check("the client with the service down: the note, built locally", ctx.get("hookEventName") == "SessionStart"
      and "Lay the pipe" in ctx.get("additionalContext", "") and wake_hook.HEADER_NO_RULES in ctx["additionalContext"]
      and "Yard drainage" in ctx["additionalContext"],
      out.stdout.decode()[:300] + out.stderr.decode()[-500:])
log = [json.loads(line) for line in (TEST_DATA / "system" / "wakes.jsonl").read_text().splitlines()]
check("...logged, with the hand-over it gave", log[-1]["via"] == "local" and log[-1]["handover"]
      and log[-1]["session_id"] == "s-hook", str(log[-1]))
con = memory.connect()
check("...and claimed", "Lay the pipe" not in wake(con, "/home/x/dev/yard", "s-after"))

# 7. Scoped to the folder.
check("due dates from the text", [memory.due_from_text(t) for t in (
    "Around 2026-12-03: recheck", "Around late December 2026: check", "Around Nov 2027 and Nov 2028: score it",
    "In a year or two, check", "Jack plans the shed; bought on 2026-11-17 the wood",
    "Decide 2027 hosting: laptop or VPS", "marketing 2026 recap: later", "Around Sept 2027: renew")]
    == ["2026-12-03", "2026-12-20", "2027-11-01", None, None, None, None, "2027-09-01"])
NOW = "2026-12-01T09:00:00"
memory.open_thread(con, "Around 2026-12-05: renew the garden permit", project="garden", at="2026-11-01T09:00:00")
memory.open_thread(con, "Around 2026-11-28: call the plumber back", at="2026-11-20T09:00:00")
memory.open_thread(con, "Around late January 2027: order seeds", project="garden", at=NOW)
memory.open_thread(con, "Shop: decide on pegboard or slatwall", project="shop", at=NOW)
memory.open_thread(con, "Someday: learn to play the banjo", at=NOW)
t = {r["text"][:20]: r for r in con.execute("SELECT text, due FROM threads")}
check("...stored on the thread", t["Around 2026-12-05: r"]["due"] == "2026-12-05"
      and t["Someday: learn to pl"]["due"] is None, str({k: r["due"] for k, r in t.items()}))
shop = memory.session_wake_text(con, "/home/x/dev/shop", at=NOW)
check("a project's own threads in its folder", "pegboard or slatwall" in shop, shop)
garden = memory.session_wake_text(con, "/home/x/dev/garden", at=NOW)
check("...not in another project's", "pegboard" not in garden and "banjo" not in garden, garden)
check("due within a week, from any project, even a quiet one (opened a month ago)",
      "renew the garden permit" in shop and "due 2026-12-05" in shop, shop)
check("overdue says so", "overdue since 2026-11-28: Around 2026-11-28: call the plumber" in shop, shop)
check("...for a week, then it drops out", "call the plumber" not in memory.session_wake_text(
    con, "/home/x/dev/shop", at="2026-12-06T09:00:00"))
check("not yet due: not shown, even in its own project", "order seeds" not in garden, garden)
check("a dated thread isn't shown twice in its own project", garden.count("renew the garden permit") == 1, garden)
scratch = memory.session_wake_text(con, "/home/x/.config/Claude/scratch-2026-12-01-abc", at=NOW)
check("a scratch folder: only what's due", "renew the garden permit" in scratch and "Shop shelves" not in scratch
      and "pegboard" not in scratch and "Nothing in memory is about this folder" not in scratch, scratch)
moment_ids = [r["id"] for r in memory.latest_moments(con, limit=2)]
memory.propose(con, "merge", {"keep": moment_ids[0][:8], "drop": moment_ids[1][:8]}, cites=moment_ids,
               reason="test", at=NOW)
check("an open proposal from before doesn't show, even in memory-layer (changes are applied at once)",
      "proposal" not in memory.session_wake_text(con, "/srv/dev/memory-layer", at=NOW))
check("...nor in other projects", "proposal" not in shop and "proposal" not in scratch)

# 8. The rules, the size cap, the last good copy.
from memory_layer import notes  # noqa: E402
notes.create(con, "how-we-work.md", "# How we work\n\n- Always test the rope before climbing.\n", reason="test")
con.close()
out = json.loads(wake_hook.respond({"session_id": "s-rules", "cwd": "/home/x/dev/shop"}))
text = out["hookSpecificOutput"]["additionalContext"]
check("the rules first, then the wake note", text.index("test the rope") < text.index("# Memory wake note"), text[:600])
check("...under the header that names them (without a rules note it doesn't promise any)",
      text.startswith(wake_hook.HEADER) and "first how we work" not in wake_hook.HEADER_NO_RULES, text[:200])
check("...saved as the last good copy", "test the rope" in wake_hook.RULES_COPY.read_text())
log = [json.loads(line) for line in (TEST_DATA / "system" / "wakes.jsonl").read_text().splitlines()]
check("...its size logged", log[-1]["chars"] == len(text) and log[-1]["trimmed"] == "", str(log[-1]))
from memory_layer.config import WAKE_MAX_CHARS  # noqa: E402
big_note = lambda compact: "short note\n" if compact else "x" * WAKE_MAX_CHARS  # noqa: E731
fitted, how = wake_hook.fit("rule one", big_note)
check("too long: the compact note", how == "compact" and fitted.endswith("short note\n"), how)
fitted, how = wake_hook.fit("rule one", lambda compact: "line\n" * WAKE_MAX_CHARS)
check("still too long: cut at a line, under the cap, rules kept", how == "cut" and len(fitted) <= WAKE_MAX_CHARS
      and "rule one" in fitted and fitted.endswith("have the rest.\n"), f"{how} {len(fitted)}")

# 9. The start-here note, the second SessionStart hook.
con = memory.connect()
sh = notes.create(con, "Shop/start-here.md", "# Shop\n\n## Open\n\n- Sand the shelves.\n", reason="test")
con.close()
got = json.loads(wake_hook.start_here({"session_id": "s-sh", "cwd": "/home/x/dev/shop"}))
text = got["hookSpecificOutput"]["additionalContext"]
check("start-here: the folder's note in full, any case, with the check-first line",
      "Sand the shelves." in text and "`Shop/start-here.md`" in text and memory.CHECK_FIRST in text, text[:400])
con = memory.connect()
check("...counted as a use", con.execute("SELECT count(*) FROM note_uses WHERE how='wake'").fetchone()[0] == 1)
con.close()
log = [json.loads(line) for line in (TEST_DATA / "system" / "wakes.jsonl").read_text().splitlines()]
check("...logged as the start-here part", log[-1]["part"] == "start-here" and log[-1]["chars"] == len(text), str(log[-1]))
check("...nothing for a folder without one", wake_hook.start_here({"cwd": "/home/x/dev/yard"}) == ""
      and wake_hook.start_here({}) == "")
con = memory.connect()
note_line = "a line of the note\n"  # just over the cap: every character is embedded, and CI embeds on a CPU
notes.create(con, "big/start-here.md", "# Big\n\n" + note_line * (WAKE_MAX_CHARS // len(note_line) + 50),
             reason="test")
con.close()
text = json.loads(wake_hook.start_here({"cwd": "/srv/big"}))["hookSpecificOutput"]["additionalContext"]
check("...a long one cut at a line, under the cap", len(text) <= WAKE_MAX_CHARS
      and text.endswith(wake_hook.START_HERE_TAIL), f"{len(text)} {text[-80:]!r}")
r = subprocess.run([sys.executable, "-I", str(ROOT / "memory_layer" / "start_here_client.py")],
                   input=json.dumps({"session_id": "s-sh2", "cwd": "/home/x/dev/shop"}), capture_output=True,
                   text=True, env={**os.environ}, timeout=60)
check("...the client, service down: builds it here", "Sand the shelves." in r.stdout, r.stdout[:300] + r.stderr[-300:])

# The project as ingest finds it: a subfolder, a git worktree; front matter left out; an uncounted send.
tree = TEST_DATA / "tree"
(tree / "shop" / "src").mkdir(parents=True)
(tree / "shop" / ".git" / "worktrees" / "jig").mkdir(parents=True)
(tree / "shop-jig").mkdir()
(tree / "shop-jig" / ".git").write_text(f"gitdir: {tree / 'shop' / '.git' / 'worktrees' / 'jig'}\n")


def sh_text(cwd, **kw):
    got = wake_hook.start_here({"cwd": str(cwd)}, **kw)
    return json.loads(got)["hookSpecificOutput"]["additionalContext"] if got else ""


check("...a subfolder gets its project's note", "Sand the shelves." in sh_text(tree / "shop" / "src"))
check("...a git worktree gets its main checkout's note", "Sand the shelves." in sh_text(tree / "shop-jig"))
con = memory.connect()
notes.create(con, "shop-jig/start-here.md", "# Jig\n\nGlue the base.\n", reason="test")
con.close()
check("...the nearest name wins: a worktree with a note of its own gets that one",
      "Glue the base." in sh_text(tree / "shop-jig") and "Sand the shelves." not in sh_text(tree / "shop-jig"))
con = memory.connect()
notes.create(con, "fm/start-here.md", "---\nproject: fm\nkind: start-here\n---\n\n# Fm\n\nOil the saw.\n", reason="test")
con.close()
fm = sh_text("/srv/fm")
check("...the front matter is left out", "Oil the saw." in fm and "kind: start-here" not in fm, fm[-200:])
con = memory.connect()
before = con.execute("SELECT count(*) FROM note_uses WHERE how='wake'").fetchone()[0]
con.close()
sh_text("/srv/fm", count=False)
con = memory.connect()
after = con.execute("SELECT count(*) FROM note_uses WHERE how='wake'").fetchone()[0]
con.close()
log = [json.loads(line) for line in (TEST_DATA / "system" / "wakes.jsonl").read_text().splitlines()]
check("...count=False (the service may have counted it): sent and logged, not counted",
      after == before and log[-1]["counted"] is False, f"{before} {after} {log[-1]}")

broken = TEST_DATA.parent / "wake-test-broken"
shutil.rmtree(broken, ignore_errors=True)
(broken / "system").mkdir(parents=True)
(broken / "memory" / "store.db").mkdir(parents=True)  # a folder where the store should be: nothing can open it
(broken / "system" / "rules.md").write_text("- Always test the rope before climbing.\n")
env = dict(os.environ, MEMORY_LAYER_DATA=str(broken))
out = subprocess.run([sys.executable, "-I", str(ROOT / "memory_layer" / "wake_client.py")],
                     input=json.dumps({"session_id": "s-broken", "cwd": "/home/x/dev/shop"}).encode(),
                     capture_output=True, timeout=60, env=env)
try:
    ctx = json.loads(out.stdout)["hookSpecificOutput"]["additionalContext"]
except (ValueError, KeyError):
    ctx = ""
import sqlite3  # noqa: E402
real_connect = memory.connect
memory.connect = lambda *a, **k: (_ for _ in ()).throw(sqlite3.OperationalError("database is locked"))
try:
    locked = json.loads(wake_hook.respond({"session_id": "s-locked", "cwd": "/home/x/dev/shop"}))
    locked_sh = wake_hook.start_here({"session_id": "s-locked", "cwd": "/home/x/dev/shop"})
finally:
    memory.connect = real_connect
locked = locked["hookSpecificOutput"]["additionalContext"]
check("a locked store (read-only, no note views): the rules from the last good copy, and the note",
      "test the rope" in locked and "# Memory wake note" in locked, locked[:500])
locked_sh = json.loads(locked_sh)["hookSpecificOutput"]["additionalContext"] if locked_sh else ""
check("a locked store: the start-here note read from the note store directly, uncounted",
      "Sand the shelves." in locked_sh, locked_sh[:300])
check("the store can't be opened: the last rules alone", "test the rope" in ctx and "couldn't be opened" in ctx,
      out.stdout.decode()[:300] + out.stderr.decode()[-500:])
shutil.rmtree(broken, ignore_errors=True)

shutil.rmtree(TEST_DATA, ignore_errors=True)
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
