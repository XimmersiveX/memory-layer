"""The user's settings: `settings.toml` in the data root (docs/settings.md).

What a user chooses lives there, next to `spaces.toml`, so it travels and is backed up with the memory.
config.py reads each through `get`: an environment variable (tests and one-off runs) wins, then the file, then
the default in SCHEMA. Internal limits stay constants in config.py.

Standard library only, and never raises: the hooks import config on every message, and a broken hook breaks
every session. A file that can't be read, an unknown key or a wrong value (in the file or an environment
variable) is noted in `problems()` (the wake note shows them) and the default is used.
"""

import functools
import json
import math
import os
import re
from pathlib import Path
from typing import NamedTuple

from memory_layer import data_root


class Setting(NamedTuple):
    kind: type
    default: object
    allowed: tuple | None = None   # the only values it may take
    low: float = -math.inf         # numbers: the range it must fall in
    high: float = math.inf
    env: str | None = None         # the environment variable that overrides it
    fixed: str | None = None       # why the `settings` tool won't change it (docs/settings.md, "3. The `settings` tool and the cost line")


_ADDRESS = "the service and every client's address change together (the installer's job)"

# Every key the file may hold, in one place: a misspelled key is reported instead of quietly doing nothing, and
# the template (templates/settings.toml) is checked against it (scripts/settings_test.py).
# A half-life of 0 would divide by zero in every strength sum; a negative push.max would slice from the end.
SCHEMA = {
    "user.name": Setting(str, None),            # how the prompts name the user; None: "the user"
    "thinker.backend": Setting(str, "claude", ("claude", "local"), env="MEMORY_LAYER_THINKER"),
    "thinker.claude_model": Setting(str, "sonnet", env="MEMORY_LAYER_CLAUDE_MODEL"),
    "thinker.still_true_model": Setting(str, "opus", env="MEMORY_LAYER_STILL_TRUE_MODEL"),
    "thinker.local_model": Setting(str, "memory-qwen3-4b"),
    "thinker.summary_style": Setting(str, "conversation", ("conversation", "standard"),
                                     env="MEMORY_LAYER_SUMMARY_STYLE"),
    # A session talked into changing these could run another program, or send every message elsewhere.
    "thinker.claude_exe": Setting(str, None, env="CLAUDE_EXE",  # None: `claude` on PATH
                                  fixed="it is the program the night runs: set it in settings.toml yourself"),
    # The still-true pass's second look, with read-only tools, at facts memory couldn't settle (docs/sorting.md).
    # What the night may read or run is the user's to widen, never a session's.
    "still_true.tool_facts": Setting(int, 10, low=0, high=30),
    "still_true.tool_dirs": Setting(str, None, fixed="it widens what the night may read: set it in settings.toml yourself"),
    "still_true.tool_commands": Setting(str, None,
                                        fixed="it widens what the night may run: set it in settings.toml yourself"),
    "embeddings.ollama_url": Setting(str, "http://127.0.0.1:11434", env="OLLAMA_HOST_URL",
                                     fixed="every message's text goes there: set it in settings.toml yourself"),
    "embeddings.model": Setting(str, "qwen3-embedding:0.6b", fixed="changing it means re-embedding every memory"),
    "embeddings.keep_alive": Setting(str, "24h"),
    # Passages of past sessions' own words that recall adds after its hits (docs/service.md, "The index").
    "recall.transcript_passages": Setting(int, 2, low=0, high=8),
    "push.mode": Setting(str, "on", ("on", "shadow", "off"), env="MEMORY_LAYER_PUSH"),
    "push.max": Setting(int, 3, low=0, high=20),
    # Tuned on hand-labelled pushes with qwen3-embedding; another embedder or a weaker model
    # may need them higher. Retuning needs labels: feedback mode.
    "push.min_score": Setting(float, 0.65, low=0.0, high=1.0),
    "push.min_score_moment": Setting(float, 0.71, low=0.0, high=1.0),
    # "on": the push header asks Claude to report each push and wrap-up to label them (docs/settings.md, 4).
    "feedback.mode": Setting(str, "off", ("on", "off")),
    # A stretch of a session ends after this many quiet minutes (docs/stretches.md). Under 20, cuts land in
    # Claude's own long tool runs (measured on a replay); above it the number hardly matters (docs/settings.md, section 3).
    "capture.stretch_gap": Setting(int, 30, low=20, high=120),
    "wake.home_project": Setting(str, "memory-layer"),
    "wake.rules_note": Setting(str, "how-we-work.md"),
    "service.host": Setting(str, "127.0.0.1", env="MEMORY_LAYER_HOST", fixed=_ADDRESS),
    "service.port": Setting(int, 8730, low=1, high=65535, env="MEMORY_LAYER_PORT", fixed=_ADDRESS),
    "fading.half_life_detail": Setting(float, 15.0, low=0.1),   # days
    "fading.half_life_normal": Setting(float, 30.0, low=0.1),
    "fading.half_life_key": Setting(float, 90.0, low=0.1),
    "fading.half_life_cap": Setting(float, 90.0, low=0.1),
    "fading.meaningful_half_life": Setting(float, 365.0, low=0.1),
    "fading.cold_below": Setting(float, 0.20, low=0.0, high=1.0),
}

_KIND_NAMES = {str: "text", int: "a whole number", float: "a number"}


def _check(name: str, value):
    """(the value as its kind, '') or (None, why it won't do for `name`)."""
    s = SCHEMA[name]
    if isinstance(value, str) and s.kind is not str:  # an environment variable
        try:
            value = s.kind(value)
        except ValueError:
            pass
    ok = (isinstance(value, (int, float)) if s.kind is float else isinstance(value, s.kind)) \
        and not isinstance(value, bool)
    if not ok:
        return None, f"should be {_KIND_NAMES[s.kind]}, not {value!r}"
    if s.allowed and value not in s.allowed:
        return None, f"is {value!r}; it can be {', '.join(s.allowed)}"
    if s.kind is str and not value.strip():
        return None, "is empty"
    if s.kind is not str and not s.low <= value <= s.high:
        return None, f"is {value!r}; it must be " + (f"at least {s.low}" if s.high == math.inf
                                                    else f"from {s.low} to {s.high}")
    return (float(value) if s.kind is float else value), ""


@functools.cache
def _load() -> tuple[dict, tuple[str, ...]]:
    """({'section.key': (value, 'settings.toml' or 'environment')}, problems), read once per process (write
    clears it)."""
    values, problems = {}, []
    try:
        with open(data_root.settings(), "rb") as f:
            import tomllib  # only when there is a file: most hook processes never need the parser
            raw = tomllib.load(f)
    except FileNotFoundError:
        raw = {}
    except Exception as e:  # noqa: BLE001 (OSError, TOMLDecodeError: never break a hook)
        raw, problems = {}, [f"settings.toml can't be read ({e}); every setting is at its default"]
    for section, table in raw.items():
        if not isinstance(table, dict):
            problems.append(f"settings.toml: `{section}` isn't a [section]; ignored")
            continue
        for key, value in table.items():
            name = f"{section}.{key}"
            if name not in SCHEMA:
                problems.append(f"settings.toml: unknown setting `{name}`; ignored")
                continue
            value, error = _check(name, value)
            if error:
                problems.append(f"settings.toml: `{name}` {error}; the default is used")
            else:
                values[name] = value, "settings.toml"
    for name, s in SCHEMA.items():  # the environment wins; an empty variable counts as unset
        if s.env and os.environ.get(s.env):
            value, error = _check(name, os.environ[s.env])
            if error:
                problems.append(f"{s.env} (`{name}`) {error}; ignored")
            else:
                values[name] = value, "environment"
    return values, tuple(problems)


def get(name: str):
    """The setting `name`: its environment variable if set, else settings.toml, else SCHEMA's default."""
    return _load()[0].get(name, (SCHEMA[name].default,))[0]  # KeyError on a typo: caught by the first test run


def problems() -> list[str]:
    """What was wrong with settings.toml or a setting's environment variable, one line each."""
    return list(_load()[1])


def source(name: str) -> str:
    """Where `name`'s value comes from: 'environment', 'settings.toml' or 'default'."""
    return _load()[0].get(name, (None, "default"))[1]


_HEADER = re.compile(r"\s*\[\s*([\w.]+)\s*\]\s*(#.*)?$")  # [section], spaces and a trailing comment allowed


def _template() -> Path:
    return Path(__file__).resolve().parent.parent / "templates" / "settings.toml"


def describe() -> dict[str, str]:
    """{'section.key': what it does}, from the template's comment lines above each key ('' if none)."""
    out, notes, section = {}, [], ""
    try:
        lines = _template().read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        s = line.strip()
        if h := _HEADER.match(line):
            section, notes = h[1], []
        elif m := re.match(r"#\s*(\w+)\s*=", s):
            out[f"{section}.{m[1]}"] = " ".join(notes)
            notes = []
        elif s.startswith("#") and section:
            notes.append(s.lstrip("# "))
        elif not s:
            notes = []
    return out


def listing() -> str:
    """Every setting with its value, where it comes from, and what it does (the `settings` tool's answer)."""
    about, out, section = describe(), [], ""
    for name, s in SCHEMA.items():
        if name.split(".")[0] != section:
            section = name.split(".")[0]
            out.append(f"[{section}]")
        fixed = "; not changed here" if s.fixed else ""
        out.append(f"- {name} = {get(name)!r}  ({source(name)}{fixed})" + (f": {about[name]}" if about.get(name) else ""))
    return "\n".join(out + (["", "Problems:"] + [f"- {p}" for p in problems()] if problems() else []))


def _value_in(text: str, name: str):
    import tomllib
    section, key = name.split(".")
    return (tomllib.loads(text).get(section) or {}).get(key)


def in_file(name: str):
    """`name`'s value as settings.toml has it now (read afresh), or None (none, or a file that can't be read)."""
    try:
        return _value_in(data_root.settings().read_text(encoding="utf-8"), name)
    except (OSError, ValueError):
        return None


def _toml(value) -> str:
    return json.dumps(value, ensure_ascii=False) if isinstance(value, str) else repr(value)


def write(name: str, value):
    """Put `value` (None: take the key out, so its default applies) into settings.toml as is, in place: the key's
    line is replaced, or its commented template line gets the value under it, or it is added to its section.
    Comments stay. Checking the value is the caller's (memory.change_setting); here it is only read back, and
    ValueError if it doesn't (the file is unchanged). Returns the value the file had before (None for none).
    A missing file starts from the template."""
    path = data_root.settings()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = _template().read_text(encoding="utf-8") if _template().exists() else ""
    try:
        old = _value_in(text, name)
    except ValueError as e:  # TOMLDecodeError
        raise ValueError(f"settings.toml can't be read ({e}); fix it by hand first") from None
    section, key = name.split(".")
    lines = text.splitlines()
    head = next((i for i, l in enumerate(lines) if (h := _HEADER.match(l)) and h[1] == section), None)
    if head is None:
        if value is not None:
            lines += ["", f"[{section}]", f"{key} = {_toml(value)}"]
    else:
        end = next((i for i in range(head + 1, len(lines)) if re.match(r"\s*\[", lines[i])), len(lines))
        active = [i for i in range(head + 1, end) if re.match(rf"\s*{key}\s*=", lines[i])]
        hint = next((i for i in range(head + 1, end) if re.match(rf"\s*#\s*{key}\s*=", lines[i])), None)
        new = [] if value is None else [f"{key} = {_toml(value)}"]
        if active:  # the first stays (or goes, for None); any repeats of it go
            lines = [l for i, l in enumerate(lines) if i not in active[1:]]
            lines[active[0]:active[0] + 1] = new
        elif value is not None:
            at = hint + 1 if hint is not None else end
            while hint is None and at > head + 1 and not lines[at - 1].strip():
                at -= 1  # before the blank lines that end the section
            lines[at:at] = new
    out = "\n".join(lines) + "\n"
    try:
        after = _value_in(out, name)
    except ValueError as e:
        raise ValueError(f"`{name}` wouldn't leave a readable file ({e}); the file is unchanged") from None
    if after != value:
        raise ValueError(f"`{name}` didn't read back as written ({after!r}); the file is unchanged")
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")  # as memory.write_wake: one per writer
    try:
        tmp.write_text(out, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    _load.cache_clear()
    return old
