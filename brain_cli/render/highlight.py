"""A small tokenizer for the languages Brain puts in fences.

The theme only has roles, so a token kind has to be one. Anything this is not sure
about stays plain code: a wrong colour is worse than none.
"""

from __future__ import annotations

import re

from brain_cli.contracts import Span, Style

CODE = Style("code")
KEYWORD = Style("head", bold=True)
STRING = Style("accent")
COMMENT = Style("hint", dim=True)
NUMBER = Style("brand")
ADD = Style("add")
REMOVE = Style("remove")

_ALIASES = {
    "py": "python", "python": "python", "python3": "python",
    "js": "javascript", "javascript": "javascript", "jsx": "javascript", "node": "javascript",
    "ts": "typescript", "typescript": "typescript", "tsx": "typescript",
    "sh": "shell", "bash": "shell", "shell": "shell", "zsh": "shell",
    "json": "json",
    "yml": "yaml", "yaml": "yaml",
    "toml": "toml",
    "html": "html", "htm": "html", "xml": "html",
    "css": "css",
    "sql": "sql",
    "go": "go", "golang": "go",
    "rs": "rust", "rust": "rust",
    "c": "c", "h": "c",
    "cpp": "cpp", "c++": "cpp", "cc": "cpp", "cxx": "cpp", "hpp": "cpp",
    "diff": "diff", "patch": "diff",
}

_KEYWORDS: dict[str, frozenset[str]] = {
    "python": frozenset("False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield".split()),
    "javascript": frozenset("async await break case catch class const continue debugger default delete do else export extends finally for function if import in instanceof let new return static super switch this throw try typeof var void while with yield null true false undefined".split()),
    "typescript": frozenset("async await break case catch class const continue debugger default delete do else enum export extends finally for from function if implements import in instanceof interface let new of private protected public readonly return static super switch this throw try type typeof var void while with yield null true false undefined as abstract declare namespace".split()),
    "shell": frozenset("if then else elif fi case esac for while until do done in function select time".split()),
    "json": frozenset("true false null".split()),
    "yaml": frozenset("true false null".split()),
    "toml": frozenset("true false".split()),
    "sql": frozenset("select from where and or not insert into values update set delete create table drop alter join left right inner outer on as group by order having limit offset union all distinct null is in like between exists case when then else end primary key foreign references default index view".split()),
    "go": frozenset("break case chan const continue default defer else fallthrough for func go goto if import interface map package range return select struct switch type var true false nil".split()),
    "rust": frozenset("as async await break const continue crate dyn else enum extern false fn for if impl in let loop match mod move mut pub ref return self Self static struct super trait true type unsafe use where while".split()),
    "c": frozenset("auto break case char const continue default do double else enum extern float for goto if inline int long register restrict return short signed sizeof static struct switch typedef union unsigned void volatile while _Bool _Complex".split()),
    "cpp": frozenset("auto break case char class const continue default do double else enum explicit export extern false float for friend goto if inline int long namespace new nullptr operator private protected public register return short signed sizeof static struct switch template this throw true try typedef typeid typename union unsigned using virtual void volatile while bool".split()),
    "css": frozenset(),
    "html": frozenset(),
}

_LINE_COMMENT = {
    "python": "#", "shell": "#", "yaml": "#", "toml": "#",
    "javascript": "//", "typescript": "//", "go": "//", "rust": "//", "c": "//", "cpp": "//",
    "sql": "--",
}
_BLOCK = {
    "javascript": ("/*", "*/"), "typescript": ("/*", "*/"), "go": ("/*", "*/"),
    "rust": ("/*", "*/"), "c": ("/*", "*/"), "cpp": ("/*", "*/"), "css": ("/*", "*/"),
    "sql": ("/*", "*/"),
}
_HASH_BOUNDARY = frozenset({"shell", "yaml", "toml"})
_NUMBER = re.compile(
    r"(?:0[xX][0-9A-Fa-f](?:_?[0-9A-Fa-f])*|0[bB][01](?:_?[01])*|0[oO][0-7](?:_?[0-7])*"
    r"|(?:\d(?:_?\d)*)(?:\.(?:\d(?:_?\d)*))?(?:[eE][+-]?\d+)?)"
)
_PY_PREFIX = frozenset({"", "r", "u", "b", "f", "fr", "rf", "br", "rb"})


def canonical(language: str) -> str:
    key = language.strip().lower()
    if not key:
        return ""
    key = key.split()[0].split(",")[0]
    return _ALIASES.get(key, "")


def highlight(text: str, language: str) -> list[Span]:
    """Spans that join back to `text`. An unknown language stays plain."""
    if not text:
        return []
    lexer = Lexer(language)
    parts = text.split("\n")
    out: list[Span] = []
    for index, line in enumerate(parts):
        out.extend(lexer.feed_line(line))
        if index != len(parts) - 1:
            style = STRING if lexer.mode == "string" else COMMENT if lexer.mode == "comment" else CODE
            out.append(("\n", style))
    return _merge(out)


class Lexer:
    """One fence. `feed_line` keeps string and comment state for the next line."""

    def __init__(self, language: str) -> None:
        self.lang = canonical(language)
        self.mode = "code"
        self.quote = ""
        self.triple = False
        self.raw = False
        self.comment_end = ""
        self.depth = 0

    def clone(self) -> Lexer:
        other = Lexer.__new__(Lexer)
        other.__dict__ = dict(self.__dict__)
        return other

    def feed_line(self, line: str) -> list[Span]:
        if not line:
            return []
        if self.lang == "":
            return [(line, CODE)]
        if self.lang == "diff":
            return _diff(line)
        spans: list[Span] = []
        index = 0
        length = len(line)
        while index < length:
            start = index
            if self.mode == "comment":
                index = self._comment(line, index, spans)
            elif self.mode == "string":
                index = self._string(line, index, spans)
            else:
                index = self._code(line, index, spans)
            if index <= start:
                spans.append((line[start:start + 1], CODE))
                index = start + 1
        return _merge(spans)

    def _comment_ok(self, line: str, index: int, marker: str) -> bool:
        if marker != "#" or self.lang not in _HASH_BOUNDARY:
            return True
        if index == 0:
            return True
        prev = line[index - 1]
        return not (prev.isalnum() or prev in "_$")

    def _open_string(self, line: str, index: int) -> int | None:
        if self.lang in {"rust", "go", "c", "cpp"} and line[index] == "'":
            return None
        if self.lang == "python":
            found = _python_open(line, index)
            if found is None:
                return None
            end, quote, triple, raw = found
            self.mode, self.quote, self.triple, self.raw = "string", quote, triple, raw
            return end
        if self.lang == "toml" and line.startswith('"""', index):
            self.mode, self.quote, self.triple, self.raw = "string", '"', True, False
            return index + 3
        if self.lang == "toml" and line.startswith("'''", index):
            self.mode, self.quote, self.triple, self.raw = "string", "'", True, True
            return index + 3
        quotes = _quotes_for(self.lang)
        if not quotes or line[index] not in quotes:
            return None
        quote = line[index]
        self.mode = "string"
        self.quote = quote
        self.triple = False
        self.raw = (self.lang == "shell" and quote == "'") or (self.lang == "go" and quote == "`") or (self.lang == "toml" and quote == "'")
        return index + 1

    def _comment(self, line: str, index: int, spans: list[Span]) -> int:
        if self.lang == "rust" and self.comment_end == "*/":
            cursor = index
            while cursor < len(line):
                if line.startswith("/*", cursor):
                    self.depth += 1
                    cursor += 2
                    continue
                if line.startswith("*/", cursor):
                    self.depth -= 1
                    cursor += 2
                    if self.depth <= 0:
                        spans.append((line[index:cursor], COMMENT))
                        self.mode = "code"
                        return cursor
                    continue
                cursor += 1
            spans.append((line[index:], COMMENT))
            return len(line)
        found = line.find(self.comment_end, index)
        if found == -1:
            spans.append((line[index:], COMMENT))
            return len(line)
        found += len(self.comment_end)
        spans.append((line[index:found], COMMENT))
        self.mode = "code"
        return found

    def _string(self, line: str, index: int, spans: list[Span]) -> int:
        # `index` is the first character of the body, or the start of a later line.
        # The opener, when it is on this line, is prepended by the caller.
        if self.triple:
            marker = self.quote * 3
            found = line.find(marker, index)
            if found == -1:
                spans.append((line[index:], STRING))
                return len(line)
            spans.append((line[index:found + 3], STRING))
            self.mode = "code"
            return found + 3
        cursor = index
        length = len(line)
        while cursor < length:
            char = line[cursor]
            if self.lang == "sql" and char == "'" and cursor + 1 < length and line[cursor + 1] == "'":
                cursor += 2
                continue
            if char == "\\" and not self.raw and cursor + 1 < length:
                cursor += 2
                continue
            if char == self.quote:
                spans.append((line[index:cursor + 1], STRING))
                self.mode = "code"
                return cursor + 1
            cursor += 1
        spans.append((line[index:], STRING))
        multiline = self.triple or self.quote == "`"
        if not multiline:
            # A normal quote that never closed is not a string that eats the next lines.
            self.mode = "code"
        return length


def _diff(line: str) -> list[Span]:
    if line.startswith("+++") or line.startswith("---") or line.startswith("diff ") or line.startswith("index "):
        return [(line, CODE)]
    if line.startswith("+"):
        return [(line, ADD)]
    if line.startswith("-"):
        return [(line, REMOVE)]
    if line.startswith("@@"):
        return [(line, KEYWORD)]
    return [(line, CODE)]


def _quotes_for(lang: str) -> str:
    return {
        "javascript": "\"'`", "typescript": "\"'`", "shell": "\"'", "json": '"',
        "yaml": "\"'", "toml": "\"'", "html": "\"'", "css": "\"'", "sql": "'",
        "go": "\"'`", "rust": "\"", "c": "\"", "cpp": "\"",
    }.get(lang, "")


def _python_open(line: str, index: int) -> tuple[int, str, bool, bool] | None:
    if index > 0 and _ident_continue(line[index - 1]):
        return None
    for length in (2, 1, 0):
        if index + length >= len(line):
            continue
        prefix = line[index:index + length].lower()
        if prefix not in _PY_PREFIX:
            continue
        if line[index + length] not in "'\"":
            continue
        quote = line[index + length]
        triple = line.startswith(quote * 3, index + length)
        end = index + length + (3 if triple else 1)
        return end, quote, triple, "r" in prefix
    return None


def _number_at(line: str, index: int) -> bool:
    if index > 0 and _ident_continue(line[index - 1]):
        return False
    char = line[index]
    if char.isdigit():
        return True
    return char == "." and index + 1 < len(line) and line[index + 1].isdigit()


def _ident_start(char: str) -> bool:
    return char.isascii() and (char.isalpha() or char == "_")


def _ident_continue(char: str) -> bool:
    return char.isascii() and (char.isalnum() or char == "_")


def _tag_at(line: str, index: int) -> bool:
    cursor = index + 1
    if cursor < len(line) and line[cursor] == "/":
        cursor += 1
    if cursor >= len(line) or not line[cursor].isalpha():
        return False
    return True


def _take_tag(line: str, index: int, spans: list[Span]) -> int:
    cursor = index + 1
    spans.append(("<", CODE))
    if cursor < len(line) and line[cursor] == "/":
        spans.append(("/", CODE))
        cursor += 1
    name = cursor
    while cursor < len(line) and (line[cursor].isalnum() or line[cursor] in "-:"):
        cursor += 1
    if cursor > name:
        spans.append((line[name:cursor], KEYWORD))
    length = len(line)
    while cursor < length:
        char = line[cursor]
        if char in "'\"":
            end = cursor + 1
            while end < length and line[end] != char:
                if line[end] == "\\" and end + 1 < length:
                    end += 2
                    continue
                end += 1
            if end < length:
                end += 1
            spans.append((line[cursor:end], STRING))
            cursor = end
            continue
        if char == ">":
            spans.append((">", CODE))
            return cursor + 1
        end = cursor + 1
        while end < length and line[end] not in "'\">":
            end += 1
        spans.append((line[cursor:end], CODE))
        cursor = end
    return cursor


def _merge(spans: list[Span]) -> list[Span]:
    merged: list[Span] = []
    for text, style in spans:
        if not text:
            continue
        if merged and merged[-1][1] == style:
            merged[-1] = (merged[-1][0] + text, style)
        else:
            merged.append((text, style))
    return merged


# Installed after the helpers it uses. A short `'x'` is a character; a lifetime
# or a stray quote stays plain, which is safer than painting the rest as a string.


def _code(self: Lexer, line: str, index: int, spans: list[Span]) -> int:
    if self.lang in {"rust", "go", "c", "cpp"} and line[index] == "'":
        short = _short_char(line, index)
        if short:
            spans.append((short, STRING))
            return index + len(short)
        spans.append(("'", CODE))
        return index + 1
    if self.lang == "html" and line.startswith("<!--", index):
        self.mode, self.comment_end, self.depth = "comment", "-->", 1
        return self._comment(line, index, spans)
    if self.lang == "html" and line.startswith("<", index) and _tag_at(line, index):
        return _take_tag(line, index, spans)
    block = _BLOCK.get(self.lang)
    if block and line.startswith(block[0], index):
        self.mode, self.comment_end, self.depth = "comment", block[1], 0
        return self._comment(line, index, spans)
    marker = _LINE_COMMENT.get(self.lang)
    if marker and line.startswith(marker, index) and self._comment_ok(line, index, marker):
        spans.append((line[index:], COMMENT))
        return len(line)
    if self.lang == "css" and line.startswith("@", index):
        end = index + 1
        while end < len(line) and (line[end].isalpha() or line[end] == "-"):
            end += 1
        if end > index + 1:
            spans.append((line[index:end], KEYWORD))
            return end
    if self.lang == "css" and line[index] == "#":
        matched = re.match(r"#[0-9A-Fa-f]{3,8}\b", line[index:])
        if matched:
            spans.append((matched.group(), NUMBER))
            return index + len(matched.group())
    opened = self._open_string(line, index)
    if opened is not None:
        piece: list[Span] = []
        end = self._string(line, opened, piece)
        opener = line[index:opened]
        if piece:
            text, style = piece[0]
            piece[0] = (opener + text, style)
        else:
            piece.append((opener, STRING))
        spans.extend(piece)
        return end
    if _number_at(line, index):
        matched = _NUMBER.match(line, index)
        if matched:
            spans.append((matched.group(), NUMBER))
            return index + len(matched.group())
    if _ident_start(line[index]):
        end = index + 1
        while end < len(line) and _ident_continue(line[end]):
            end += 1
        word = line[index:end]
        words = _KEYWORDS.get(self.lang, frozenset())
        spans.append((word, KEYWORD if word in words else CODE))
        return end
    return index


def _short_char(line: str, index: int) -> str:
    if index + 2 < len(line) and line[index + 1] != "\\" and line[index + 2] == "'":
        return line[index:index + 3]
    if line.startswith("'\\", index):
        found = line.find("'", index + 2)
        if found != -1 and found - index <= 8:
            return line[index:found + 1]
    return ""


Lexer._code = _code  # type: ignore[method-assign]
