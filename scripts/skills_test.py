"""Skill health: the skills in skills/ still match the tools and files they talk about.

Nothing else stops a skill drifting from the code: a tool argument renamed in server.py, a status
dropped from memory.py, a script moved, and the skill keeps telling Claude to use the old one.
Checks, read from the source (nothing imported, no Ollama, no data):
- each SKILL.md: frontmatter name = its folder, a one-line description of at most 1024 characters, the
  whole file under SKILL_BUDGET characters (every loaded skill costs context);
- a call in backticks, `threads(done=[id])` or `passages(id, query)`: a real tool with those arguments;
- an argument in backticks, `jog=true`: an argument of some tool;
- a repo path in backticks (`scripts/...`, `templates/...`, `docs/...`, `memory_layer/...`, `skills/...`): exists;
- memory-keep's status item = memory.py's STATUS, both ways;
- memory-wrap-up's field list (`- **name:**`) = wrap_up's arguments, both ways (bar WRAP_UP_TOOL_ONLY);
- every `memory-...` skill server.py names exists;
- and each check fails on a copy with drift put in (a probe is trusted once it catches something).
Touches no memory data; MEMORY_LAYER_DATA points at a temp folder all the same.
"""

import ast
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

os.environ["MEMORY_LAYER_DATA"] = str(Path(tempfile.mkdtemp(prefix="memory-layer-tests-")) / "data")

ROOT = Path(__file__).resolve().parent.parent
SKILL_BUDGET = 6000              # characters per SKILL.md; the largest was 5,220 when set
DESCRIPTION_MAX = 1024           # Claude Code's limit for a skill's description
REPO_DIRS = ("scripts/", "templates/", "docs/", "memory_layer/", "skills/")
WRAP_UP_TOOL_ONLY = {"keep"}     # wrap_up arguments the skill leaves to the tool's own description


def read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def tools(source: str) -> dict[str, set[str]]:
    """Each MCP tool in server.py (a function under @server.tool()) with its argument names."""
    found = {}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                "server.tool" in ast.unparse(d) for d in node.decorator_list):
            a = node.args
            found[node.name] = {x.arg for x in a.posonlyargs + a.args + a.kwonlyargs} - {"ctx", "self"}
    return found


def statuses(source: str) -> set[str]:
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "STATUS" for t in node.targets):
            return set(ast.literal_eval(node.value))
    return set()


def frontmatter(text: str) -> dict[str, str]:
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    return dict(re.findall(r"^(\w+):\s*(.*)$", m.group(1), re.M)) if m else {}


def check(root: Path, paths: Path = ROOT) -> tuple[int, list[str]]:
    """Every check on skills/ and memory_layer/ under root; repo paths are looked up under paths (the
    drift copy holds only those two folders). Returns how many checks ran and the failures."""
    ran, failures = 0, []

    def ok(cond: bool, what: str) -> None:
        nonlocal ran
        ran += 1
        if not cond:
            failures.append(what)

    server = read(root / "memory_layer" / "server.py")
    tool = tools(server)
    ok(len(tool) >= 10, f"server.py tools found: {sorted(tool)}")
    any_arg = set().union(*tool.values())
    skills = sorted(p for p in (root / "skills").iterdir() if (p / "SKILL.md").is_file())
    names = {d.name for d in skills}
    ok(len(skills) >= 4, f"skills found: {sorted(names)}")
    texts = {}

    for d in skills:
        where = f"skills/{d.name}/SKILL.md"
        text = texts[d.name] = read(d / "SKILL.md")
        meta = frontmatter(text)
        ok(meta.get("name") == d.name, f"{where}: frontmatter name {meta.get('name')!r}, folder {d.name!r}")
        desc = meta.get("description", "").strip()
        ok(desc not in (">", "|", ">-", "|-"), f"{where}: description must be one line, not a YAML block")
        ok(0 < len(desc) <= DESCRIPTION_MAX, f"{where}: description is {len(desc)} characters")
        ok(len(text) <= SKILL_BUDGET, f"{where}: {len(text)} characters, budget {SKILL_BUDGET}")

        for span in re.findall(r"`([^`\n]+)`", text):
            call = re.fullmatch(r"([a-z_]+)\((.*)\)", span)
            arg = re.fullmatch(r"([a-z_]+)=\S.*", span)
            if call:
                name, inner = call.groups()
                ok(name in tool, f"{where}: `{span}`: no tool {name!r}")
                for part in filter(None, (p.strip() for p in inner.split(","))):
                    a = part.split("=", 1)[0].strip()
                    if name in tool and re.fullmatch(r"[a-z_]+", a):
                        ok(a in tool[name], f"{where}: `{span}`: {name} has no argument {a!r}")
            elif arg:
                ok(arg.group(1) in any_arg, f"{where}: `{span}`: no tool has an argument {arg.group(1)!r}")
            elif span.startswith(REPO_DIRS) and not re.search(r"[<>*]", span):
                ok((paths / span.split()[0].rstrip(".,:;)")).exists(), f"{where}: `{span}`: no such path")

    # memory-keep's status item: its backticked words, less remember's arguments (`tier`), are the statuses.
    item = re.search(r"^- \*\*status\*\*.*?(?=\n- |\n\n|\Z)", texts.get("memory-keep", ""), re.M | re.S)
    listed = set(re.findall(r"`([a-z_]+)`", item.group(0))) - tool.get("remember", set()) if item else set()
    real = statuses(read(root / "memory_layer" / "memory.py"))
    ok(listed == real, f"memory-keep statuses {sorted(listed)} vs memory.py {sorted(real)}")

    wrap = texts.get("memory-wrap-up", "")
    ok("wrap_up" in tool, "server.py has no wrap_up tool")
    args = tool.get("wrap_up", set())
    fields = set(re.findall(r"^- \*\*([a-z_]+):\*\*", wrap, re.M))
    ok(fields <= args, f"memory-wrap-up fields not in wrap_up: {sorted(fields - args)}")
    missing = args - fields - set(re.findall(r"`([a-z_]+)`", wrap)) - WRAP_UP_TOOL_ONLY
    ok(not missing, f"wrap_up arguments memory-wrap-up never mentions: {sorted(missing)}")

    named = set(re.findall(r"`(memory-[a-z-]+)`", server))
    ok(named <= names, f"server.py names skills that don't exist: {sorted(named - names)}")
    return ran, failures


# Drift put into a copy, and the failure each piece must cause.
DRIFT_FIND = "\n`threads(closed=[id])` `recall(jogg=true)` `forget(id)` `colder=true` `scripts/no_such_tool.py`\n"
CAUGHT = ("no argument 'closed'", "no argument 'jogg'", "no tool 'forget'", "argument 'colder'", "no_such_tool.py",
          "memory-keep statuses", "fields not in wrap_up: ['closed']", "never mentions: ['closes']")


def catches_drift() -> list[str]:
    """The drift that check() missed on a copy with drift put in (empty when it caught everything)."""
    with tempfile.TemporaryDirectory(prefix="memory-layer-tests-skills-") as t:
        tmp = Path(t)
        shutil.copytree(ROOT / "skills", tmp / "skills", ignore=shutil.ignore_patterns("__pycache__"))
        (tmp / "memory_layer").mkdir()
        for name in ("server.py", "memory.py"):
            shutil.copy2(ROOT / "memory_layer" / name, tmp / "memory_layer" / name)

        def edit(rel: str, change) -> None:
            p = tmp / rel
            p.write_text(change(read(p)), encoding="utf-8")

        edit("skills/memory-find/SKILL.md", lambda s: s + DRIFT_FIND)
        edit("skills/memory-wrap-up/SKILL.md", lambda s: re.sub(r"^- \*\*closes:\*\*", "- **closed:**", s, flags=re.M))
        edit("memory_layer/memory.py", lambda s: s.replace('"to_check", ', ""))
        _, caught = check(tmp)
    return [bit for bit in CAUGHT if not any(bit in c for c in caught)]


def main() -> int:
    ran, failures = check(ROOT)
    failures += [f"drift not caught: {bit}" for bit in catches_drift()]
    for f in failures:
        print(f"FAIL: {f}")
    passed = ran + len(CAUGHT) - len(failures)
    print(f"{passed} skill checks passed" + (f", {len(failures)} failed" if failures else ""))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
