"""Passages test: exact words from an archived transcript (memory_layer/passages.py).

  1. Pieces: a long turn is cut at a line break into pieces no longer than PASSAGE_CHUNK_CHARS.
  2. Finding the session: from a moment id, a fact id, or a session id; plain answers for an old
     chat-tab moment, an unknown id and a moment whose transcript isn't archived.
  3. The search: the turn that answers the query comes first, with its neighbours; one hit per turn, and
     a detail deep in a neighbour's long answer is still a hit; the archive hook's backup copy is never
     read; a 6-character session id and an old wrap- moment both find their transcript.
  4. `moments` shows each moment's id, so `passages` can be called with it.
Uses a throwaway data folder (data/passages-test). Needs Ollama (embeddings); no Claude calls.
Run: ~/.local/share/memory-layer/venv/bin/python scripts/passages_test.py
"""

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "passages-test"
shutil.rmtree(TEST_DATA, ignore_errors=True)
TEST_DATA.mkdir(parents=True)
os.environ["MEMORY_LAYER_DATA"] = str(TEST_DATA)  # before importing memory_layer
sys.path.insert(0, str(ROOT))

from memory_layer import data_root  # noqa: E402
from memory_layer import memory, passages  # noqa: E402
from memory_layer.config import PASSAGE_CHUNK_CHARS, SHORT_ID  # noqa: E402
from memory_layer.convert import convert_file, copy_text  # noqa: E402
from memory_layer.transcript import Session, Turn  # noqa: E402

results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ""))
    results.append(ok)


def record(role: str, text: str, minute: int) -> str:
    content = text if role == "user" else [{"type": "text", "text": text}]
    return json.dumps({"type": role, "timestamp": f"2026-11-20T18:{minute:02d}:00Z", "cwd": "/home/x/garden",
                       "message": {"content": content}})


SID = "aaaa1111-2222-3333-4444-555566667777"
TALK = [
    ("user", "Let's plan the garden beds for spring."),
    ("assistant", "Sure. Raised beds or in the ground?"),
    ("user", "Raised. What about the tomatoes?"),
    ("assistant", "Tomatoes want full sun. Put them on the south side, 60 cm apart."),
    ("user", "And the fence?"),
    ("assistant", "The fence posts should be cedar, set 2.4 metres apart, with the gate facing the shed."),
    ("user", "Good. Then compost."),
    ("assistant", "A three-bin compost system by the back corner works well."),
]

folder = data_root.transcripts(TEST_DATA)  # the service's copies, one file per session id
folder.mkdir(parents=True)


def archive(sid: str, lines: list[str]) -> None:
    """A session as Claude Code wrote it, and the service's copy of it (convert.py), which passages reads."""
    raw = TEST_DATA / "raw" / "-home-x-garden" / f"{sid}.jsonl"
    raw.parent.mkdir(parents=True, exist_ok=True)
    raw.write_text("\n".join(lines) + "\n")
    (folder / f"{sid}.jsonl").write_text(copy_text(*convert_file(raw)))


archive(SID, [record(r, t, i) for i, (r, t) in enumerate(TALK)])
# Another session: never read for this one.
archive("aaaa2222-0000-0000-0000-000000000000", [record("user", "The fence posts are aluminium, 9 metres apart.", 0)])

con = memory.connect()
mid = memory.upsert_moment(con, SID, title="Garden beds", summary="Planned the spring garden.", origin="wrap_up",
                           started="2026-11-20T11:00:00", ended="2026-11-20T11:10:00")
fid = memory.add_fact(con, "Jack wants raised garden beds.", who="user", status="decided", session_id=SID,
                      origin="wrap_up")
chat = memory.upsert_moment(con, "chat-20261101-100000", title="Old chat", summary="A chat-tab chat.",
                            origin="wrap_up", started="2026-11-01T10:00:00", ended="2026-11-01T10:10:00")
lost = memory.upsert_moment(con, "bbbb1111-0000-0000-0000-000000000000", title="Not archived", summary="Gone.",
                            origin="ingest", started="2026-11-02T10:00:00", ended="2026-11-02T10:10:00")
con.commit()

# 1. Pieces
long_text = "\n".join(f"Line {i}: " + "word " * 30 for i in range(40))
ps = passages.pieces(Session("x", "p", turns=[Turn("assistant", long_text)]))
check("pieces: a long turn becomes several pieces", len(ps) > 1, str(len(ps)))
check("...none longer than the limit", all(len(p.text) <= PASSAGE_CHUNK_CHARS for p in ps))
check("...each starts at a line", all(p.text.startswith("Line ") for p in ps), str([p.text[:10] for p in ps]))

# 2. Finding the session
check("find: a moment id", passages.find_session(con, mid[:SHORT_ID]) == (SID, '"Garden beds"'))
check("find: a fact id leads to its session", passages.find_session(con, fid[:SHORT_ID])[0] == SID)
check("find: a session id, labelled with its moment", passages.find_session(con, SID[:8]) == (SID, '"Garden beds"'))
reply = passages.passages(con, chat[:SHORT_ID], "anything")
check("an old chat-tab moment: no transcript, said plainly", "chat tab" in reply, reply)
reply = passages.passages(con, "ffffffff", "anything")
check("an unknown id: said plainly", reply.startswith("No memory has id"), reply)
reply = passages.passages(con, lost[:SHORT_ID], "anything")
check("a moment whose transcript isn't archived", reply.startswith("No archived transcript"), reply)
check("an empty query asks for one", passages.passages(con, mid[:SHORT_ID], " ").startswith("Give a query"))

# 3. The search
reply = passages.passages(con, mid[:SHORT_ID], "how far apart are the fence posts", limit=2)
first = reply.split("### 1.")[1].split("### 2.")[0] if "### 1." in reply else ""
check("search: the answering turn comes first", "Claude: The fence posts should be cedar" in first, reply)
check("...with the question before it", "User (before): And the fence?" in first, first)
check("...and the turn after it", "User (after): Good. Then compost." in first, first)
check("...a timestamp and the turn number", "turn 6 of 8" in first and "2026-11-20" in first, first)
check("...another session's copy is never read", "aluminium" not in reply, reply)
hits = passages.best(passages.load(folder / f"{SID}.jsonl"), "fence posts", 4)
turns = [p.turn for _, p in hits]
check("...at most one hit per turn", len(turns) == len(set(turns)), str(turns))
# A short question ranks first; the detail is deep in the long answer after it, past the neighbour's trim.
long_sid = "cccc1111-2222-3333-4444-555566667777"
answer = "\n\n".join(["Some background on the shed. " * 20] * 4 + ["The shed roof pitch is 22 degrees, with cedar shingles."])
archive(long_sid, [record("user", "What about the shed roof pitch?", 0), record("assistant", answer, 1)])
reply = passages.passages(con, long_sid[:8], "shed roof pitch", limit=2)
answer_hit = next((h for h in reply.split("### ")[1:] if h.split(",")[0].endswith("turn 2 of 2")), "")
check("...a detail deep in a neighbour's long answer is still found",
      "Claude: …" in answer_hit and "22 degrees" in answer_hit, reply)
check("...a session id of 6 characters works", passages.find_session(con, long_sid[:6])[0] == long_sid)
wm = memory.upsert_moment(con, "wrap-20261120-120000", title="Old wrap", summary="Before step 1.", origin="wrap_up",
                          code_session=SID, started="2026-11-20T12:00:00", ended="2026-11-20T12:10:00")
check("...an old wrap- moment reads its Code session", passages.find_session(con, wm[:SHORT_ID])[0] == SID)
wf = memory.add_fact(con, "Jack keeps the shed roof at 22 degrees.", who="user", status="decided", source_id=wm,
                     session_id="wrap-20261120-120000", origin="wrap_up")
check("...and so does a fact that old wrap-up saved", passages.find_session(con, wf[:SHORT_ID])[0] == SID)

# 4. `moments` shows the id
check("moments show their id", f"id {mid[:SHORT_ID]}" in memory.format_moment(memory.get_moment(con, SID)))

con.close()
shutil.rmtree(TEST_DATA, ignore_errors=True)
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
