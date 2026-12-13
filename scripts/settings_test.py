"""settings.toml test (docs/settings.md, "2. The file and the loader").

  1. No file: every setting at the code's default, no problems, prompts say "the user" and never "call ... by name".
  2. A good file: its values reach config (a float given as an int too), the name fills the prompts, the
     remember tool's description and the labels.
  3. An environment variable wins over the file.
  4. An unknown key, a wrong type, a value not allowed, an empty string, a non-table: each is a problem, its
     default used, the rest of the file still read; the wake note shows the problems first.
  5. A file that isn't TOML: one problem, every default, nothing raises (the hooks import config).
  6. The writer (step 3): no file starts from the template; a key's line replaced, a template line given its
     value, a missing section added, quotes kept, unset; bad values, unknown keys and fixed keys refused with
     the file unchanged. A change through memory.change_setting is listed in `changes` and undone, once; one
     changed again since isn't. The `settings` tool lists and changes. The night line's Claude usage.
  7. claude: the setting, else PATH, else ~/.local/bin/claude (Claude Code's own installer), else none.
Each case runs in its own process (settings are read once per process), in a throwaway data folder.
No Ollama, no Claude calls.
Run: ~/.local/share/memory-layer/venv/bin/python scripts/settings_test.py
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DATA = Path(tempfile.gettempdir()) / "memory-layer-tests" / "settings-test"

# Runs inside each child: prints what the parent checks.
PROBE = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
from memory_layer import config, settings, summarize, still_true, push_hook, wake_hook, server, notes
print(json.dumps({
    "THINKER": config.THINKER, "CLAUDE_MODEL": config.CLAUDE_MODEL, "PUSH_MAX": config.PUSH_MAX,
    "PUSH_MODE": config.PUSH_MODE, "FEEDBACK": config.FEEDBACK,
    "PUSH_MIN": [push_hook.PUSH_MIN_SCORE, push_hook.PUSH_MIN_SCORE_MOMENT], "SERVICE_PORT": config.SERVICE_PORT, "HALF_LIFE": config.HALF_LIFE,
    "COLD_BELOW": config.COLD_BELOW, "WAKE_HOME_PROJECT": config.WAKE_HOME_PROJECT, "USER_NAME": config.USER_NAME,
    "problems": settings.problems(),
    "conversation": summarize.SYSTEM_CONVERSATION, "standard": summarize.SYSTEM, "facts": summarize.facts_prompt("garden", True),
    "still_true": still_true.SYSTEM, "push": push_hook.PUSH_HEADER,
    "tools": "\n".join(t.description or "" for t in __import__("asyncio").run(server.server.list_tools())),
    "label": notes.label({"kind": "note", "trust": "confirmed", "rev": 1, "updated": "2026-12-05", "as_of": None,
                          "pace": None}),
    "wake": wake_hook.fit("RULES", lambda compact: "NOTE")[0],
    "who": [__import__("memory_layer.memory").memory._clean(v, ("user", "claude", "both")) for v in (" Alex", "user", "sam")],
}))
"""

# Every text that names the user, as the probe returns them.
PROMPTS = ("conversation", "standard", "facts", "still_true", "push", "tools")
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))


def run(case: str, toml: str | None, env: dict | None = None, probe: str = PROBE) -> dict:
    data = TEST_DATA / case
    shutil.rmtree(data, ignore_errors=True)
    data.mkdir(parents=True)
    if toml is not None:
        (data / "settings.toml").write_text(toml, encoding="utf-8")
    e = {k: v for k, v in os.environ.items() if not k.startswith("MEMORY_LAYER_") and k != "OLLAMA_HOST_URL"}
    e.update(MEMORY_LAYER_DATA=str(data), **(env or {}))
    p = subprocess.run([sys.executable, "-c", probe, str(ROOT)], env=e, capture_output=True, text=True)
    if p.returncode:
        print(p.stderr)
        raise SystemExit(f"FAIL {case}: the probe crashed")
    return json.loads(p.stdout)


def no_template_left(r):
    return not any("{user" in r[k] or "{call_by_name}" in r[k] for k in PROMPTS)


# 1. No file
r = run("none", None)
check("no file: defaults", r["THINKER"] == "claude" and r["CLAUDE_MODEL"] == "sonnet" and r["PUSH_MAX"] == 3
      and r["SERVICE_PORT"] == 8730 and r["HALF_LIFE"] == {"detail": 15.0, "normal": 30.0, "key": 90.0}
      and r["WAKE_HOME_PROJECT"] == "memory-layer", str(r)[:300])
check("no file: no problems", r["problems"] == [], str(r["problems"]))
check("no file: cut-offs 0.65/0.71, feedback off, pushes arrive quietly", r["PUSH_MIN"] == [0.65, 0.71]
      and r["FEEDBACK"] is False and "one short line" not in r["push"] and "push_labels" not in r["push"]
      and r["push"].endswith("`recall` and `moments` have more."), r["push"])
check("no file: prompts say 'the user'", "conversations with the user." in r["conversation"]
      and "by name" not in r["conversation"] and "the user's future self" in r["standard"], r["conversation"][:200])
check("no file: every placeholder filled", no_template_left(r))
check("no file: the wake note has no problem lines", r["wake"].split("\n\n")[1] == "RULES", r["wake"][:400])

# 2. A good file
GOOD = """
[user]
name = "Alex"
[thinker]
claude_model = "haiku"
[push]
max = 5
mode = "shadow"
min_score = 0.8
min_score_moment = 0.9
[feedback]
mode = "on"
[fading]
half_life_key = 60
cold_below = 0.1
[wake]
home_project = "my-memory"
"""
r = run("good", GOOD)
check("good file: values reach config", r["CLAUDE_MODEL"] == "haiku" and r["PUSH_MAX"] == 5
      and r["PUSH_MODE"] == "shadow" and r["HALF_LIFE"]["key"] == 60.0 and r["COLD_BELOW"] == 0.1
      and r["WAKE_HOME_PROJECT"] == "my-memory", str(r)[:300])
check("good file: cut-offs and feedback mode reach the push", r["PUSH_MIN"] == [0.8, 0.9] and r["FEEDBACK"]
      and "label each push by its id" in r["push"], r["push"])
check("good file: an int for a float becomes a float", isinstance(r["HALF_LIFE"]["key"], float))
check("good file: no problems", r["problems"] == [], str(r["problems"]))
check("good file: the name fills the prompts", "call Alex by name" in r["conversation"]
      and "Alex's future self" in r["standard"] and '"Alex decided ..."' in r["facts"]
      and "your work with\nAlex" in r["still_true"] and "tell Alex in one short line" in r["push"], r["still_true"][:300])
check("good file: tool description and labels", '"Alex prefers uv' in r["tools"]
      and "confirmed by Alex" in r["label"], r["label"])
check("good file: no placeholder left, `who` is user (the name)", no_template_left(r)
      and '"who" user (Alex)' in r["facts"])
check("good file: the name given as who is stored as user", r["who"] == ["user", "user", None], str(r["who"]))
r = run("possessive", '[user]\nname = "James"\n')
check("a name ending in s: James'", "James' future self" in r["standard"], r["standard"][:200])

# 3. The environment wins
r = run("env", GOOD, {"MEMORY_LAYER_CLAUDE_MODEL": "opus", "MEMORY_LAYER_PORT": "9999"})
check("env wins over the file, a number as a number", r["CLAUDE_MODEL"] == "opus" and r["SERVICE_PORT"] == 9999
      and r["problems"] == [], str(r)[:200])
r = run("bad env", GOOD, {"MEMORY_LAYER_PUSH": "onn", "MEMORY_LAYER_PORT": "x", "MEMORY_LAYER_THINKER": ""})
check("a bad env value: reported, the file's or the default used; an empty one unset",
      r["PUSH_MODE"] == "shadow" and r["SERVICE_PORT"] == 8730 and r["THINKER"] == "claude"
      and len(r["problems"]) == 2 and "MEMORY_LAYER_PUSH (`push.mode`) is 'onn'" in " ".join(r["problems"]),
      str(r["problems"]))

# The template lists every setting, each with SCHEMA's default
import tomllib  # noqa: E402
sys.path.insert(0, str(ROOT))
from memory_layer.settings import SCHEMA  # noqa: E402
template, section, seen = (ROOT / "templates" / "settings.toml").read_text(encoding="utf-8"), "", {}
for line in template.splitlines():
    if line.startswith("["):
        section = line.strip("[]")
    elif line.startswith("# ") and " = " in line and line[2:].split(" = ")[0].isidentifier():
        key = line[2:].split(" = ")[0]
        seen[f"{section}.{key}"] = tomllib.loads(line[2:])[key]
wrong = [k for k, s in SCHEMA.items() if k not in seen or (s.default is not None and seen[k] != s.default)]
check("the template lists every setting with its default", not wrong and set(seen) <= set(SCHEMA),
      f"{wrong} {set(seen) - set(SCHEMA)}")

# 4. Problems
BAD = """
oops = 3
[user]
name = "  "
[thinker]
backend = "gpt"
claude_model = "haiku"
[push]
max = "five"
maxx = 4
[fading]
half_life_key = true
"""
r = run("bad", BAD)
p = " | ".join(r["problems"])
check("bad file: each problem reported", len(r["problems"]) == 6 and "`user.name` is empty" in p
      and "`thinker.backend` is 'gpt'" in p and "`push.max` should be a whole number" in p
      and "unknown setting `push.maxx`" in p and "`fading.half_life_key` should be a number" in p
      and "`oops` isn't a [section]" in p, p)
check("bad file: defaults for the bad ones, the good one read", r["THINKER"] == "claude" and r["PUSH_MAX"] == 3
      and r["HALF_LIFE"]["key"] == 90.0 and r["USER_NAME"] == "the user" and r["CLAUDE_MODEL"] == "haiku", str(r)[:300])
check("bad file: the wake note shows the problems before the rules",
      r["wake"].split("\n\n")[1].startswith("settings.toml:") and "RULES" in r["wake"], r["wake"][:500])

r = run("ranges", "[push]\nmax = -1\n[fading]\nhalf_life_detail = 0\ncold_below = 0.5\n[service]\nport = 70000\n")
p = " | ".join(r["problems"])
check("out of range: reported, default used, in-range kept", len(r["problems"]) == 3 and r["PUSH_MAX"] == 3
      and r["HALF_LIFE"]["detail"] == 15.0 and r["SERVICE_PORT"] == 8730 and r["COLD_BELOW"] == 0.5
      and "`push.max` is -1; it must be from 0 to 20" in p and "`fading.half_life_detail` is 0.0; it must be at least 0.1" not in p
      and "`fading.half_life_detail` is 0; it must be at least 0.1" in p, p)

# 5. Not TOML
r = run("broken", "[user\nname = ")
check("broken file: one problem, every default", len(r["problems"]) == 1 and "can't be read" in r["problems"][0]
      and r["THINKER"] == "claude" and r["USER_NAME"] == "the user", str(r["problems"]))

# 6. The writer, change and undo, the tool, the night line
WRITE_PROBE = r"""
import asyncio, json, sys, tomllib
sys.path.insert(0, sys.argv[1])
from memory_layer import data_root, memory, server, settings, thinker
path, out = data_root.settings(), {}
read = lambda: path.read_text(encoding="utf-8")
active = lambda key: [l for l in read().splitlines() if l.split("=")[0].strip() == key]

out["template"] = [settings.write("push.max", 5), "# memory-layer's settings" in read(), active("max"),
                   settings.get("push.max"), settings.source("push.max")]
settings.write("push.max", 7)
out["replaced"] = active("max")
path.write_text(read().replace("[capture]", "[capturex]"), encoding="utf-8")
settings.write("capture.stretch_gap", 45)
out["section_added"] = [tomllib.loads(read())["capture"], read().rstrip().endswith("stretch_gap = 45")]
path.write_text(read().replace("[capturex]", "[capture]").replace("\n[capture]\nstretch_gap = 45", ""), encoding="utf-8")
settings.write("user.name", 'Al "the" Ex')
out["quotes"] = settings.get("user.name")
out["unset"] = [settings.write("push.max", None), active("max"), "# max = 3" in read(), settings.get("push.max")]
con = memory.connect()
before, refused = read(), []
for k, v in (("push.max", "abc"), ("push.max", "99"), ("push.maxx", "1"), ("embeddings.model", "x"), ("push.mode", "loud"),
             ("embeddings.ollama_url", "http://elsewhere:11434"), ("thinker.claude_exe", "/tmp/x")):
    try:
        memory.change_setting(con, k, v)
    except ValueError as e:
        refused.append(str(e))
out["refused"], out["unchanged"] = refused, read() == before

path.write_text(read().replace("[wake]", "[ wake ]  # mine"), encoding="utf-8")
settings.write("wake.rules_note", "rules.md")
out["header_comment"] = [read().count("wake ]"), read().count("[wake]"), settings.in_file("wake.rules_note")]
path.write_text(read().replace("# max = 3", "max = \"abc\""), encoding="utf-8")
cid0, _ = memory.change_setting(con, "push.max", "4")
out["bad_back"] = [memory.undo_change(con, cid0).startswith("Undone"), settings.in_file("push.max")]
settings.write("push.max", None)
cid, what = memory.change_setting(con, "push.max", "4", why="test")
c = memory.recent_changes(con)[0]
out["logged"] = [what, c["action"], c["review_id"], settings.in_file("push.max")]
out["undo"] = [memory.undo_change(con, cid[:8]), settings.in_file("push.max")]
try:
    memory.undo_change(con, cid)
except ValueError as e:
    out["undo_twice"] = str(e)
cid2, _ = memory.change_setting(con, "push.max", "6")
settings.write("push.max", 8)  # changed again, not through the change
try:
    memory.undo_change(con, cid2)
except ValueError as e:
    out["changed_since"] = [str(e), settings.in_file("push.max"), memory.resolve_change(con, cid2)["undone"]]
n = con.execute("SELECT count(*) FROM changes").fetchone()[0]
try:
    memory.change_setting(con, "push.max", "abc")
except ValueError:
    pass
out["refused_unlogged"] = con.execute("SELECT count(*) FROM changes").fetchone()[0] == n
out["listing"] = asyncio.run(server.settings())
out["tool"] = asyncio.run(server.settings(key="push.max", value="2", note="tool test"))
out["tool_bad"] = asyncio.run(server.settings(key="service.port", value="9000"))
out["review"] = asyncio.run(server.review())
thinker.CALL_LOG.parent.mkdir(parents=True, exist_ok=True)
thinker.CALL_LOG.write_text("\n".join(json.dumps(r) for r in [
    {"at": "2026-12-04 02:00:00", "backend": "claude", "input_tokens": 9, "output_tokens": 9},
    {"at": "2026-12-04 10:00:00", "backend": "claude", "input_tokens": 2, "cache_read_tokens": 1000,
     "cache_write_tokens": 500, "output_tokens": 300},
    {"at": "2026-12-04 11:00:00", "backend": "local", "output_tokens": 50},
    {"at": "2026-12-05 02:59:00", "backend": "claude", "cache_write_tokens": 1500, "output_tokens": 1200}]) + "\n")
u = thinker.usage("2026-12-04T03:00:00", "2026-12-05T03:00:00")
out["usage"] = [u, memory.night_line({"claude": u}), memory.night_line({"claude": thinker.usage("2026-12-06", "2026-12-07")})]
print(json.dumps(out))
"""
r = run("writer", None, probe=WRITE_PROBE)
check("writer: no file starts from the template, the value under its template line",
      r["template"] == [None, True, ["max = 5"], 5, "settings.toml"], str(r["template"]))
check("writer: the key's line replaced, not added again", r["replaced"] == ["max = 7"], str(r["replaced"]))
check("writer: a missing section is added", r["section_added"] == [{"stretch_gap": 45}, True], str(r["section_added"]))
check("writer: quotes kept", r["quotes"] == 'Al "the" Ex', r["quotes"])
check("writer: unset takes the line out, the template line stays, the default applies",
      r["unset"] == [7, [], True, 3], str(r["unset"]))
f = " | ".join(r["refused"])
check("change: bad values, unknown keys and the fixed keys refused, file unchanged",
      len(r["refused"]) == 7 and r["unchanged"] and "every message's text" in f and "the program the night runs" in f and "should be a whole number" in f and "from 0 to 20" in f
      and "isn't a setting" in f and "re-embedding" in f and "it can be on, shadow, off" in f, f)
check("writer: a header with spaces and a comment is found, not added again", r["header_comment"] == [1, 0, "rules.md"],
      str(r["header_comment"]))
check("undo: puts back even a value the loader refuses (what the file had)", r["bad_back"] == [True, "abc"],
      str(r["bad_back"]))
check("change: logged as a setting change, no proposal", r["logged"] == ["push.max: its default → 4", "setting", "", 4],
      str(r["logged"]))
check("undo: the file goes back", r["undo"][0].startswith("Undone: push.max") and r["undo"][1] is None, str(r["undo"]))
check("undo: only once", "already undone" in r.get("undo_twice", ""), r.get("undo_twice", ""))
check("undo: refused when changed again since, file and change left alone",
      r.get("changed_since", [""])[0].endswith("change it with `settings`.") and r["changed_since"][1:] == [8, None],
      str(r.get("changed_since")))
check("change: a refused one leaves no row in changes", r["refused_unlogged"])
check("tool: lists values, sources and what each does", "- push.max = 8  (settings.toml): At most this many per message."
      in r["listing"] and "- embeddings.model = 'qwen3-embedding:0.6b'  (default; not changed here)" in r["listing"]
      and "[capture]" in r["listing"], r["listing"][:600])
check("tool: changes, with the undo and the restart", r["tool"].startswith("Changed push.max: 8 → 2 (change ")
      and "restarts" in r["tool"], r["tool"])
check("tool: the installer's keys aren't changed", r["tool_bad"].startswith("Not changed: `service.port`"), r["tool_bad"])
check("review lists setting changes", "setting: push.max: 8 → 2" in r["review"] and "Changes in the last" in r["review"],
      r["review"][-600:])
check("usage: Claude calls in the window, cache counted as read, local left out",
      r["usage"][0] == {"calls": 2, "read": 3002, "written": 1500}, str(r["usage"][0]))
check("night line: the usage; nothing said when there were no calls (a local-model user)",
      r["usage"][1].endswith("Claude since the night before: 2 calls, 3k tokens read, 2k written.")
      and "Claude" not in r["usage"][2], str(r["usage"][1:]))

# 7. claude found where Claude Code's own installer puts it, when PATH lacks it (as under systemd).
EXE_PROBE = "import sys; sys.path.insert(0, sys.argv[1]); from memory_layer import config; print(repr(config.CLAUDE_EXE))"
home, empty = TEST_DATA / "home", TEST_DATA / "empty-path"
empty.mkdir(parents=True, exist_ok=True)
exe = home / ".local/bin/claude"
for case, has_local, toml in (("exe-none", False, None), ("exe-local", True, None),
                              ("exe-setting", True, '[thinker]\nclaude_exe = "/opt/claude"\n')):
    shutil.rmtree(home, ignore_errors=True)
    if has_local:
        exe.parent.mkdir(parents=True)
        exe.write_text("#!/bin/sh\n")
        exe.chmod(0o755)
    data = TEST_DATA / case
    shutil.rmtree(data, ignore_errors=True)
    data.mkdir(parents=True)
    if toml:
        (data / "settings.toml").write_text(toml)
    e = {k: v for k, v in os.environ.items() if not k.startswith("MEMORY_LAYER_") and k != "CLAUDE_EXE"}
    e.update(MEMORY_LAYER_DATA=str(data), HOME=str(home), PATH=str(empty))
    out = subprocess.run([sys.executable, "-c", EXE_PROBE, str(ROOT)], env=e, capture_output=True, text=True)
    want = {"exe-none": "None", "exe-local": repr(str(exe)), "exe-setting": "'/opt/claude'"}[case]
    check(f"claude_exe: {case}", out.stdout.strip() == want, out.stdout + out.stderr[-300:])

shutil.rmtree(TEST_DATA, ignore_errors=True)
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
