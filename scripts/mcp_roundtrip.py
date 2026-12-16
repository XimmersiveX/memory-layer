"""Start the MCP server over stdio and call every tool: remember, recall, wrap_up, moments, threads, review.

Uses a throwaway data folder (data/mcp-test) so real memory is untouched.
Run: ~/.local/share/memory-layer/venv/bin/python scripts/mcp_roundtrip.py
"""

import asyncio
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "mcp-test"
LIVE = TEST_DATA / "claude-projects"  # stands in for ~/.claude/projects (Claude Code's live transcripts)


def text_of(result) -> str:
    return "\n".join(getattr(c, "text", str(c)) for c in result.content)


async def main() -> int:
    shutil.rmtree(TEST_DATA, ignore_errors=True)
    TEST_DATA.mkdir(parents=True)  # feedback mode on, as for us: wrap-up names the pushes left unlabelled
    (TEST_DATA / "settings.toml").write_text('[feedback]\nmode = "on"\n', encoding="utf-8")
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "memory_layer.server"],
        cwd=str(ROOT),
        env={**{k: v for k, v in os.environ.items() if k != "MEMORY_LAYER_CLIENT"},
             "MEMORY_LAYER_DATA": str(TEST_DATA), "PYTHONWARNINGS": "ignore",
             "MEMORY_LAYER_CLAUDE_PROJECTS": str(LIVE),
             "MEMORY_LAYER_WRAP_UP_RETRY": "1", "MEMORY_LAYER_WRAP_UP_RECHECK": "4"},
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            instructions = init.instructions or ""
            tools = sorted(t.name for t in (await session.list_tools()).tools)
            print("tools:", tools)

            r = await session.call_tool("remember", {"text": "The secret test word for the memory layer is 'pomegranate'.",
                                                     "who": "user", "status": "stated"})
            print("remember ->", text_of(r))

            r = await session.call_tool("recall", {"query": "secret test word"})
            out = text_of(r)
            print("recall ->", out)

            # Saying the same thing again strengthens the stored fact instead of adding a copy.
            r = await session.call_tool("remember", {"text": "The secret test word for the memory layer is 'pomegranate'",
                                                     "who": "user", "status": "stated"})
            again = text_of(r)
            print("remember again ->", again)

            # Nothing is cold yet, so a jog finds nothing.
            r = await session.call_tool("recall", {"query": "secret test word", "jog": True})
            jog = text_of(r)
            print("recall jog ->", jog)

            r = await session.call_tool("wrap_up", {
                "title": "Planning a vegetable garden",
                "summary": "Jack planned a small raised-bed vegetable garden for spring. He chose tomatoes, "
                           "peppers and basil, and decided on a drip irrigation kit instead of hand watering.",
                "decisions": ["Use drip irrigation instead of hand watering"],
                "open_items": ["Buy the raised-bed lumber"],
                "keep": "Jack is starting a raised-bed vegetable garden this spring.",
                "facts": [
                    {"text": "Jack decided on a drip irrigation kit for his raised-bed garden.", "who": "user",
                     "status": "decided", "tier": "normal"},
                    {"text": "Claude suggested adding marigolds; Jack has not decided.", "who": "claude",
                     "status": "suggested", "tier": "detail"},
                ],
                "claude_keeps": [
                    {"text": "Watching a garden plan grow from one raised bed felt like a good way to start small.",
                     "meaningful": True},
                ],
                "next_session": "Ask whether the lumber got bought.",
                "model": "claude-fable-5-2",  # a chat has no transcript: the model it states is recorded
            })
            wrap = text_of(r)
            print("wrap_up ->", wrap)
            wake = (TEST_DATA / "system" / "wake.md").read_text(encoding="utf-8")
            print("wake.md ->", wake)

            # Facts must come back word for word, with their tags.
            r = await session.call_tool("recall", {"query": "marigolds in the garden"})
            facts_out = text_of(r)
            print("recall (wrap_up fact) ->", facts_out)

            r = await session.call_tool("recall", {"query": "starting small with one raised bed"})
            kept = text_of(r)
            print("recall (Claude kept) ->", kept)

            r = await session.call_tool("passages", {"id": "ffffffff", "query": "garden plans"})
            passages_out = text_of(r)
            print("passages (unknown id) ->", passages_out)

            r = await session.call_tool("moments", {"query": "garden plans"})
            moms = text_of(r)
            print("moments ->", moms)

            # Going deeper: a recall line's id opens that session; a fact's id opens the session it came from.
            moment_id = re.search(r"\[moment\] Planning a vegetable garden.*?\(id ([0-9a-f]{8})", facts_out).group(1)
            marigold_id = re.search(r"Claude suggested adding marigolds.*?id ([0-9a-f]{8})", facts_out).group(1)
            opened = text_of(await session.call_tool("moments", {"id": moment_id}))
            opened_by_fact = text_of(await session.call_tool("moments", {"id": marigold_id}))
            opened_bad = text_of(await session.call_tool("moments", {"id": "ffffffff"}))
            print("moments (by id) ->", opened, "\n(by fact id) ->", opened_by_fact, "\n(bad id) ->", opened_bad)

            # Moments by date: no query lists newest first; filters narrow it.
            r = await session.call_tool("moments", {"since": "today", "source": "chat"})
            latest = text_of(r)
            print("moments (today, chat) ->", latest)
            r = await session.call_tool("moments", {"source": "code"})
            no_code = text_of(r)
            print("moments (code) ->", no_code)
            r = await session.call_tool("moments", {"since": "next tuesday"})
            bad_since = text_of(r)
            print("moments (bad since) ->", bad_since)

            # Open threads: wrap_up's open item became a thread; close it with `threads`.
            r = await session.call_tool("threads", {})
            open_list = text_of(r)
            print("threads ->", open_list)
            thread_id = re.search(r"Buy the raised-bed lumber.*?id ([0-9a-f]{8})", open_list).group(1)
            r = await session.call_tool("threads", {"done": [thread_id], "note": "bought"})
            closed = text_of(r)
            print("threads (done) ->", closed)

            # Notes in the store (ADR-001): create, read, edit with the rev read, a stale rev refused,
            # history and restore, find, and recall showing the note.
            note_path = "garden/start-here.md"
            r = await session.call_tool("notes_edit", {"path": note_path, "reason": "first start-here note",
                                                       "body": "# Garden\n\n## Pick up here\n\nOrder the raised-bed lumber.\n"})
            note_made = text_of(r)
            r = await session.call_tool("notes_read", {"path": note_path})
            note_read = text_of(r)
            r = await session.call_tool("notes_edit", {"path": note_path, "old": "Order the raised-bed lumber.",
                                                       "new": "Build the raised bed this weekend.", "rev": 1,
                                                       "reason": "lumber bought"})
            note_edited = text_of(r)
            r = await session.call_tool("notes_edit", {"path": note_path, "old": "Build", "new": "Paint", "rev": 1})
            note_stale = text_of(r)
            r = await session.call_tool("notes_history", {"path": note_path, "restore_rev": 1, "rev": 2})
            note_restored = text_of(r)
            r = await session.call_tool("notes_history", {"path": note_path})
            note_hist = text_of(r)
            r = await session.call_tool("notes_read", {"path": "garden/"})
            note_list = text_of(r)
            r = await session.call_tool("notes_read", {"path": "../outside.md"})
            note_bad_path = text_of(r)
            r = await session.call_tool("recall", {"query": "raised-bed lumber order"})
            note_recall = text_of(r)
            print("notes ->", note_made, "|", note_edited, "|", note_stale, "|", note_restored)
            print("notes recall ->", note_recall)
            notes_ok = (note_made == f"Created {note_path} (note), rev 1."
                        and "rev 1, " in note_read and "To change it: notes_edit with rev=1." in note_read
                        and "5\tOrder the raised-bed lumber." in note_read
                        and note_edited == f"Edited {note_path}: rev 2 (1 replaced)."
                        and note_stale.startswith("Refused:") and "rev 2" in note_stale
                        and note_restored == f"Restored {note_path} to the text of rev 1: now rev 3."
                        and note_hist.startswith(f"{note_path}: rev 3, 3 revisions")
                        and "lumber bought" in note_hist and "restore" in note_hist
                        and note_list.startswith(f"{note_path} (note, written by Claude, rev 3")
                        and note_bad_path.startswith("Refused:")
                        and note_recall.startswith(f"[note] {note_path} > Pick up here"))
            print("notes:", "PASS" if notes_ok else "FAIL")

            # Correct a fact in conversation: take its id from recall, replace it.
            fact_id = re.search(r"Claude suggested adding marigolds.*?id ([0-9a-f]{8})", facts_out).group(1)
            r = await session.call_tool("remember", {"text": "Jack decided to plant marigolds along the garden edge.",
                                                     "who": "user", "status": "decided", "replaces": fact_id})
            replaced = text_of(r)
            print("remember (replaces) ->", replaced)
            r = await session.call_tool("recall", {"query": "marigolds in the garden"})
            after_replace = text_of(r)
            print("recall after replace ->", after_replace)
            r = await session.call_tool("remember", {"text": "Anything.", "replaces": fact_id})
            twice = text_of(r)
            print("replace again ->", twice)

            # A wrap-up from a Code session is filed under its project.
            # Claude Code writes the call to the session's transcript before the tool runs.
            live = LIVE / "C--dev-porch" / "s-porch.jsonl"
            live.parent.mkdir(parents=True, exist_ok=True)
            live.write_text(json.dumps({
                "type": "assistant", "sessionId": "s-porch", "cwd": "C:\\dev\\porch", "timestamp": "2026-11-21T17:00:00Z",
                "message": {"model": "claude-opus-5-5",
                            "content": [{"type": "tool_use", "name": "mcp__memory-layer__wrap_up", "id": "w1",
                                         "input": {"title": "Porch map fixes"}}]}}) + "\n", encoding="utf-8")
            # A stated model loses to the transcript's.
            r = await session.call_tool("wrap_up", {"title": "Porch map fixes", "model": "claude-fable-5-2",
                                                    "summary": "Jack and Claude made the Porch map lighter."})
            code_wrap = text_of(r)
            print("wrap_up (code) ->", code_wrap)
            r = await session.call_tool("moments", {"project": "porch"})
            by_project = text_of(r)
            print("moments (project porch) ->", by_project)
            r = await session.call_tool("moments", {"source": "chat"})
            chat_only = text_of(r)

            # The race: the call reaches the transcript only after the lookup
            # gave up. The reply says so, and the background re-check relabels the moment once it's there.
            r = await session.call_tool("wrap_up", {"title": "Late porch call", "summary": "Jack and Claude raced the disk."})
            late_wrap = text_of(r)
            print("wrap_up (late) ->", late_wrap)
            late = LIVE / "C--dev-porch" / "s-late.jsonl"
            late.write_text(json.dumps({
                "type": "assistant", "sessionId": "s-late", "cwd": "C:\\dev\\porch", "timestamp": "2026-11-21T17:05:00Z",
                "message": {"model": "claude-opus-5-5",
                            "content": [{"type": "tool_use", "name": "mcp__memory-layer__wrap_up", "id": "w2",
                                         "input": {"title": "Late porch call"}}]}}) + "\n", encoding="utf-8")
            # With the PreToolUse hook's note there, no transcript is needed at all.
            (TEST_DATA / "system" / "handoff").mkdir(exist_ok=True)
            (TEST_DATA / "system" / "handoff" / "wrap_up-toolu_9.json").write_text(json.dumps({
                "at": "2026-11-21T17:10:00", "tool": "wrap_up", "key": "Hooked porch", "session_id": "s-hooked",
                "project": "C--dev-porch", "cwd": "C:\\dev\\porch", "model": "claude-opus-5-5"}), encoding="utf-8")
            # Push labels: the hook pushed two memories into s-hooked; the
            # wrap-up labels one by its short id, plus one id that matches nothing.
            con = sqlite3.connect(TEST_DATA / "memory" / "store.db")
            pushed_ids = [i for (i,) in con.execute("SELECT id FROM memories ORDER BY created LIMIT 2")]
            con.close()
            (TEST_DATA / "system" / "pushes.jsonl").write_text(json.dumps(
                {"at": "2026-11-21T17:09:00", "mode": "on", "session_id": "s-hooked", "would_push": pushed_ids})
                + "\n", encoding="utf-8")
            r = await session.call_tool("wrap_up", {"title": "Hooked  porch", "summary": "Jack and Claude skipped the race.",
                                                    "push_labels": [
                                                        {"id": pushed_ids[0][:8], "used": True, "fit": "Fits"},
                                                        {"id": "zzzzzzzz", "used": False, "fit": "no"}]})
            hooked_wrap = text_of(r)
            print("wrap_up (hooked) ->", hooked_wrap)
            leftover = list((TEST_DATA / "system" / "handoff").glob("*.json"))
            labels = [json.loads(x) for x in (TEST_DATA / "system" / "push_labels.jsonl").read_text(encoding="utf-8").splitlines()][:1]
            print("push_labels.jsonl ->", labels)
            await asyncio.sleep(6)
            log = [json.loads(x) for x in (TEST_DATA / "system" / "wrapups.jsonl").read_text(encoding="utf-8").splitlines()]
            print("wrapups.jsonl ->", log)
            con = sqlite3.connect(TEST_DATA / "memory" / "store.db")
            late_row = con.execute("SELECT details, model, model_from FROM memories WHERE title='Late porch call'").fetchone()
            late_details = json.loads(late_row[0])
            print("late moment ->", late_row)
            writers = dict(con.execute(
                "SELECT title, model || '/' || model_from FROM memories WHERE kind='moment'").fetchall())
            fact_writers = {t for (t,) in con.execute(
                "SELECT model || '/' || model_from FROM memories WHERE kind='fact' AND origin='wrap_up'")}
            con.close()
            print("writers ->", writers, fact_writers)
            con = sqlite3.connect(TEST_DATA / "memory" / "store.db")
            push_used = con.execute("SELECT memory_id FROM uses WHERE how='push_used'").fetchall()
            opens = con.execute("SELECT substr(memory_id, 1, 8), query FROM uses WHERE how='open'").fetchall()
            plant_id = con.execute("SELECT id FROM memories WHERE text LIKE 'Jack decided to plant marigolds%'").fetchone()[0]
            con.close()

            # recall marks a memory pushed into the same session in the last 30 minutes (Build C point 5):
            # one short line, and its slot goes to the next hit. The session comes from the hook's note.
            with open(TEST_DATA / "system" / "pushes.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "mode": "on", "session_id": "s-rec",
                                    "would_push": [plant_id]}) + "\n")
            (TEST_DATA / "system" / "handoff" / "recall-toolu_r.json").write_text(json.dumps({
                "at": "2026-11-28T13:00:00", "tool": "recall", "key": "marigolds in the garden",
                "session_id": "s-rec"}), encoding="utf-8")
            r = await session.call_tool("recall", {"query": "marigolds  in the garden", "limit": 1})
            marked = text_of(r)
            print("recall (just pushed) ->", marked)
            r = await session.call_tool("recall", {"query": "marigolds in the garden", "limit": 1})
            unmarked = text_of(r)  # no note: another client, or the hook not registered
            notes = {"agent": {"session_id": "s-rec", "agent_id": "a1"},  # a subagent: the push isn't in its context
                     "compacted": {"session_id": "s-rec", "compacted": time.strftime("%Y-%m-%dT%H:%M:%S")}}
            not_marked = {}
            for name, extra in notes.items():
                (TEST_DATA / "system" / "handoff" / f"recall-toolu_{name}.json").write_text(json.dumps({
                    "at": "2026-11-28T13:00:00", "tool": "recall", "key": "marigolds in the garden", **extra}),
                    encoding="utf-8")
                r = await session.call_tool("recall", {"query": "marigolds in the garden", "limit": 1})
                not_marked[name] = text_of(r)
            rec_left = list((TEST_DATA / "system" / "handoff").glob("recall-*.json"))

            # The review queue: proposals made in-process, as the finder will,
            # then listed, approved and rejected over MCP.
            r = await session.call_tool("review", {})
            no_reviews = text_of(r)
            os.environ["MEMORY_LAYER_DATA"] = str(TEST_DATA)  # before importing memory_layer
            sys.path.insert(0, str(ROOT))
            from memory_layer import memory as mem
            mcon = mem.connect()
            ids = dict(mcon.execute("SELECT title, id FROM memories WHERE kind='moment'").fetchall())
            merge_id, _ = mem.propose(mcon, "merge", {"keep": ids["Hooked  porch"], "drop": ids["Late porch call"]},
                                      reason="Two porch sessions recorded twice.", source="test")
            fact_id = mcon.execute("SELECT id FROM memories WHERE kind='fact' AND superseded_by IS NULL "
                                   "ORDER BY created LIMIT 1").fetchone()[0]
            other_id, _ = mem.propose(mcon, "contradiction", {"old": fact_id, "text": "A test correction."},
                                      reason="Test.", source="test")
            mem.write_wake(mcon)
            wake_with = (TEST_DATA / "system" / "wake.md").read_text(encoding="utf-8")
            r = await session.call_tool("review", {})
            listed = text_of(r)
            print("review ->", listed)
            r = await session.call_tool("review", {"approve": [merge_id[:8]], "reject": [other_id[:8], "nothere1"],
                                                   "note": "checked"})
            decided = text_of(r)
            print("review (decide) ->", decided)

            # Thread closures: wrap_up lists open threads close to the session, never
            # one it just opened; the session closes what it finished with `threads`.
            r = await session.call_tool("wrap_up", {"title": "Shed plans", "summary": "Jack planned to repaint "
                                                    "the garden shed door green.", "open_items": ["Repaint the garden shed door green"]})
            shed_open = text_of(r)
            print("wrap_up (opens shed thread) ->", shed_open)
            r = await session.call_tool("wrap_up", {"title": "Shed door repainted", "summary": "Jack repainted the "
                                                    "garden shed door green this afternoon, two coats."})
            shed_near = text_of(r)
            print("wrap_up (near threads) ->", shed_near)

            # Contradictions: a new fact lists live facts close to it, and a wrap-up's
            # decisions list decided facts close to them; the session replaces what it made wrong.
            r = await session.call_tool("remember", {"text": "Jack decided the bike shed roof will be painted blue.",
                                                     "who": "user", "status": "decided"})
            blue = text_of(r)
            blue_id = mcon.execute("SELECT id FROM memories WHERE text LIKE '%roof will be painted blue%'").fetchone()[0]
            red_text = "Jack changed his mind: the bike shed roof will be painted red, not blue."
            r = await session.call_tool("remember", {"text": red_text, "who": "user", "status": "decided"})
            red = text_of(r)
            print("remember (near facts) ->", red)
            r = await session.call_tool("remember", {"text": red_text, "who": "user", "status": "decided",
                                                     "replaces": blue_id[:8]})
            red_replaced = text_of(r)
            print("remember (replaces the near one) ->", red_replaced)
            red_rows = mcon.execute("SELECT count(*) FROM memories WHERE text=?", (red_text,)).fetchone()[0]
            blue_gone = mcon.execute("SELECT superseded_by IS NOT NULL FROM memories WHERE id=?", (blue_id,)).fetchone()[0]
            r = await session.call_tool("wrap_up", {"title": "Roof colour again", "summary": "Jack went back to blue.",
                                                    "decisions": ["The bike shed roof gets painted blue after all."]})
            roof_wrap = text_of(r)
            print("wrap_up (near decisions) ->", roof_wrap)
            wake_after = (TEST_DATA / "system" / "wake.md").read_text(encoding="utf-8")
            merged = mcon.execute("SELECT superseded_by FROM memories WHERE id=?", (ids["Late porch call"],)).fetchone()[0]
            dup_link = mcon.execute("SELECT kind FROM links WHERE a=? AND b=?",
                                    (ids["Hooked  porch"], ids["Late porch call"])).fetchone()
            statuses = dict(mcon.execute("SELECT id, status || '/' || coalesce(note, '') FROM review").fetchall())
            # Last, as it rewrites the session's moment: the same session wraps up again and labels the same push: it is not counted a second time.
            (TEST_DATA / "system" / "handoff" / "wrap_up-toolu_10.json").write_text(json.dumps({
                "at": "2026-11-21T17:20:00", "tool": "wrap_up", "key": "Hooked porch again", "session_id": "s-hooked",
                "project": "C--dev-porch", "cwd": "C:\\dev\\porch", "model": "claude-opus-5-5"}), encoding="utf-8")
            r = await session.call_tool("wrap_up", {"title": "Hooked porch again", "summary": "Jack and Claude kept going.",
                                                    "push_labels": [{"id": pushed_ids[0][:8], "used": True, "fit": "fits"}]})
            hooked_again = text_of(r)
            print("wrap_up (hooked, again) ->", hooked_again)
            push_used_after = mcon.execute("SELECT count(*) FROM uses WHERE how='push_used'").fetchone()[0]
            mcon.close()

    shutil.rmtree(TEST_DATA, ignore_errors=True)
    ok = (tools == ["moments", "notes_edit", "notes_history", "notes_read", "passages", "recall",
                   "remember", "review", "settings", "threads", "wrap_up"]
          and notes_ok
          and passages_out.startswith("No memory has id ffffffff")
          and "Threads:\n- opened: Buy the raised-bed lumber" in wrap
          and wrap.endswith("Wake note updated.")
          and "Ask whether the lumber got bought." in wake and "- Buy the raised-bed lumber (id " in wake
          and open_list.startswith("Open threads:\n- Buy the raised-bed lumber")
          and closed.startswith("Closed (done): Buy the raised-bed lumber") and closed.endswith("No open threads.")
          and "pomegranate" in out.lower()
          and again.startswith("Already known") and "strengthened" in again
          and jog == "No cold memories."
          and "Claude suggested adding marigolds; Jack has not decided.  (claude, suggested" in facts_out
          and "[moment] Planning a vegetable garden" in facts_out
          and "garden" in moms.lower() and "drip" in moms.lower()
          and "A memory line not enough? Open it by its id" in facts_out and moms.endswith("has the exact words.")
          and opened.startswith("## Planning a vegetable garden") and f"id {moment_id}" in opened
          and opened.endswith("has the exact words.") and opened_by_fact == opened
          and opened_bad.startswith("No memory has id ffffffff")
          and opens == [(moment_id, moment_id), (moment_id, marigold_id)]  # each open counts as a use
          and latest.startswith("## Planning a vegetable garden") and ", chat, written by fable-5-2, id " in latest
          and no_code == "No sessions match those filters."
          and bad_since.startswith("Couldn't read since=")
          and replaced.startswith("Replaced: Claude suggested adding marigolds")
          and "Jack decided to plant marigolds" in after_replace
          and "Claude suggested adding marigolds" not in after_replace
          and twice.startswith("Not saved: That fact was already replaced")
          and "Kept by Claude:" in wrap and "(meaningful)" in wrap
          and "(claude, stated, meaningful" in kept
          and "Filed under C--dev-porch." in code_wrap and "Filed" not in wrap
          and by_project.startswith("## Porch map fixes") and "code" in by_project.split("\n")[0]
          and "Porch map fixes" not in chat_only
          # Which model wrote it: transcript beats a stated model; a chat keeps its stated one.
          and "Filed under C--dev-porch. Written by claude-opus-5-5." in code_wrap
          and "written by opus-5-5" in by_project.split("\n")[0]
          and writers.get("Porch map fixes") == "claude-opus-5-5/transcript"
          and writers.get("Planning a vegetable garden") == "claude-fable-5-2/stated"
          and fact_writers == {"claude-fable-5-2/stated"} and "by fable-5-2" in facts_out
          # The lookup race: retried, said so, re-checked in the background, every lookup logged.
          and "No Code transcript found after" in late_wrap and "background" in late_wrap
          and late_details.get("source") == "code" and late_details.get("project") == "C--dev-porch"
          and late_details.get("code_session") == "s-late" and late_details.get("relabeled") == "recheck"
          and late_row[1:] == ("claude-opus-5-5", "transcript")
          and [(e["event"], e["found"]) for e in log if e["title"] == "Porch map fixes"] == [("lookup", True)]
          and [(e["event"], e["found"]) for e in log if e["title"] == "Late porch call"]
              == [("lookup", False), ("recheck", True)]
          and "Filed under C--dev-porch. Written by claude-opus-5-5." in hooked_wrap
          and [(e["event"], e["via"]) for e in log if e["title"] == "Hooked  porch"] == [("lookup", "hook")]
          and leftover == []
          # Skills redesign: short instructions that point to the skills; push labels saved and checked.
          and len(instructions) < 1500 and "`memory-wrap-up`" in instructions
          and f"Push labels: 1 saved, 1 used push(es) counted as uses. Not saved: zzzzzzzz: no memory with that id. Pushed here but not labelled: "
              f"{pushed_ids[1][:8]}." in hooked_wrap
          and [(e["memory_id"], e["used"], e["fit"], e["pushed_here"], e["code_session"]) for e in labels]
              == [(pushed_ids[0], True, "fits", True, "s-hooked")]
          and push_used == [(pushed_ids[0],)]
          and "Push labels: 1 saved." in hooked_again and push_used_after == 1
          # recall and a just-pushed memory: one short line, the slot goes to the next hit.
          and f"- already in context (pushed with the user's message): Jack decided to plant marigolds" in marked
          and f"(id {plant_id[:8]}, score" in marked
          and len([ln for ln in marked.splitlines() if ln.startswith("- ") and not ln.startswith("- already in context")]) == 1
          and "already in context" not in unmarked and len([ln for ln in unmarked.splitlines() if ln.startswith("- ")]) == 1
          and "Jack decided to plant marigolds" in unmarked and rec_left == []
          and all("already in context" not in t and "Jack decided to plant marigolds" in t for t in not_marked.values())
          # Proposals left from before: listed and decided over MCP; the wake note never lists them.
          and "`memory-review`" in instructions
          and "Open proposals" not in no_reviews and "Changes in the last 7 days" in no_reviews
          and "proposal" not in wake_with and "proposal" not in wake_after
          and listed.startswith("Open proposals, from before changes were applied at once (2):")
          and "Would: keep moment \"Hooked  porch\"" in listed
          and "Would: replace fact" in listed
          and "Merged: kept moment \"Hooked  porch\"" in decided and "Rejected: replace fact" in decided
          and "Not decided: No proposal has id nothere1." in decided and "Open proposals" not in decided
          and merged == ids["Hooked  porch"] and tuple(dup_link) == ("duplicate",)
          and statuses == {merge_id: "approved/checked", other_id: "rejected/checked"}
          and "close to this session" not in shed_open
          and "Open threads close to this session" in shed_near
          and re.search(r"- Repaint the garden shed door green  \(opened [0-9-]+, id [0-9a-f]{8}\)", shed_near)
          and shed_near.endswith("Wake note updated.")
          and "close to:" not in blue
          and re.search(r"close to: Jack decided the bike shed roof will be painted blue\.  \(decided, [0-9-]+, id "
                        + blue_id[:8] + r"\)", red) and "replaces=<the old id>" in red
          and red_replaced.startswith("Replaced: Jack decided the bike shed roof will be painted blue")
          and "already said this" in red_replaced and red_rows == 1 and blue_gone == 1
          and "Decisions close to earlier decided facts:\n- The bike shed roof gets painted blue after all.\n"
              "  close to: Jack changed his mind" in roof_wrap and "replaces=<the old id>" in roof_wrap
          and "painted blue.  (decided" not in roof_wrap)
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
