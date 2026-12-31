"""Which paths a folder hides, using the same rules as gitignore.

Git itself is not required. A listing still has to skip ignored files on a
machine where git is not installed.
"""

from __future__ import annotations

import re
import stat
from pathlib import Path


class IgnoreRules:
    """Reads every `.gitignore` under a folder and answers `ignored` for one path."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._rules: dict[tuple[str, ...], tuple[object, tuple[_Rule, ...]]] = {}
        self._memo: dict[tuple[str, bool], bool] = {}

    def ignored(self, rel: str, is_dir: bool = False) -> bool:
        """True when this path should be left out of a listing or a search."""
        rel = rel.strip("/")
        if not rel:
            return False
        key = (rel, is_dir)
        saved = self._memo.get(key)
        if saved is not None:
            return saved
        parts = rel.split("/")
        # A file inside an excluded directory stays excluded. Git will not
        # re-include it, and neither do we.
        for index in range(len(parts) - 1):
            parent = "/".join(parts[: index + 1])
            if self.ignored(parent, True):
                self._memo[key] = True
                return True
        decision = self._decision(parts, is_dir)
        self._memo[key] = decision is True
        return decision is True

    def _decision(self, parts: list[str], is_dir: bool) -> bool | None:
        """The last matching rule: True means ignored, False means put back."""
        prefixes: list[tuple[str, ...]] = [()]
        for index in range(len(parts) - 1):
            prefixes.append(tuple(parts[: index + 1]))
        matched: bool | None = None
        for prefix in prefixes:
            for rule in self._rules_at(prefix):
                if rule.matches(parts, is_dir):
                    matched = not rule.negation
        return matched

    def _rules_at(self, prefix: tuple[str, ...]) -> tuple[_Rule, ...]:
        path = self.root.joinpath(*prefix) / ".gitignore"
        try:
            info = path.lstat()
        except OSError:
            return ()
        # A linked exclude file could point outside the folder. Ignore it.
        if not stat.S_ISREG(info.st_mode):
            return ()
        stamp = (info.st_mtime_ns, info.st_size)
        cached = self._rules.get(prefix)
        if cached and cached[0] == stamp:
            return cached[1]
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ()
        rules = tuple(
            rule for rule in (_Rule.parse(line, prefix) for line in text.splitlines()) if rule is not None
        )
        self._rules[prefix] = (stamp, rules)
        self._memo.clear()
        return rules


class _Rule:
    def __init__(self, pattern: str, prefix: tuple[str, ...], *, negation: bool, dir_only: bool, anchored: bool) -> None:
        self.negation = negation
        self.dir_only = dir_only
        self.prefix = prefix
        try:
            self.regex: re.Pattern[str] | None = re.compile(_regex(pattern, anchored))
        except re.error:
            self.regex = None

    @staticmethod
    def parse(line: str, prefix: tuple[str, ...]) -> _Rule | None:
        text = _strip_trailing(line)
        if not text or text.startswith("#"):
            return None
        negation = False
        if text.startswith("!"):
            negation = True
            text = text[1:]
        elif text.startswith("\\!"):
            text = text[1:]
        if text.startswith("\\#"):
            text = text[1:]
        if not text:
            return None
        dir_only = text.endswith("/")
        if dir_only:
            text = text[:-1]
        anchored = text.startswith("/")
        if anchored:
            text = text[1:]
        if "/" in text:
            anchored = True
        if not text:
            return None
        return _Rule(text, prefix, negation=negation, dir_only=dir_only, anchored=anchored)

    def matches(self, parts: list[str], is_dir: bool) -> bool:
        if self.regex is None or (self.dir_only and not is_dir):
            return False
        if parts[: len(self.prefix)] != list(self.prefix):
            return False
        rel = parts[len(self.prefix) :]
        if not rel:
            return False
        return self.regex.fullmatch("/".join(rel)) is not None


def _strip_trailing(line: str) -> str:
    """Git keeps a trailing space only when a backslash escapes it."""
    end = len(line)
    while end > 0 and line[end - 1] == " ":
        slashes = 0
        at = end - 2
        while at >= 0 and line[at] == "\\":
            slashes += 1
            at -= 1
        if slashes % 2 == 1:
            break
        end -= 1
    return line[:end]


def _regex(pattern: str, anchored: bool) -> str:
    if pattern == "**":
        return r".*"
    parts = pattern.split("/")
    # "star" chunks already include the slash that joins them to the next name.
    chunks: list[tuple[str, str]] = []
    last = len(parts) - 1
    for index, part in enumerate(parts):
        if part == "**":
            piece = "(?:[^/]+/)*" if index == 0 else "/(?:[^/]+/)*"
            if index == last:
                piece += ".*"
            chunks.append(("star", piece))
            continue
        if chunks and chunks[-1][0] != "star":
            chunks.append(("sep", "/"))
        chunks.append(("name", _segment(part)))
    body = "".join(piece for _kind, piece in chunks)
    if body.startswith("/"):
        body = body[1:]
    if not anchored:
        body = "(?:[^/]+/)*" + body
    return body


def _segment(part: str) -> str:
    out: list[str] = []
    index = 0
    while index < len(part):
        char = part[index]
        if char == "\\" and index + 1 < len(part):
            out.append(re.escape(part[index + 1]))
            index += 2
            continue
        if char == "*":
            out.append("[^/]*")
            index += 1
            continue
        if char == "?":
            out.append("[^/]")
            index += 1
            continue
        if char == "[":
            end = _class_end(part, index)
            if end is None:
                out.append(re.escape(char))
                index += 1
                continue
            body = part[index:end]
            if body.startswith("[!"):
                body = "[^" + body[2:]
            out.append(body)
            index = end
            continue
        out.append(re.escape(char))
        index += 1
    return "".join(out)


def _class_end(part: str, start: int) -> int | None:
    index = start + 1
    if index < len(part) and part[index] in "!^":
        index += 1
    if index < len(part) and part[index] == "]":
        index += 1
    while index < len(part) and part[index] != "]":
        index += 1
    if index >= len(part):
        return None
    return index + 1


def reserved_name(name: str) -> bool:
    """Names that are devices on Windows, refused everywhere so the rules match."""
    head = name.split(".", 1)[0].rstrip(" .").upper()
    if head in {"CON", "PRN", "AUX", "NUL"}:
        return True
    return len(head) == 4 and head[:3] in {"COM", "LPT"} and head[3].isdigit() and head[3] != "0"
