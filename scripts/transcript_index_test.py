"""Transcript index test: every session's words, searched by recall (memory_layer/transcript_index.py).

  1. Building: every ended session's dialogue in pieces, in cache/transcript_index.db; a copy that hasn't changed
     is skipped; nothing is made without a data root.
  2. The search: meaning and keyword rankings fused; a made-up word only keyword search can find; at most
     one piece per session; the asking session left out.
  3. Finished turns only: an open session's last turn waits, a reply sent in two parts is indexed once,
     whole, when the next turn comes; the end of a session indexes its last turn; a reader's cached vectors
     read only the rows added.
  4. Another embedding model: the index is emptied and built again, and readers drop what they hold.
  5. The tools: recall adds the dated passages after its hits (none with the setting at 0, none and no error
     with no index, the jog hint kept when memory has nothing); `passages` with no id searches every
     session; the service's indexing thread.
Uses a throwaway data folder. Needs Ollama (embeddings); no Claude calls.
Run: ~/.local/share/memory-layer/venv/bin/python scripts/transcript_index_test.py
"""

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "transcript-index-test"
shutil.rmtree(TEST_DATA, ignore_errors=True)
TEST_DATA.mkdir(parents=True)
os.environ["MEMORY_LAYER_DATA"] = str(TEST_DATA)  # before importing memory_layer
sys.path.insert(0, str(ROOT))

import anyio  # noqa: E402

from memory_layer import data_root, memory, server, transcript_index as ti  # noqa: E402
from memory_layer.config import RECALL_PASSAGE_CHARS  # noqa: E402
from memory_layer.convert import convert_file, copy_text, encode, ended_record  # noqa: E402

results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ""))
    results.append(bool(ok))


def record(role: str, text: str, minute: int) -> str:
    content = text if role == "user" else [{"type": "text", "text": text}]
    return json.dumps({"type": role, "timestamp": f"2026-11-20T18:{minute:02d}:00Z", "cwd": "/home/x/garden",
                       "message": {"content": content}})


folder = data_root.transcripts()
folder.mkdir(parents=True)


def archive(sid: str, talk: list[tuple[str, str]], ended: bool = True) -> None:
    """A session as Claude Code wrote it, and the service's copy of it (convert.py); `ended`: a SessionEnd."""
    raw = TEST_DATA / "raw" / f"{sid}.jsonl"
    raw.parent.mkdir(parents=True, exist_ok=True)
    raw.write_text("\n".join(record(r, t, i) for i, (r, t) in enumerate(talk)) + "\n")
    (folder / f"{sid}.jsonl").write_text(copy_text(*convert_file(raw)) +
                                         (encode([ended_record("exit")]).decode() if ended else ""))


def count(con, sid: str | None = None) -> int:
    return con.execute("SELECT count(*) FROM pieces" + (" WHERE session = ?" if sid else ""),
                       (sid,) if sid else ()).fetchone()[0]


GARDEN = "aaaa1111-2222-3333-4444-555566667777"
BOATS = "bbbb1111-2222-3333-4444-555566667777"
ROUTER = "cccc1111-2222-3333-4444-555566667777"
OPEN = "eeee1111-2222-3333-4444-555566667777"
archive(GARDEN, [("user", "Let's plan the garden beds for spring."), ("assistant", "Sure. Raised beds or in the ground?"),
                 ("user", "And the fence?"),
                 ("assistant", "The fence posts should be cedar, set 2.4 metres apart, with the gate facing the shed.")])
archive(BOATS, [("user", "How should I store the canoe over winter?"),
                ("assistant", "Upside down on two padded sawhorses, out of the sun, with a cover that breathes.")])
archive(ROUTER, [("user", "Which label is on the spare router?"),
                 ("assistant", "The sticker on the spare router reads QUILLWORT-77, the name you gave it.")])
memory.connect().close()  # the store, so recall can run

# 1. Building
check("a reader makes no index", ti.connect() is None and not ti.path().exists())
con = ti.connect(create=True)
read, added = ti.catch_up(con)
check("catch-up reads every session and indexes each ended one's turns", read == 3 and added == count(con) == 8,
      f"{read} {added}")
check("in the data root's cache folder", ti.path() == TEST_DATA / "cache" / "transcript_index.db" and ti.path().exists())
check("an unchanged copy is skipped", ti.update(con, GARDEN) == 0)
saved = os.environ["MEMORY_LAYER_DATA"]
os.environ["MEMORY_LAYER_DATA"] = str(TEST_DATA / "no-such-root")
check("no data root: nothing made", ti.connect(create=True) is None and not (TEST_DATA / "no-such-root").exists())
os.environ["MEMORY_LAYER_DATA"] = saved

# 2. The search
hits = ti.search("what wood for the fence posts", limit=2)
check("the answer comes first, one piece per session",
      hits and hits[0]["session"] == GARDEN and "cedar" in hits[0]["text"]
      and len({h["session"] for h in hits}) == len(hits) == 2, str([(h["session"][:4], h["text"][:30]) for h in hits]))
check("each hit is dated, scored and says how it ranked",
      hits[0]["time"].startswith("2026-11-20") and "by_meaning" in hits[0] and hits[0]["role"] == "assistant"
      and 0 < hits[0]["score"] <= 1)
kw = ti.search("QUILLWORT-77", limit=1)
check("a made-up word is found by keyword", kw and kw[0]["session"] == ROUTER and kw[0].get("by_words") == 0, str(kw))
check("the asking session is left out, by meaning and by words",
      all(h["session"] != ROUTER for h in ti.search("QUILLWORT-77 router sticker", exclude=ROUTER, limit=3)))
check("common words alone make no keyword query", ti.fts_query("what is the") == "" and
      ti.fts_query("The fence, the FENCE posts") == '"fence" OR "posts"')

# 3. Finished turns only
archive(OPEN, [("user", "And the compost?"), ("assistant", "A three-bin compost system by the back corner works well.")],
        ended=False)
before = len(ti._vectors(con).ids)
check("an open session's last turn waits", ti.update(con, OPEN) == 1 and count(con, OPEN) == 1)
raw = TEST_DATA / "raw" / f"{OPEN}.jsonl"


def send(line: str) -> None:
    with raw.open("a") as f:
        f.write(line + "\n")
    (folder / f"{OPEN}.jsonl").write_text(copy_text(*convert_file(raw)))


send(record("assistant", "Turn it every two weeks with a fork.", 30))  # the same reply, in a second record
check("a reply still going on is not indexed yet", ti.update(con, OPEN) == 0 and count(con, OPEN) == 1)
send(record("user", "Thanks.", 31))
check("the next turn finishes it: indexed once, whole", ti.update(con, OPEN) == 1 and count(con, OPEN) == 2)
fork = ti.search("how often to turn the compost with a fork", limit=1)
check("a reader's cache reads only the new rows, and finds the whole reply",
      len(ti._vectors(con).ids) == before + 2 and fork and "every two weeks" in fork[0]["text"], str(fork))
with (folder / f"{OPEN}.jsonl").open("ab") as f:
    f.write(encode([ended_record("exit")]))
check("the session's end indexes its last turn", ti.update(con, OPEN) == 1 and count(con, OPEN) == 3)

# 4. Another embedding model
first = ti._vectors(con)
with con:
    ti._set_meta(con, "model", "some-other-model")
read, added = ti.catch_up(con)
check("another model: emptied and built again",
      added == count(con) == 11 and ti._meta(con, "model") != "some-other-model", f"{added}")
check("readers drop what they held", ti._vectors(con) is not first and len(ti._vectors(con).ids) == 11)
con.close()

# 5. The tools
out = anyio.run(server.recall, "what wood for the fence posts")
check("recall adds the dated passages after its hits",
      "Older words from past sessions" in out and "2026-11-20" in out and "cedar" in out, out[:300])
log = [json.loads(x) for x in (data_root.system() / "passage_hits.jsonl").read_text().splitlines()]
check("each recall's passages are logged", log[-1]["query"] == "what wood for the fence posts" and log[-1]["hits"])
cut = memory._short("x " * 900, RECALL_PASSAGE_CHARS)
check("a long passage is cut to its length", len(cut) == RECALL_PASSAGE_CHARS and cut.endswith("…"))
ti.RECALL_PASSAGES = 0
check("setting 0: none", "Older words" not in anyio.run(server.recall, "what wood for the fence posts"))
ti.RECALL_PASSAGES = 2
check("jog: none", "Older words" not in anyio.run(lambda: server.recall("fence posts", jog=True)))
check("a notes-only search (kind): none", "Older words" not in anyio.run(lambda: server.recall("fence posts", kind="note")))
out = anyio.run(server.recall, "QUILLWORT-77")
check("nothing in memory: the jog hint stays beside the passages", "jog=true" in out and "QUILLWORT" in out, out[:200])
shutil.move(ti.path(), TEST_DATA / "moved.db")
out = anyio.run(server.recall, "what wood for the fence posts")
check("no index: recall still answers", "Older words" not in out and "No matching memories" in out, out[:200])
shutil.move(TEST_DATA / "moved.db", ti.path())
out = anyio.run(lambda: server.passages(query="the name on the spare router"))
check("passages with no id searches every session", out.startswith("Session cccc1111") and "QUILLWORT" in out, out[:200])
check("passages with neither id nor query asks for a query", "Give a query" in anyio.run(server.passages))

# The service's thread: a new session is indexed after a send
NEW = "dddd1111-2222-3333-4444-555566667777"
archive(NEW, [("user", "Where did we put the spare kayak paddle?"), ("assistant", "On the hooks above the workbench.")])
ti.schedule(NEW)
deadline, got = time.monotonic() + 60, []
while time.monotonic() < deadline:
    got = ti.search("kayak paddle", limit=1)
    if got and got[0]["session"] == NEW:
        break
    time.sleep(0.5)
check("the indexing thread indexes a scheduled session", got and got[0]["session"] == NEW, str(got))

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
