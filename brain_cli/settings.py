"""One place for every setting.

Order is flag, then environment, then the project file, then the user file,
then the default. A project file cannot say where the key goes or how file
changes are allowed. `set` rewrites one line so comments and unknown keys stay.
"""

from __future__ import annotations

import difflib
import os
import re
import threading
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from brain_cli.contracts import BrainError, Setting
from brain_cli.paths import config_file, project_file

# The public service 0.3.1 already talks to. http is only on this computer.
PUBLIC_HUB = "https://mcp.densitylabs.tech/mcp"
PUBLIC_ACCOUNT = "https://densitysystems.tech"

_LOCAL = re.compile(r"http://(localhost|127\.0\.0\.1)(:\d+)?(/|$)")
_TOKEN = re.compile(r"[A-Za-z0-9_-]+")

# 0.3.1's names. The new key wins when both are present.
_ALIASES = {"mcp.url": "hub.url"}

# What the keys do, from the shared list. The value is the chord.
_KEYS: tuple[tuple[str, str, str], ...] = (
    ("send", "enter", "Send, open or accept."),
    ("newline", "shift+enter", "Insert a new line."),
    ("close", "esc", "Close what is on top, or stop an answer."),
    ("earlier", "esc esc", "Go back to an earlier message, or clear the draft."),
    ("interrupt", "ctrl+c", "Stop an answer, or clear the draft."),
    ("quit", "ctrl+d", "Quit on an empty draft."),
    ("up", "up", "Move up."),
    ("down", "down", "Move down."),
    ("page-up", "pageup", "Scroll the chat up."),
    ("page-down", "pagedown", "Scroll the chat down."),
    ("line-start", "home", "Go to the start of the line."),
    ("line-end", "end", "Go to the end of the line."),
    ("search", "ctrl+r", "Search what you sent before."),
    ("threads", "ctrl+t", "Open threads."),
    ("new", "ctrl+n", "Start a new thread."),
    ("fold", "ctrl+o", "Fold or unfold steps."),
    ("palette", "ctrl+p", "Open every command by name."),
    ("editor", "ctrl+g", "Open the draft in the editor."),
    ("stash", "ctrl+s", "Put the draft aside or bring it back."),
    ("redraw", "ctrl+l", "Redraw the screen."),
    ("complete", "tab", "Complete a command or a path."),
    ("changes", "shift+tab", "Switch how changes are allowed."),
    ("help", "f1", "Show help."),
)

_TRUE = {"true", "yes", "on", "1"}
_FALSE = {"false", "no", "off", "0"}


def _fixed() -> list[Setting]:
    # project=True only for things that do not widen access.
    return [
        Setting("hub.url", PUBLIC_HUB, "Hub address.", env="BRAIN_HUB"),
        Setting("hub.stream", True, "Stream the answer as it arrives.", kind="bool"),
        Setting("hub.timeout", 150, "Seconds to wait for an answer.", kind="int"),
        Setting("account.url", PUBLIC_ACCOUNT, "Account site.", env="BRAIN_ACCOUNT_ORIGIN"),
        Setting("screen.theme", "auto", "Colour theme.", env="BRAIN_THEME", project=True),
        Setting("screen.art", True, "Draw the home screen art.", kind="bool", project=True),
        Setting("screen.motion", True, "Animate the home screen.", kind="bool", env="BRAIN_NO_MOTION", project=True),
        Setting("screen.wheel", False, "Scroll with the mouse wheel.", kind="bool", project=True),
        Setting("screen.fold_steps", True, "Fold file steps in the thread.", kind="bool", project=True),
        Setting("chat.notify", 20, "Seconds before a finished answer rings. 0 is never.", kind="int", project=True),
        Setting("chat.save", True, "Save threads on this computer.", kind="bool"),
        Setting(
            "changes.mode", "ask", "How file changes are allowed.",
            kind="choice", choices=("ask", "write", "read-only"),
        ),
        Setting("projects.dir", None, "Folder whose projects are listed."),
        Setting(
            "projects.open", "brain", "What opens a project.",
            kind="choice", choices=("brain", "grok"),
        ),
    ]


def builtin_catalog() -> list[Setting]:
    """Every setting this version knows, including key bindings."""
    catalog = _fixed()
    catalog.extend(
        Setting(f"keys.{action}", chord, help_text) for action, chord, help_text in _KEYS
    )
    catalog.append(Setting("templates.*", None, "Saved text for this name.", project=True))
    return catalog


SETTINGS = builtin_catalog()


def flags_from(args: Any) -> dict[str, Any]:
    """Shared flags that override settings. Pass only flags the person set."""
    found: dict[str, Any] = {}
    timeout = getattr(args, "timeout", None)
    if timeout is not None:
        found["hub.timeout"] = timeout
    if getattr(args, "no_art", False):
        found["screen.art"] = False
    if getattr(args, "no_save", False):
        found["chat.save"] = False
    write = bool(getattr(args, "write", False))
    read_only = bool(getattr(args, "read_only", False))
    if write and read_only:
        raise BrainError("usage", "Use either --write or --read-only, not both.")
    if write:
        found["changes.mode"] = "write"
    if read_only:
        found["changes.mode"] = "read-only"
    return found


def load_settings(
    home: Path,
    cwd: Path,
    env: Mapping[str, str] | None = None,
    flags: Mapping[str, Any] | None = None,
    catalog: Sequence[Setting] | None = None,
) -> Settings:
    """Read both files. A broken file is `failure` and is not written."""
    return Settings(home, cwd, env, flags, catalog)


class Settings:
    """Safe to call from the app thread and from a turn thread."""

    def __init__(
        self,
        home: Path,
        cwd: Path,
        env: Mapping[str, str] | None = None,
        flags: Mapping[str, Any] | None = None,
        catalog: Sequence[Setting] | None = None,
    ) -> None:
        self.home = home
        self.cwd = cwd
        self.user_path = config_file(home)
        self.project_path = project_file(cwd)
        self._env = dict(os.environ if env is None else env)
        self._flags = dict(flags or {})
        self._lock = threading.Lock()
        self._by_key: dict[str, Setting] = {}
        self._patterns: list[Setting] = []
        for item in builtin_catalog() if catalog is None else catalog:
            if item.key.endswith(".*"):
                self._patterns.append(item)
            else:
                self._by_key[item.key] = item
        self._chosen: dict[str, tuple[int, Any, str]] = {}
        self.warnings: tuple[str, ...] = ()
        self.failure: BrainError | None = None
        self._load()

    def get(self, key: str) -> Any:
        with self._lock:
            self._raise_if_broken()
            found = self._chosen.get(key)
            if found is not None:
                return found[1]
            setting = self._resolve(key)
            if setting is None:
                raise self._missing(key)
            return setting.default

    def origin(self, key: str) -> str:
        with self._lock:
            self._raise_if_broken()
            found = self._chosen.get(key)
            if found is not None:
                return found[2]
            if self._resolve(key) is None:
                raise self._missing(key)
            return "default"

    def set(self, key: str, value: Any) -> None:
        """Write the user file. A flag, an environment variable or a project file can still win."""
        with self._lock:
            self._raise_if_broken()
            setting = self._resolve(key)
            if setting is None:
                raise self._missing(key)
            coerced = _coerce(setting, value, "value")
            self._write_user(setting.key, _literal(setting, coerced))
            self._put(key, coerced, "user file", 1)

    def rows(self) -> list[dict[str, Any]]:
        """One record per setting: key, value, origin, default and help."""
        with self._lock:
            self._raise_if_broken()
            keys = set(self._by_key)
            keys.update(self._chosen)
            records = []
            for key in sorted(keys):
                setting = self._resolve(key)
                if setting is None:
                    continue
                _rank, value, origin = self._chosen.get(key, (0, setting.default, "default"))
                records.append({
                    "key": key,
                    "value": value,
                    "origin": origin,
                    "default": setting.default,
                    "help": setting.help,
                })
            return records

    def _load(self) -> None:
        warned: set[tuple[str, str]] = set()
        notes: list[str] = []
        try:
            for setting in self._by_key.values():
                self._put(setting.key, setting.default, "default", 0)
            self._apply_file(self._read(self.user_path), "user file", 1, project=False, warned=warned, notes=notes)
            self._apply_file(
                self._read(self.project_path), "project file", 2, project=True, warned=warned, notes=notes,
            )
            self._apply_env()
            self._apply_flags()
        except BrainError as error:
            self.failure = error
            self.warnings = ()
            self._chosen = {}
            return
        self.warnings = tuple(notes)

    def _apply_file(
        self,
        table: dict[str, Any] | None,
        origin: str,
        rank: int,
        *,
        project: bool,
        warned: set[tuple[str, str]],
        notes: list[str],
    ) -> None:
        if table is None:
            return
        for key, raw in _canonicalize(_flatten(table)).items():
            setting = self._resolve(key)
            if setting is None:
                self._note_unknown(key, warned, notes)
                continue
            if project and not setting.project:
                if ("deny", key) not in warned:
                    warned.add(("deny", key))
                    notes.append(f"The project file cannot set {key}, so it was ignored.")
                continue
            self._put(key, _coerce(setting, raw, origin), origin, rank)

    def _apply_env(self) -> None:
        for setting in self._by_key.values():
            if not setting.env:
                continue
            raw = self._env.get(setting.env)
            if raw is None or not raw.strip():
                continue
            self._put(setting.key, _coerce(setting, raw.strip(), setting.env), setting.env, 3)

    def _apply_flags(self) -> None:
        for key, raw in self._flags.items():
            setting = self._resolve(key)
            if setting is None:
                raise self._missing(key)
            self._put(key, _coerce(setting, raw, "flag"), "flag", 4)

    def _put(self, key: str, value: Any, origin: str, rank: int) -> None:
        current = self._chosen.get(key)
        if current is not None and current[0] > rank:
            return
        self._chosen[key] = (rank, value, origin)

    def _resolve(self, key: str) -> Setting | None:
        if key.endswith(".*"):
            return None
        found = self._by_key.get(key)
        if found is not None:
            return found
        prefix, dot, rest = key.partition(".")
        if not dot or not rest or "." in rest or not _TOKEN.fullmatch(rest):
            return None
        for pattern in self._patterns:
            if pattern.key == f"{prefix}.*":
                return replace(pattern, key=key)
        if prefix == "keys":
            return Setting(key, "", "Key binding.")
        return None

    def _names(self) -> list[str]:
        return sorted(self._by_key)

    def _missing(self, key: str) -> BrainError:
        match = difflib.get_close_matches(key, self._names(), n=1, cutoff=0.75)
        if match:
            return BrainError("usage", f"No setting {key}. The closest is {match[0]}.")
        return BrainError("usage", f"No setting {key}.")

    def _note_unknown(self, key: str, warned: set[tuple[str, str]], notes: list[str]) -> None:
        if ("unknown", key) in warned:
            return
        warned.add(("unknown", key))
        match = difflib.get_close_matches(key, self._names(), n=1, cutoff=0.75)
        if match:
            notes.append(f"Unknown setting {key}. The closest is {match[0]}.")
        else:
            notes.append(f"Unknown setting {key}.")

    def _raise_if_broken(self) -> None:
        if self.failure is not None:
            raise self.failure

    def _read(self, path: Path) -> dict[str, Any] | None:
        if not path.exists():
            return None
        try:
            raw = path.read_bytes()
        except OSError:
            raise BrainError("config", f"Could not read {path.name}.") from None
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise BrainError("config", f"{path.name} is not valid text.") from None
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError as error:
            raise BrainError("config", f"{path.name} is broken on line {_toml_line(error)}.") from None
        if not isinstance(data, dict):
            raise BrainError("config", f"{path.name} is broken on line 1.")
        return data

    def _write_user(self, key: str, literal: str) -> None:
        path = self.user_path
        if path.exists():
            try:
                raw = path.read_bytes()
            except OSError:
                raise BrainError("config", f"Could not read {path.name}.") from None
            try:
                text = raw.decode("utf-8")
                tomllib.loads(text)
            except UnicodeDecodeError:
                raise BrainError("config", f"{path.name} is not valid text.") from None
            except tomllib.TOMLDecodeError as error:
                raise BrainError("config", f"{path.name} is broken on line {_toml_line(error)}.") from None
        else:
            text = ""
        try:
            updated = _replace_or_append(text, key, literal)
        except ValueError:
            raise BrainError("config", f"Change {key} on its own line in {path.name}.") from None
        if path.exists() and updated == text:
            return
        _atomic(path, updated)


def _toml_line(error: tomllib.TOMLDecodeError) -> int:
    """3.11 and 3.13 put the line in the message. 3.14 and later set lineno."""
    line = getattr(error, "lineno", None)
    if isinstance(line, int):
        return line
    found = re.search(r"line (\d+)", str(error))
    return int(found.group(1)) if found else 1


def _flatten(node: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for key, value in node.items():
        if not isinstance(key, str):
            continue
        full = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            flat.update(_flatten(value, full))
        else:
            flat[full] = value
    return flat


def _canonicalize(flat: dict[str, Any]) -> dict[str, Any]:
    """Old names fill a key only when the new name is absent."""
    out: dict[str, Any] = {}
    for key, value in flat.items():
        if key not in _ALIASES:
            out[key] = value
    for key, value in flat.items():
        canon = _ALIASES.get(key)
        if canon and canon not in out:
            out[canon] = value
    return out


def _coerce(setting: Setting, value: Any, source: str) -> Any:
    invert = setting.kind == "bool" and setting.env.startswith("BRAIN_NO_") and source == setting.env
    if setting.kind == "bool":
        parsed = _as_bool(setting, value, source)
        return (not parsed) if invert else parsed
    if setting.kind == "int":
        return _as_int(setting, value, source)
    if setting.kind == "choice":
        return _as_choice(setting, value, source)
    return _as_text(setting, value, source)


def _as_bool(setting: Setting, value: Any, source: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in _TRUE:
        return True
    if isinstance(value, str) and value.strip().lower() in _FALSE:
        return False
    raise _bad(source, f"{setting.key} must be true or false.")


def _as_int(setting: Setting, value: Any, source: str) -> int:
    if isinstance(value, bool):
        raise _bad(source, f"{setting.key} must be a whole number.")
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and re.fullmatch(r"-?\d+", value.strip()):
        number = int(value.strip())
    else:
        raise _bad(source, f"{setting.key} must be a whole number.")
    low = 0 if setting.key == "chat.notify" else 1
    if number < low or number > 86400:
        raise _bad(source, f"{setting.key} must be a number from {low} to 86400.")
    return number


def _as_choice(setting: Setting, value: Any, source: str) -> str:
    text = _as_text(setting, value, source, url=False)
    if text not in setting.choices:
        raise _bad(source, f"{setting.key} must be {_listed(setting.choices)}.")
    return text


def _as_text(setting: Setting, value: Any, source: str, *, url: bool = True) -> str:
    if value is None or not isinstance(value, str):
        raise _bad(source, f"{setting.key} must be text.")
    text = value.strip()
    if url and setting.key in {"hub.url", "account.url"}:
        return _url(setting.key, text, source)
    if text == "" and setting.key != "projects.dir":
        raise _bad(source, f"{setting.key} needs a value.")
    return text


def _url(key: str, value: str, source: str) -> str:
    if key == "account.url":
        value = value.rstrip("/")
    if value.startswith("https://") or _LOCAL.match(value):
        return value
    raise _bad(source, f"{key} must be https, or http on this computer.")


def _listed(choices: tuple[str, ...]) -> str:
    if len(choices) < 2:
        return choices[0] if choices else ""
    return ", ".join(choices[:-1]) + " or " + choices[-1]


def _bad(source: str, message: str) -> BrainError:
    # A value typed at the prompt is a wrong request. A bad file is a broken config.
    code = "usage" if source in {"value", "flag"} else "config"
    return BrainError(code, message)


def _literal(setting: Setting, value: Any) -> str:
    if setting.kind == "bool":
        return "true" if value else "false"
    if setting.kind == "int":
        return str(value)
    if not isinstance(value, str):
        raise BrainError("usage", f"{setting.key} needs a value.")
    return _quote(value)


def _quote(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _locations(key: str) -> list[tuple[str, str]]:
    """Tables that may already hold this key. The new name comes first, then 0.3.1's name."""
    section, _, name = key.partition(".")
    found = [(section, name), ("", key)] if name else [("", key)]
    if key == "hub.url":
        found.append(("mcp", "url"))
    return found


def _replace_or_append(text: str, key: str, literal: str) -> str:
    newline = "\r\n" if "\r\n" in text else "\n"
    ended = text.endswith(("\n", "\r\n")) or text == ""
    lines = text.splitlines()
    found = _find_line(lines, _locations(key))
    if found is not None:
        index, before, after = found
        lines[index] = before + literal + after
    else:
        section, name = _locations(key)[0]
        if section and _inline_parent(lines, section):
            raise ValueError(section)
        _insert(lines, section, name, literal)
    body = newline.join(lines)
    if lines and ended:
        body += newline
    return body


def _find_line(
    lines: list[str], targets: list[tuple[str, str]],
) -> tuple[int, str, str] | None:
    hits: list[tuple[int, int, str, str]] = []
    section = ""
    for index, line in enumerate(lines):
        header = _header(line)
        if header is not None:
            section = header
            continue
        parsed = _assignment(line)
        if parsed is None:
            continue
        name, before, _value, after = parsed
        for order, (wanted_section, wanted_name) in enumerate(targets):
            if section == wanted_section and name == wanted_name:
                hits.append((order, index, before, after))
                break
    if not hits:
        return None
    hits.sort()
    _order, index, before, after = hits[0]
    return index, before, after


def _insert(lines: list[str], section: str, name: str, literal: str) -> None:
    assignment = f"{name} = {literal}"
    if not section:
        lines.append(assignment)
        return
    start = next((index for index, line in enumerate(lines) if _header(line) == section), None)
    if start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(f"[{section}]")
        lines.append(assignment)
        return
    end = next(
        (index for index in range(start + 1, len(lines)) if _header(lines[index]) is not None),
        len(lines),
    )
    last = start
    for index in range(start + 1, end):
        stripped = lines[index].strip()
        if stripped and not stripped.startswith("#"):
            last = index
    lines.insert(last + 1, assignment)


def _inline_parent(lines: list[str], section: str) -> bool:
    for line in lines:
        parsed = _assignment(line)
        if parsed is None:
            continue
        name, _before, value, _after = parsed
        if name == section and value.lstrip().startswith("{"):
            return True
    return False


def _header(line: str) -> str | None:
    stripped = line.strip()
    if not stripped.startswith("[") or stripped.startswith("[["):
        return None
    match = re.fullmatch(r"\[([A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*)\]\s*(?:#.*)?", stripped)
    if match is None:
        return None
    return match.group(1)


def _assignment(line: str) -> tuple[str, str, str, str] | None:
    """Split `key = value` into the key, the text before the value, the value, and the tail.

    The tail keeps the old spacing and any comment, so only the value changes.
    """
    if not line.strip() or line.lstrip().startswith("#"):
        return None
    index = 0
    size = len(line)
    while index < size and line[index] in " \t":
        index += 1
    key_at = index
    if index < size and line[index] == '"':
        index += 1
        while index < size and line[index] != '"':
            index += 2 if line[index] == "\\" else 1
        if index >= size or line[index] != '"':
            return None
        index += 1
        key = line[key_at + 1:index - 1]
    else:
        while index < size and line[index] not in " \t=#":
            index += 1
        key = line[key_at:index]
        if not key:
            return None
    while index < size and line[index] in " \t":
        index += 1
    if index >= size or line[index] != "=":
        return None
    index += 1
    while index < size and line[index] in " \t":
        index += 1
    before = line[:index]
    value_at = index
    if index < size and line[index] in "\"'":
        quote = line[index]
        index += 1
        while index < size and line[index] != quote:
            index += 2 if line[index] == "\\" and quote == '"' else 1
        if index >= size:
            return None
        index += 1
    else:
        while index < size and line[index] not in " \t#":
            index += 1
    return key, before, line[value_at:index], line[index:]


def _atomic(path: Path, text: str) -> None:
    """A new file beside the old one, then a rename. A crash keeps one of the two."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    data = text.encode("utf-8")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
    except OSError:
        raise BrainError("config", f"Could not write {path.name}.") from None
    try:
        try:
            os.write(descriptor, data)
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        if path.exists() and os.name != "nt":
            os.chmod(temporary, path.stat().st_mode & 0o777)
        os.replace(temporary, path)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise BrainError("config", f"Could not write {path.name}.") from None
