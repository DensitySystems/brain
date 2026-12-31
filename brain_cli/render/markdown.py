"""Turn an answer into lines while it is still arriving.

Only the open block is rebuilt when more text shows up. Lines above it stay as they
were. An unclosed fence is already code. An unclosed `**` stays two stars, because a
bold that never closes would be the wrong reading.
"""

from __future__ import annotations

import re

from brain_cli.contracts import PLAIN, Line, Span, Style, cells

from brain_cli.render.highlight import Lexer
from brain_cli.render.wrap import CONTINUATION, cut, hard_rows, plain_layout, wrap

_FENCE_OPEN = re.compile(r"^( {0,3})(`{3,}|~{3,})(.*)$")
_HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(\S.*?)\s*#*\s*$")
_RULE = re.compile(r"^ {0,3}([-*_])(?:\s*\1){2,}\s*$")
_QUOTE = re.compile(r"^ {0,3}>(.*)$")
_ITEM = re.compile(r"^( *)([-*+]|\d{1,9}[.)])\s+(.*)$")
_SPECIAL = re.compile(r"[*_`\[\]]|https?://")

_HEAD = Style("head", bold=True)
_HINT = Style("hint", dim=True)
_CODE = Style("code")


class _Plain:
    """Greedy rows for a paragraph with no markup. Appending does not redo earlier rows."""

    def __init__(self) -> None:
        self.source = ""
        self.width = 0
        self.rows: list[Line] = []
        self.tail = ""

    def reset(self) -> None:
        self.source = ""
        self.width = 0
        self.rows = []
        self.tail = ""

    def lines_for(self, source: str, width: int) -> list[Line]:
        if width != self.width or not source.startswith(self.source):
            self.width = width
            self.source = ""
            self.rows = []
            self.tail = ""
        self.tail += source[len(self.source):]
        self.source = source
        self._commit()
        if not self.tail:
            return list(self.rows)
        return self.rows + [((self.tail[start:end], PLAIN),) for start, end in plain_layout(self.tail, self.width)]

    def _commit(self) -> None:
        layout = plain_layout(self.tail, self.width)
        if len(layout) <= 1:
            return
        for start, end in layout[:-1]:
            self.rows.append(((self.tail[start:end], PLAIN),))
        self.tail = self.tail[layout[-1][0]:]


class Markdown:
    def __init__(self, width: int) -> None:
        self._width = max(1, width)
        self._closed: list[tuple] = []
        self._frozen: list[Line] = []
        self._gap = False
        self._mode = "none"
        self._pending = ""
        self._para: list[str] = []
        self._fence_char = "`"
        self._fence_n = 3
        self._fence_lang = ""
        self._fence_body = ""
        self._fence_visual: list[Line] = []
        self._lexer: Lexer | None = None
        self._quote: list[str] = []
        self._list: list[str] = []
        self._hold = ""
        self._header: list[str] = []
        self._rows: list[list[str]] = []
        self._plain = _Plain()
        self._cache: list[Line] | None = None

    def feed(self, text: str) -> None:
        if not text:
            return
        self._cache = None
        data = self._pending + text.replace("\r\n", "\n").replace("\r", "\n")
        lines = data.split("\n")
        self._pending = lines.pop()
        for line in lines:
            self._complete(line)

    def lines(self) -> list[Line]:
        if self._cache is None:
            self._cache = self._open_lines()
        if not self._cache:
            return list(self._frozen)
        return self._frozen + self._cache

    def resize(self, width: int) -> None:
        self._width = max(1, width)
        self._frozen = []
        for block in self._closed:
            self._frozen.extend(_render_block(block, self._width))
        if self._mode == "fence":
            self._rebuild_fence()
        self._plain.reset()
        self._cache = None

    def _complete(self, line: str) -> None:
        if self._mode == "fence":
            if _fence_close(line, self._fence_char, self._fence_n):
                self._finish_fence()
            else:
                self._add_code_line(line)
            return
        if self._mode == "table?":
            if _is_separator(line):
                self._header = _split_row(self._hold)
                self._rows = []
                self._hold = ""
                self._mode = "table"
            else:
                held = self._hold
                self._hold = ""
                self._mode = "none"
                self._complete(held)
                self._complete(line)
            return
        if self._mode == "table":
            if line.strip() == "":
                self._finish()
                self._gap = True
            elif "|" in line:
                self._rows.append(_split_row(line))
            else:
                self._finish()
                self._complete(line)
            return
        if self._mode == "quote":
            inner = _strip_quote(line)
            if inner is not None:
                self._quote.append(inner)
                return
            if line.strip() == "":
                self._finish()
                self._gap = True
                return
            self._finish()
            self._complete(line)
            return
        if self._mode == "list":
            if line.strip() == "":
                self._finish()
                self._gap = True
                return
            if _ITEM.match(line) or (line.startswith(" ") and line.strip()):
                self._list.append(line)
                return
            self._finish()
            self._complete(line)
            return
        if self._mode == "para":
            if line.strip() == "":
                self._finish()
                self._gap = True
                return
            kind = _starts(line)
            if kind:
                self._finish()
                self._complete(line)
                return
            self._para.append(line)
            return
        if line.strip() == "":
            self._gap = True
            return
        self._begin(line)

    def _begin(self, line: str) -> None:
        fence = _fence_open(line)
        if fence:
            self._open_gap()
            self._mode = "fence"
            self._fence_char = fence.group(2)[0]
            self._fence_n = len(fence.group(2))
            info = fence.group(3).strip()
            self._fence_lang = info.split()[0] if info else ""
            self._fence_body = ""
            self._fence_visual = []
            self._lexer = Lexer(self._fence_lang)
            return
        heading = _HEADING.match(line)
        if heading:
            self._push(("heading", heading.group(2)))
            return
        if _RULE.match(line):
            self._push(("rule",))
            return
        quoted = _strip_quote(line)
        if quoted is not None:
            self._open_gap()
            self._mode = "quote"
            self._quote = [quoted]
            return
        if _ITEM.match(line):
            self._open_gap()
            self._mode = "list"
            self._list = [line]
            return
        if "|" in line and not _is_separator(line):
            self._open_gap()
            self._mode = "table?"
            self._hold = line
            return
        self._open_gap()
        self._mode = "para"
        self._para = [line]
        self._plain.reset()

    def _open_gap(self) -> None:
        if self._gap and self._frozen:
            self._frozen.append(())
            self._closed.append(("blank",))
        self._gap = False

    def _finish(self) -> None:
        mode = self._mode
        self._mode = "none"
        if mode == "para":
            segments = _segments(self._para, last_incomplete=False)
            self._para = []
            self._plain.reset()
            if any(segments):
                self._push(("para", tuple(segments)))
        elif mode == "quote":
            inner = "\n".join(self._quote)
            self._quote = []
            self._push(("quote", inner))
        elif mode == "list":
            lines = self._list
            self._list = []
            if lines:
                self._push(("list", tuple(lines)))
        elif mode == "table":
            header, rows = self._header, self._rows
            self._header, self._rows = [], []
            if header:
                self._push(("table", tuple(header), tuple(tuple(row) for row in rows)))
        elif mode == "table?":
            held = self._hold
            self._hold = ""
            if held:
                self._push(("para", (_segments([held], last_incomplete=False)[0],)))

    def _finish_fence(self) -> None:
        lang, body = self._fence_lang, self._fence_body
        self._mode = "none"
        self._lexer = None
        self._fence_visual = []
        self._fence_body = ""
        self._push(("fence", lang, body))

    def _add_code_line(self, line: str) -> None:
        assert self._lexer is not None
        spans = self._lexer.feed_line(line)
        self._fence_body += line + "\n"
        self._fence_visual.extend(hard_rows(spans, self._width))

    def _rebuild_fence(self) -> None:
        self._lexer = Lexer(self._fence_lang)
        self._fence_visual = []
        if not self._fence_body:
            return
        lines = self._fence_body.split("\n")
        if self._fence_body.endswith("\n"):
            lines.pop()
        for line in lines:
            assert self._lexer is not None
            self._fence_visual.extend(hard_rows(self._lexer.feed_line(line), self._width))

    def _push(self, block: tuple) -> None:
        self._open_gap()
        rendered = _render_block(block, self._width)
        if not rendered and block[0] not in {"rule", "fence", "para"}:
            return
        self._frozen.extend(rendered)
        self._closed.append(block)

    def _open_lines(self) -> list[Line]:
        pending = self._pending
        if self._mode == "fence":
            rows = list(self._fence_visual)
            if pending:
                # A closing fence counts only once its line has ended. Until then it is code.
                lexer = self._lexer.clone() if self._lexer else Lexer(self._fence_lang)
                rows.extend(hard_rows(lexer.feed_line(pending), self._width))
            elif not rows and not self._fence_body and not pending:
                return []
            return rows
        if self._mode == "table?":
            return _show_pending_para([self._hold] if self._hold else [], pending, self._width, self._plain)
        if self._mode == "table":
            header = self._header
            rows = list(self._rows)
            if pending and "|" in pending and not _is_separator(pending):
                rows.append(_split_row(pending))
            return _render_table(header, rows, self._width)
        if self._mode == "quote":
            lines = list(self._quote)
            extra = _strip_quote(pending) if pending else None
            if extra is not None:
                lines.append(extra)
            elif pending:
                lines.append(pending)
            return _render_block(("quote", "\n".join(lines)), self._width)
        if self._mode == "list":
            lines = list(self._list)
            if pending:
                lines.append(pending)
            return _render_block(("list", tuple(lines)), self._width) if lines else []
        if self._mode == "para":
            return _show_pending_para(self._para, pending, self._width, self._plain)
        if pending:
            if _fence_open(pending) and pending == _fence_open(pending).group(0):
                return []
            return _show_pending_para([], pending, self._width, self._plain)
        return []


def render(text: str, width: int) -> list[Line]:
    document = Markdown(width)
    document.feed(text)
    return document.lines()


def _show_pending_para(lines: list[str], pending: str, width: int, plain: _Plain) -> list[Line]:
    source_lines = list(lines)
    incomplete = bool(pending)
    if pending:
        source_lines.append(pending)
    if not source_lines:
        return []
    segments = _segments(source_lines, last_incomplete=incomplete)
    return _render_segments(segments, width, plain if len(segments) == 1 else None)


def _segments(lines: list[str], last_incomplete: bool) -> list[str]:
    segments: list[str] = []
    buf: list[str] = []
    for index, line in enumerate(lines):
        incomplete = last_incomplete and index == len(lines) - 1
        body = line
        hard = False
        if not incomplete:
            if body.endswith("  "):
                body = body[:-2]
                hard = True
            elif body.endswith("\\") and body != "\\":
                body = body[:-1]
                hard = True
        buf.append(body)
        if hard:
            segments.append(" ".join(buf))
            buf = []
    if buf:
        segments.append(" ".join(buf))
    return segments


def _render_segments(segments: list[str], width: int, plain: _Plain | None) -> list[Line]:
    rows: list[Line] = []
    last = len(segments) - 1
    for index, segment in enumerate(segments):
        if segment == "":
            continue
        if plain is not None and index == last and not _SPECIAL.search(segment):
            rows.extend(plain.lines_for(segment, width))
        elif not _SPECIAL.search(segment):
            rows.extend(wrap(((segment, PLAIN),), width))
        else:
            rows.extend(wrap(tuple(_inline(segment)), width))
    return rows


def _render_block(block: tuple, width: int) -> list[Line]:
    kind = block[0]
    if kind == "blank":
        return [()]
    if kind == "heading":
        return wrap(tuple(_styled(_inline(block[1]), bold=True, role="head")), width)
    if kind == "rule":
        return [(("─" * width, _HINT),)]
    if kind == "para":
        return _render_segments(list(block[1]), width, None)
    if kind == "fence":
        return _fence_rows(block[1], block[2], width)
    if kind == "quote":
        return _quote_rows(block[1], width)
    if kind == "list":
        return _list_rows(list(block[1]), width)
    if kind == "table":
        return _render_table(list(block[1]), [list(row) for row in block[2]], width)
    return []


def _styled(spans: list[Span], bold: bool = False, role: str | None = None) -> list[Span]:
    out: list[Span] = []
    for text, style in spans:
        out.append((text, Style(
            role or style.role,  # type: ignore[arg-type]
            bold=style.bold or bold,
            dim=style.dim,
            italic=style.italic,
            underline=style.underline,
            reverse=style.reverse,
            link=style.link,
            block=style.block,
        )))
    return out


def _fence_rows(language: str, body: str, width: int) -> list[Line]:
    lexer = Lexer(language)
    if body == "":
        return []
    lines = body.split("\n")
    if body.endswith("\n"):
        lines.pop()
    rows: list[Line] = []
    for line in lines:
        rows.extend(hard_rows(lexer.feed_line(line), width))
    return rows


def _quote_rows(inner: str, width: int) -> list[Line]:
    if width < 3:
        return render(inner, width)
    inner_lines = render(inner, width - 2) if inner else [()]
    if not inner_lines:
        inner_lines = [()]
    return [(("> ", _HINT),) + line for line in inner_lines]


def _list_rows(lines: list[str], width: int) -> list[Line]:
    return _items(_parse_items(lines), width)


def _parse_items(lines: list[str]) -> list[_Item]:
    root: list[_Item] = []
    stack: list[tuple[int, list[_Item]]] = [(-1, root)]
    current: _Item | None = None
    for line in lines:
        matched = _ITEM.match(line)
        if matched:
            indent = len(matched.group(1))
            raw = matched.group(2)
            marker = (raw[:-1] + ". ") if raw[-1] in ".)" else "- "
            if raw in "-*+":
                marker = "- "
            item = _Item(indent, marker, [matched.group(3)], [])
            while len(stack) > 1 and stack[-1][0] >= indent:
                stack.pop()
            stack[-1][1].append(item)
            stack.append((indent, item.children))
            current = item
            continue
        if current is not None:
            current.text.append(line.strip())
    return root


class _Item:
    def __init__(self, indent: int, marker: str, text: list[str], children: list[_Item]) -> None:
        self.indent = indent
        self.marker = marker
        self.text = text
        self.children = children


def _items(items: list[_Item], width: int) -> list[Line]:
    rows: list[Line] = []
    for item in items:
        indent = item.indent if item.indent < width // 2 else max(0, width // 2 - 2)
        prefix = (" " * indent) + item.marker
        if cells(prefix) >= width:
            prefix = cut(prefix, max(1, width - 1), "")
        hang = cells(prefix)
        segments = _segments(item.text, last_incomplete=False)
        first = True
        for segment in segments or [""]:
            spans = _inline(segment) if segment else []
            if first:
                line: Line = ((prefix, PLAIN),) + tuple(spans)
                first = False
            else:
                line = ((" " * hang, PLAIN),) + tuple(spans)
            rows.extend(wrap(line, width, hang))
        rows.extend(_items(item.children, width))
    return rows


def _render_table(header: list[str], rows: list[list[str]], width: int) -> list[Line]:
    if not header:
        return []
    count = max([len(header), *[len(row) for row in rows]] or [0])
    header = header + [""] * (count - len(header))
    body = [row + [""] * (count - len(row)) for row in rows]
    if width < 40:
        return _stack(header, body, width)
    natural = [max([cells(header[i]), *[cells(row[i]) for row in body]]) for i in range(count)]
    fitted = _fit(natural, width)
    if fitted is None:
        return _stack(header, body, width)
    out = _table_row(header, fitted, _HEAD)
    out.append((_rule_bar(fitted),))
    for row in body:
        out.extend(_table_row(row, fitted, PLAIN))
    return out


def _fit(natural: list[int], width: int) -> list[int] | None:
    widths = list(natural)
    if _table_width(widths) <= width:
        return widths
    guard = 0
    while _table_width(widths) > width and guard < 100000:
        guard += 1
        widest = max(range(len(widths)), key=lambda i: (widths[i], -i))
        if widths[widest] <= 1:
            return None
        widths[widest] -= 1
    return widths


def _table_width(widths: list[int]) -> int:
    return 1 + sum(wide + 3 for wide in widths)


def _rule_bar(widths: list[int]) -> Span:
    pieces = ["|"]
    for wide in widths:
        pieces.append("-" * (wide + 2))
        pieces.append("|")
    return ("".join(pieces), _HINT)


def _table_row(cells_text: list[str], widths: list[int], style: Style) -> list[Line]:
    wrapped = [_cell_lines(text, wide) for text, wide in zip(cells_text, widths)]
    height = max(len(lines) for lines in wrapped) if wrapped else 1
    out: list[Line] = []
    for level in range(height):
        parts: list[Span] = [("|", PLAIN)]
        for lines, wide in zip(wrapped, widths):
            bit = lines[level] if level < len(lines) else ""
            parts.append((" " + _pad(bit, wide) + " ", style))
            parts.append(("|", PLAIN))
        out.append(tuple(parts))
    return out


def _cell_lines(text: str, width: int) -> list[str]:
    if width <= 0:
        return [""]
    rows = wrap(((text, PLAIN),), width)
    return ["".join(piece for piece, _style in row) for row in rows] or [""]


def _pad(text: str, width: int) -> str:
    gap = width - cells(text)
    if gap < 0:
        return cut(text, width, "")
    return text + (" " * gap)


def _stack(header: list[str], rows: list[list[str]], width: int) -> list[Line]:
    out: list[Line] = []
    data = rows or [header]
    labels = header if rows else [""] * len(header)
    for row_index, row in enumerate(data):
        if row_index:
            out.append(())
        for label, cell in zip(labels, row):
            text = f"{label}: {cell}".strip() if label else cell
            if text:
                out.extend(wrap(tuple(_inline(text)), width))
    return out


def _inline(text: str) -> list[Span]:
    spans: list[Span] = []
    literal: list[str] = []

    def flush() -> None:
        if literal:
            spans.append(("".join(literal), PLAIN))
            literal.clear()

    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char == "`":
            size = 1
            while index + size < length and text[index + size] == "`":
                size += 1
            end = text.find("`" * size, index + size)
            if end != -1:
                flush()
                content = text[index + size:end]
                if len(content) >= 2 and content.startswith(" ") and content.endswith(" ") and not content.isspace():
                    content = content[1:-1]
                spans.append((content, _CODE))
                index = end + size
                continue
        if char == "[":
            link = _link(text, index)
            if link is not None:
                flush()
                spans.extend(link[0])
                index = link[1]
                continue
        if text.startswith("**", index) or text.startswith("__", index):
            marker = text[index:index + 2]
            end = _closer(text, index, marker)
            if end is not None:
                flush()
                spans.extend(_paint(_inline(text[index + 2:end]), bold=True))
                index = end + 2
                continue
        if char in "*_":
            end = _closer(text, index, char)
            if end is not None:
                flush()
                spans.extend(_paint(_inline(text[index + 1:end]), italic=True))
                index = end + 1
                continue
        if text.startswith("https://", index) or text.startswith("http://", index):
            end = index
            while end < length and text[end] not in " \t\n<>":
                end += 1
            url = text[index:end]
            while url and url[-1] in ".,;:!?":
                url = url[:-1]
                end -= 1
            if len(url) > len("https://"):
                flush()
                spans.append((url, Style("link", underline=True, link=url)))
                index = end
                continue
        literal.append(char)
        index += 1
    flush()
    return spans or []


def _paint(spans: list[Span], bold: bool = False, italic: bool = False) -> list[Span]:
    painted: list[Span] = []
    for text, style in spans:
        painted.append((text, Style(
            style.role,
            bold=style.bold or bold,
            dim=style.dim,
            italic=style.italic or italic,
            underline=style.underline,
            reverse=style.reverse,
            link=style.link,
            block=style.block,
        )))
    return painted


def _closer(text: str, index: int, marker: str) -> int | None:
    start = index + len(marker)
    if start >= len(text):
        return None
    end = text.find(marker, start)
    if end == -1 or end == start:
        return None
    if marker[0] == "_":
        prev = text[index - 1] if index else " "
        nxt = text[end + len(marker)] if end + len(marker) < len(text) else " "
        if prev.isalnum() or nxt.isalnum():
            return None
    return end


def _link(text: str, index: int) -> tuple[list[Span], int] | None:
    close = text.find("]", index + 1)
    if close <= index + 1 or close + 1 >= len(text) or text[close + 1] != "(":
        return None
    end = text.find(")", close + 2)
    if end == -1:
        return None
    label = text[index + 1:close]
    url = text[close + 2:end].strip()
    spans = _inline(label)
    if not spans:
        return None
    if url.startswith("http://") or url.startswith("https://"):
        spans = [(piece, Style("link", bold=style.bold, italic=style.italic, underline=True, link=url)) for piece, style in spans]
    else:
        spans = [(piece, Style("link", bold=style.bold, italic=style.italic, underline=True)) for piece, style in spans]
    return spans, end + 1


def _fence_open(line: str) -> re.Match[str] | None:
    matched = _FENCE_OPEN.match(line)
    if not matched:
        return None
    if matched.group(2)[0] == "`" and "`" in matched.group(3):
        return None
    return matched


def _fence_close(line: str, char: str, count: int) -> bool:
    pattern = re.compile(r"^ {0,3}" + re.escape(char) + r"{" + str(count) + r",}\s*$")
    return pattern.match(line) is not None


def _strip_quote(line: str) -> str | None:
    matched = _QUOTE.match(line)
    if not matched:
        return None
    rest = matched.group(1)
    if rest.startswith(" "):
        rest = rest[1:]
    return rest


def _starts(line: str) -> str:
    if _fence_open(line):
        return "fence"
    if _HEADING.match(line):
        return "heading"
    if _RULE.match(line):
        return "rule"
    if _strip_quote(line) is not None:
        return "quote"
    if _ITEM.match(line):
        return "list"
    return ""


def _is_separator(line: str) -> bool:
    cells_text = _split_row(line)
    if not cells_text or "|" not in line:
        return False
    return all(re.fullmatch(r":?-{3,}:?", cell.strip() or "") for cell in cells_text)


def _split_row(line: str) -> list[str]:
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|"):
        text = text[:-1]
    return [cell.strip() for cell in text.split("|")]


