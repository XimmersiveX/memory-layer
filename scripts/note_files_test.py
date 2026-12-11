"""Each project's files folder (memory_layer/note_files.py): a stray Markdown note is taken in.

  1. a new .md file becomes a note at the same path, and the file is deleted
  2. a changed copy of a note becomes a revision; an identical one is just deleted
  3. a copy of a removed note brings it back
  4. other files (screenshots, fixtures) and hidden folders are left alone
  5. no files folder: nothing happens

Embeddings are faked, so this needs no Ollama. Uses a throwaway data folder (data/note-files-test).
Run: ~/.local/share/memory-layer/venv/bin/python scripts/note_files_test.py
"""

import hashlib
import os
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "note-files-test"
shutil.rmtree(TEST_DATA, ignore_errors=True)
TEST_DATA.mkdir(parents=True)
os.environ["MEMORY_LAYER_DATA"] = str(TEST_DATA)  # before importing memory_layer
sys.path.insert(0, str(ROOT))

from memory_layer import data_root, memory, note_files, notes  # noqa: E402

results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ""))
    results.append(bool(ok))


def vec(text: str) -> np.ndarray:
    v = np.frombuffer(hashlib.sha256(text.encode()).digest(), dtype=np.uint8).astype(np.float32) - 127.5
    return v / np.linalg.norm(v)


memory.embed_many = lambda texts: np.stack([vec(t) for t in texts]) if texts else np.zeros((0, 32), dtype=np.float32)
memory.embed = lambda text, query=False: vec(text)

con = memory.connect()
home = data_root.files()
check("the files folder is personal/files", home == TEST_DATA / "personal" / "files")

# 5. No files folder yet.
check("no folder: nothing to do", note_files.adopt(con) == {"adopted": 0, "changed": 0, "same": 0})


def put(path: str, text: str) -> Path:
    f = home / path
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")
    return f


# 1. A new note left as a file.
f = put("proj/scratch-plan.md", "# Plan\n\nWritten by habit.\n")
found = note_files.adopt(con)
n = notes.get(con, "proj/scratch-plan.md")
check("a new .md becomes a note", found["adopted"] == 1 and n is not None and "by habit" in n["body"], str(found))
check("...and its file is deleted", not f.exists())

# 2. A changed copy, then an identical one.
notes.create(con, "proj/start-here.md", "# Proj\n\nFirst.\n", reason="test")
put("proj/start-here.md", "# Proj\n\nFirst, and a line added in the file.\n")
found = note_files.adopt(con)
n = notes.get(con, "proj/start-here.md")
check("a changed copy becomes a revision", found["changed"] == 1 and n["rev"] == 2 and "added in the file" in n["body"])
put("proj/start-here.md", n["body"])
found = note_files.adopt(con)
check("an identical copy is only deleted", found["same"] == 1 and notes.get(con, "proj/start-here.md")["rev"] == 2
      and not (home / "proj/start-here.md").exists())

# 3. A removed note's copy brings it back.
notes.remove(con, "proj/scratch-plan.md", rev=1, reason="test")
put("proj/scratch-plan.md", "# Plan\n\nBack again.\n")
note_files.adopt(con)
n = notes.get(con, "proj/scratch-plan.md")
check("a removed note comes back", not n["removed"] and "Back again" in n["body"])

# 4. What isn't a note stays.
shot = home / "proj" / "shots" / "a.png"
shot.parent.mkdir(parents=True, exist_ok=True)
shot.write_bytes(b"\x89PNG")
hidden = put("proj/.trash/old.md", "# Old\n")
note_files.adopt(con)
check("other files stay", shot.exists())
check("hidden folders are never read", hidden.exists())

con.close()
shutil.rmtree(TEST_DATA, ignore_errors=True)
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
