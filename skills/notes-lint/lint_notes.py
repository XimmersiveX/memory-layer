"""Mechanical checks on the notes in the store, for the notes-lint skill (memory-layer's skills/notes-lint).

Finds what a script can find: broken [[links]], missing properties, stale dates, files over their
line limit, sections too long for search to point into, and sources nothing links to. The reading part (contradictions, decisions left in
ideas.md, start-here behind the code) is Claude's, per the skill. Changes nothing.

Run: python <memory-layer>/skills/notes-lint/lint_notes.py   (Linux and macOS: python3)   Standard library only.
"""

import os
import re
import sqlite3
import sys
from datetime import date
from pathlib import Path

# The notes live in the personal and library stores of the data root (memory_layer/data_root.py), read-only here.
DATA = Path(os.environ.get("MEMORY_LAYER_DATA", Path.home() / ".local" / "share" / "memory-layer" / "data"))
STORES = ("personal/store.db", "library/store.db")
QUIET_DAYS = 14          # an active project's start-here untouched this long has gone quiet
RECHECK_DAYS = 180       # a wiki page not confirmed this long should be checked again
LIMITS = {"start-here.md": 80, "how-we-work.md": 80}
SECTION_CHARS = 15000    # a section this long: an outline and a search can't point into it (wiki sources excepted)
NEEDS = {
    "start-here": ("project", "kind", "status", "updated", "summary"),
    "ideas": ("project", "kind"),
    "history": ("project", "kind"),
    "wiki": ("summary", "area", "researched", "checked"),
    "source": ("kind", "url", "fetched", "for"),
}
HEADING = re.compile(r"^#{1,6} +(.+?)\s*$")
LINK = re.compile(r"!?\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")


def props(text: str) -> dict:
    """Top-level properties from a note's frontmatter (simple key: value lines; lists count as set)."""
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---", 4)
    out = {}
    for line in text[4:end].splitlines():
        m = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
        if m:
            out[m.group(1)] = m.group(2).strip().strip('"') or "(list)"
    return out


def long_sections(body: str) -> list[tuple[str, int]]:
    """(heading, characters) for each heading section over SECTION_CHARS; headings inside ``` fences don't count."""
    out, heading, size, fence = [], "(before the first heading)", 0, False
    for line in body.splitlines():
        if line.lstrip().startswith("```"):
            fence = not fence
        m = None if fence else HEADING.match(line)
        if m:
            if size > SECTION_CHARS:
                out.append((heading, size))
            heading, size = m.group(1), 0
        size += len(line) + 1
    if size > SECTION_CHARS:
        out.append((heading, size))
    return out


def days_ago(value: str) -> int | None:
    try:
        return (date.today() - date.fromisoformat(value[:10])).days
    except ValueError:
        return None


def load() -> dict:
    """Every live note's path and text, from the stores."""
    out = {}
    for store in STORES:
        con = sqlite3.connect((DATA / store).resolve().as_uri() + "?mode=ro", uri=True)
        try:
            out.update(con.execute("SELECT path, body FROM notes WHERE removed IS NULL").fetchall())
        finally:
            con.close()
    return out


def main() -> int:
    notes = load()
    by_name, by_path = {}, set()
    for rel in notes:
        by_path.add(rel.removesuffix(".md"))
        by_path.add(rel)
        by_name.setdefault(Path(rel).stem, []).append(rel)

    findings: list[tuple[str, str, str]] = []  # (kind, file, detail)
    linked = set()
    for rel, text in notes.items():
        pr = props(text)
        body = text[text.find("\n---", 4) + 4:] if pr else text  # line limits are for the note, not its properties
        prose = re.sub(r"`[^`\n]*`", "", re.sub(r"```.*?```", "", text, flags=re.S))  # links in code don't count

        for target in LINK.findall(prose):
            target = target.strip()
            if "/" in target:
                hits = [h for h in by_path if h == target or h.endswith("/" + target)]
            else:
                hits = by_name.get(target, [])
            if not hits:
                findings.append(("broken link", rel, f"[[{target}]]"))
            elif len(hits) > 1:
                findings.append(("ambiguous link", rel, f"[[{target}]] could be {', '.join(sorted(hits))}"))
            linked.update(hits)

        name, top = Path(rel).name, rel.split("/")[0]
        kind = ("source" if rel.startswith("wiki/sources/") else
                "wiki" if top == "wiki" and name != "index.md" else
                name.removesuffix(".md") if name in ("start-here.md", "ideas.md", "history.md") and "/" in rel else None)
        if kind:
            missing = [k for k in NEEDS[kind] if not pr.get(k)]
            if missing:
                findings.append(("missing properties", rel, ", ".join(missing)))

        limit = LIMITS.get(name)
        lines = body.strip("\n").count("\n") + 1
        if limit and lines > limit:
            findings.append(("too long", rel, f"{lines} lines (limit about {limit})"))

        if not rel.startswith("wiki/sources/"):
            for heading, size in long_sections(body):
                findings.append(("long section", rel, f"\"{heading[:60]}\": {size:,} characters (about"
                                 f" {SECTION_CHARS:,} at most): give each entry its own heading"))

        if kind == "start-here" and pr.get("status") == "active":
            age = days_ago(pr.get("updated", ""))
            if age is not None and age > QUIET_DAYS:
                findings.append(("gone quiet", rel, f"active, but updated {age} days ago"))
        if kind == "wiki":
            age = days_ago(pr.get("checked", ""))
            if age is not None and age > RECHECK_DAYS:
                findings.append(("check again", rel, f"last checked {age} days ago"))

    for rel in notes:
        if rel.startswith("wiki/sources/") and not {rel, rel.removesuffix(".md")} & linked:
            findings.append(("unused source", rel, "no wiki page links to it"))

    projects = {rel.split("/")[0] for rel in notes if "/" in rel} - {"wiki"}
    for d in sorted(projects):
        if f"{d}/start-here.md" not in notes:
            findings.append(("no start-here", d + "/", "a project folder without a start-here note"))

    if not findings:
        print("Notes: no mechanical findings.")
        return 0
    print(f"Notes: {len(findings)} mechanical findings.\n")
    for kind in sorted({f[0] for f in findings}):
        print(f"## {kind}")
        for _, rel, detail in sorted(f for f in findings if f[0] == kind):
            print(f"- {rel}: {detail}")
        print()
    return 1


if __name__ == "__main__":
    sys.exit(main())
