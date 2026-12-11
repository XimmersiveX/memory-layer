"""Import the notes home (a git repo of Markdown) into the store, each file with its whole git history as
revisions (ADR-001, docs/one-store.md). Run by scripts/notes_import.py.

Read-only on the notes home. Each commit that touched a Markdown file becomes a revision of that note:
added or modified → its text at that commit; renamed → the history moves to the new path; deleted → a
tombstone carrying the commit's subject. A file changed but not committed gets a last revision from the
working tree, so the store ends exactly where the files are.

Left out: anything not ending in .md, and hidden folders.
"""

import json
import re
import subprocess
from pathlib import Path

from memory_layer import memory, notes

kind_for = notes.kind_for  # the path rules live with the notes (notes.py)


def wanted(path: str) -> bool:
    """A Markdown path that holds a note (notes.is_note_path): not in a hidden folder."""
    return path.endswith(".md") and notes.is_note_path(path)


def _git(repo: Path, *args) -> bytes:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True).stdout


def _local(iso: str) -> str:
    """A git date (with offset) as the store's local timestamp."""
    return memory._parse(iso).strftime("%Y-%m-%dT%H:%M:%S")


def _text(raw: bytes, where: str, problems: list) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        problems.append(f"{where}: not UTF-8, read with replacement characters")
        return raw.decode("utf-8", errors="replace")


def histories(repo: Path) -> tuple[dict[str, list[dict]], list[str]]:
    """{path: [revision, ...]} oldest first for every wanted Markdown file the repo ever held, keyed by its
    last path, plus a list of problems. Uncommitted changes in the working tree come last."""
    out = _git(repo, "log", "--reverse", "--format=%x01%H%x00%cI%x00%s", "--name-status", "-M", "-z", "--", "*.md")
    revs: dict[str, list[dict]] = {}
    problems: list[str] = []
    for block in out.decode("utf-8", errors="replace").split("\x01")[1:]:
        head, _, rest = block.partition("\n")
        commit, date, subject = head.split("\x00")[:3]
        at = _local(date)
        fields = [f for f in rest.strip("\n\x00").split("\x00") if f != ""]
        i = 0
        while i < len(fields):
            status = fields[i].strip()
            if status.startswith(("R", "C")):
                old, new = fields[i + 1], fields[i + 2]
                i += 3
            else:
                old = new = fields[i + 1]
                i += 2
            if status.startswith("R"):
                history = revs.pop(old, []) if wanted(old) else []
                if not wanted(new):
                    if history:
                        history.append(_tomb(history, at, f"moved out of the notes: {subject}", commit))
                        revs[old] = history
                    continue
                body = _text(_git(repo, "show", f"{commit}:{new}"), f"{commit[:8]} {new}", problems)
                history.append({"body": body, "at": at, "action": "import", "git_commit": commit,
                                "reason": f"{subject} (renamed from {old})"})
                revs[new] = history
                continue
            if not wanted(new):
                continue
            if status == "D":
                if new in revs:
                    revs[new].append(_tomb(revs[new], at, f"deleted in the notes home: {subject}", commit))
                continue
            body = _text(_git(repo, "show", f"{commit}:{new}"), f"{commit[:8]} {new}", problems)
            revs.setdefault(new, []).append({"body": body, "at": at, "action": "import", "git_commit": commit,
                                             "reason": subject})
    for path, history in revs.items():  # uncommitted changes: the store must end where the files are
        f = repo / path
        if f.exists() and history[-1]["action"] != "remove":
            body = _text(f.read_bytes(), path, problems)
            if body != history[-1]["body"]:
                history.append({"body": body, "at": memory.now(), "action": "import", "git_commit": None,
                                "reason": "uncommitted change in the notes home"})
    for f in sorted(repo.rglob("*.md")):
        rel = f.relative_to(repo).as_posix()
        if wanted(rel) and rel not in revs and ".git" not in f.parts:
            problems.append(f"{rel}: in the working tree but never committed; imported as one revision")
            revs[rel] = [{"body": _text(f.read_bytes(), rel, problems), "at": memory.now(), "action": "import",
                          "git_commit": None, "reason": "never committed to the notes home"}]
    return revs, problems


def _tomb(history, at, reason, commit) -> dict:
    return {"body": history[-1]["body"], "at": at, "action": "remove", "git_commit": commit, "reason": reason}


def check_against_files(repo: Path, revs: dict) -> list[str]:
    """Every live note's last body must equal its file byte for byte; every removed one must have no file."""
    bad = []
    for path, history in revs.items():
        f = repo / path
        if history[-1]["action"] == "remove":
            if f.exists():
                bad.append(f"{path}: removed in history but the file exists")
        elif not f.exists():
            bad.append(f"{path}: live in history but no file")
        elif f.read_bytes() != history[-1]["body"].encode("utf-8"):
            bad.append(f"{path}: last revision differs from the file")
    return bad


def import_all(con, repo: Path, revs: dict, *, embed_many=None) -> dict:
    """Load every history into the store; a path already there is skipped (a second run adds nothing)."""
    done = {"imported": 0, "skipped": 0, "revisions": 0}
    for path in sorted(revs):
        if notes.get(con, path) is not None:
            done["skipped"] += 1
            continue
        kind, provenance, trust = kind_for(path)
        notes.load_history(con, path, revs[path], kind=kind, provenance=provenance, trust=trust,
                           embed_many=embed_many)
        done["imported"] += 1
        done["revisions"] += len(revs[path])
    return done


# ---------- projects: which repo goes with which notes folder ----------

def normalize_remote(url: str) -> str:
    """git@github.com:owner/repo.git, https://github.com/owner/repo → github.com/owner/repo."""
    url = (url or "").strip()
    m = re.match(r"^(?:[a-z+]+://)?(?:[^@/]+@)?([^/:]+)[:/](.+?)(?:\.git)?/?$", url)
    return f"{m.group(1).lower()}/{m.group(2)}" if m else url


def find_projects(repo: Path, roots: list[Path]) -> dict[str, dict]:
    """{notes folder: {remote, folders}} from the `notes` links in project folders under these roots."""
    found: dict[str, dict] = {}
    home = repo.resolve()
    for root in roots:
        if not root.is_dir():
            continue
        for project in sorted(root.iterdir()):
            link = project / "notes"
            if not link.is_symlink():
                continue
            try:
                target = link.resolve()
                folder = target.relative_to(home).parts[0]
            except (OSError, ValueError, IndexError):
                continue
            entry = found.setdefault(folder, {"remote": None, "folders": []})
            if project.name not in entry["folders"]:
                entry["folders"].append(project.name)
            if entry["remote"] is None:
                try:
                    url = _git(project, "remote", "get-url", "origin").decode().strip()
                    entry["remote"] = normalize_remote(url) or None
                except (subprocess.CalledProcessError, OSError):
                    pass
    return found


def save_projects(con, projects: dict[str, dict]) -> None:
    with memory._locked(con):
        for name, p in projects.items():
            con.execute("INSERT INTO projects (name, remote, folders) VALUES (?,?,?) ON CONFLICT(name) DO UPDATE "
                        "SET remote=excluded.remote, folders=excluded.folders",
                        (name, p["remote"], json.dumps(p["folders"])))
