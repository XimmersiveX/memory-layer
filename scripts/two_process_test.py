"""Two processes, one memory file: a running MCP server sees what another process writes.

Each Code session's server, the hooks and ingest are separate processes on data/memory.db.
(With Chroma this used to fail with "Error finding id"; SQLite in WAL mode
handles it.) Uses a throwaway data folder (data/two-process-test).
Run: ~/.local/share/memory-layer/venv/bin/python scripts/two_process_test.py
"""

import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "two-process-test"
ENV = {**os.environ, "MEMORY_LAYER_DATA": str(DATA), "PYTHONWARNINGS": "ignore"}


def text_of(result) -> str:
    return "\n".join(getattr(c, "text", str(c)) for c in result.content)


def write_from_other_process() -> None:
    code = (
        "from memory_layer import memory;"
        "con = memory.connect();"
        "memory.add_fact(con, 'The two-process test animal is an otter.', origin='test')"
    )
    subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=ENV, check=True, capture_output=True)


def edit_note_from_other_process() -> None:
    """Another process changes the note from rev 1, as a second session would (ADR-001)."""
    code = (
        "from memory_layer import memory, notes;"
        "con = memory.connect();"
        "notes.edit(con, 'test/start-here.md', 'One line.', 'Edited by the other process.', rev=1)"
    )
    subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=ENV, check=True, capture_output=True)


async def main() -> int:
    shutil.rmtree(DATA, ignore_errors=True)
    params = StdioServerParameters(command=sys.executable, args=["-m", "memory_layer.server"], cwd=str(ROOT), env=ENV)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print("remember ->", text_of(await session.call_tool("remember", {"text": "The two-process test color is teal."})))
            write_from_other_process()
            print("other process wrote")
            r = await session.call_tool("recall", {"query": "two-process test animal"})
            out = text_of(r)
            print("recall after outside write ->", out, "| is_error:", r.is_error)
            r2 = await session.call_tool("recall", {"query": "two-process test color"})
            out2 = text_of(r2)
            # Two writers on one note: this session read rev 1, another process changed it meanwhile.
            await session.call_tool("notes_edit", {"path": "test/start-here.md", "body": "# Test\n\nOne line.\n"})
            edit_note_from_other_process()
            stale = text_of(await session.call_tool("notes_edit", {"path": "test/start-here.md", "old": "One line.",
                                                                   "new": "Mine.", "rev": 1}))
            now = text_of(await session.call_tool("notes_read", {"path": "test/start-here.md"}))
            print("stale note edit ->", stale)
    shutil.rmtree(DATA, ignore_errors=True)
    ok = ((not r.is_error) and "otter" in out.lower() and "teal" in out2.lower()
          and stale.startswith("Refused:") and "rev 2" in stale and "Edited by the other process." in now)
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
