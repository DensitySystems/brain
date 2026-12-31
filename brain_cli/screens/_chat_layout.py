"""Wrap chat text. A finished line does not change when later text arrives.

Wrapping is per line, so appending to the last line, or adding a new one,
cannot change any line that already ended in a newline.
"""

from __future__ import annotations

from brain_cli.contracts import cells, char_cells

_MARKERS = ("TOOL ", "<<<FILE>>>", "<<<OLD>>>", "<<<NEW>>>", "<<<END>>>")
_BODIES = ("<<<FILE>>>", "<<<OLD>>>", "<<<NEW>>>")


def fit_end(text: str, width: int) -> int:
    """How many characters fit in width columns. A wide one is never split."""
    used = 0
    last = 0
    for index, ch in enumerate(text):
        wide = char_cells(ch)
        if wide and used + wide > width:
            return last
        used += wide
        last = index + 1
    return last


def wrap_line(text: str, width: int) -> list[str]:
    """Wrap one line on spaces. An empty line stays one empty line."""
    width = max(1, width)
    if text == "":
        return [""]
    lines: list[str] = []
    rest = text
    while rest:
        if cells(rest) <= width:
            lines.append(rest)
            break
        cut = fit_end(rest, width)
        if cut <= 0:
            cut = 1
        space = rest.rfind(" ", 0, cut)
        if space > 0:
            lines.append(rest[:space])
            rest = rest[space + 1:]
        else:
            lines.append(rest[:cut])
            rest = rest[cut:]
    return lines or [""]


def hard_wrap(text: str, width: int) -> list[str]:
    """Wrap code. Spaces stay, so the line copies back."""
    width = max(1, width)
    if text == "":
        return [""]
    lines: list[str] = []
    rest = text
    while rest:
        if cells(rest) <= width:
            lines.append(rest)
            break
        cut = fit_end(rest, width)
        if cut <= 0:
            cut = 1
        lines.append(rest[:cut])
        rest = rest[cut:]
    return lines or [""]


def render_message(text: str, width: int) -> list[tuple[str, str]]:
    """(kind, line) for one answer. kind is text, head, or code.

    Fence lines are not shown. A fence that is still open is already code.
    """
    width = max(1, width)
    if text == "":
        return []
    rows: list[tuple[str, str]] = []
    code = False
    parts = text.split("\n")
    if text.endswith("\n"):
        parts.pop()
    for line in parts:
        if line.strip().startswith("```"):
            code = not code
            continue
        if code:
            rows.extend(("code", piece) for piece in hard_wrap(line, width))
            continue
        if line.startswith("#"):
            marks, _, rest = line.partition(" ")
            if marks and set(marks) == {"#"} and rest:
                rows.extend(("head", piece) for piece in wrap_line(rest, width))
                continue
        rows.extend(("text", piece) for piece in wrap_line(line, width))
    return rows


def shorten(text: str, width: int, mark: str = "...") -> str:
    """Fit text in width columns. The mark is kept when something was cut."""
    width = max(0, width)
    if cells(text) <= width:
        return text
    if mark and cells(mark) < width:
        room = width - cells(mark)
        return text[:fit_end(text, room)] + mark
    return text[:fit_end(text, width)]


class MarkerGate:
    """Drop a TOOL line or a file body. A marker split across pieces never flashes.

    Only the start of a line can be a marker, so a sentence that mentions one
    stays. A short prefix is held until the next piece shows it is not a marker.
    """

    def __init__(self) -> None:
        self._hold = ""
        self._drop_line = False
        self._drop_body = False
        self._line_start = True

    def reset(self) -> None:
        self.__init__()

    def feed(self, piece: str) -> str:
        data = self._hold + piece
        self._hold = ""
        out: list[str] = []
        index = 0
        while index < len(data):
            if self._drop_body:
                end = data.find("<<<END>>>", index)
                if end < 0:
                    self._hold = _marker_suffix(data[index:])
                    return "".join(out)
                index = end + len("<<<END>>>")
                self._drop_body = False
                self._line_start = True
                continue
            if self._drop_line:
                end = data.find("\n", index)
                if end < 0:
                    return "".join(out)
                index = end + 1
                self._drop_line = False
                self._line_start = True
                continue
            if self._line_start:
                marker = _at(data, index)
                if marker:
                    if marker == "TOOL ":
                        self._drop_line = True
                        index += len(marker)
                        continue
                    if marker in _BODIES:
                        self._drop_body = True
                        index += len(marker)
                        continue
                    index += len(marker)
                    continue
                rest = data[index:]
                if _is_prefix(rest):
                    self._hold = rest
                    return "".join(out)
            ch = data[index]
            out.append(ch)
            index += 1
            self._line_start = ch == "\n"
        return "".join(out)

    def flush(self) -> str:
        """Give back a held prefix once the answer has ended."""
        if self._drop_line or self._drop_body:
            self._hold = ""
            return ""
        held, self._hold = self._hold, ""
        return held


def visible_answer(text: str) -> str:
    """The answer a person may see. Markers and file bodies are gone."""
    gate = MarkerGate()
    return gate.feed(text) + gate.flush()


def _at(data: str, index: int) -> str:
    for marker in _MARKERS:
        if data.startswith(marker, index):
            return marker
    return ""


def _is_prefix(text: str) -> bool:
    return bool(text) and any(marker.startswith(text) and len(text) < len(marker) for marker in _MARKERS)


def _marker_suffix(text: str) -> str:
    limit = min(len(text), len("<<<END>>>") - 1)
    for size in range(limit, 0, -1):
        if "<<<END>>>".startswith(text[-size:]):
            return text[-size:]
    return ""
