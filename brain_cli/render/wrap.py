"""Fit text to a terminal width without cutting a wide character in half."""

from __future__ import annotations

from brain_cli.contracts import PLAIN, Line, Span, Style, cells, char_cells

# Shown on a code row that continues, so the rest of the line is not mistaken for gone.
CONTINUATION = "\u21b5"
_MARK = Style("hint")


def clusters(text: str) -> list[str]:
    """Groups a base character with the zero-width marks that follow it."""
    out: list[str] = []
    buf = ""
    for ch in text:
        if buf and char_cells(ch) == 0:
            buf += ch
        else:
            if buf:
                out.append(buf)
            buf = ch
    if buf:
        out.append(buf)
    return out


def cut(text: str, width: int, mark: str = "...") -> str:
    """Fits, with the mark when shortened."""
    if width <= 0 or not text:
        return ""
    if cells(text) <= width:
        return text
    mark_w = cells(mark)
    if mark_w >= width:
        return _prefix(text, width)
    return _prefix(text, width - mark_w) + mark


def _prefix(text: str, width: int) -> str:
    out: list[str] = []
    used = 0
    for grapheme in clusters(text):
        need = cells(grapheme)
        if used + need > width:
            break
        out.append(grapheme)
        used += need
    return "".join(out)


def _merge(parts: list[tuple[str, Style]]) -> list[Span]:
    merged: list[Span] = []
    for text, style in parts:
        if not text:
            continue
        if merged and merged[-1][1] == style:
            merged[-1] = (merged[-1][0] + text, style)
        else:
            merged.append((text, style))
    return merged


def wrap(line: Line, width: int, hang: int = 0) -> list[Line]:
    """Wrap spans onto rows of at most `width` columns. Later rows start `hang` columns in.

    Breaks at spaces, except inside code, which keeps its spaces and splits only when a
    row is full. A cluster wider than the row stays whole.
    """
    if width < 1:
        return [()]
    hang = min(max(hang, 0), width - 1) if width > 1 else 0
    items: list[tuple[str, Style, bool]] = []
    for text, style in line:
        breakable = style.role != "code"
        for grapheme in clusters(text):
            items.append((grapheme, style, breakable and grapheme.isspace()))
    if not items:
        return [()]
    if len(line) == 1 and line[0][1] == PLAIN and hang == 0:
        return [((text[start:end], PLAIN),) for start, end in plain_layout(line[0][0], width)] or [()]

    tokens = _styled_tokens(items)
    rows: list[Line] = []
    index = 0
    count = len(tokens)
    while index < count:
        indent = hang if rows else 0
        if rows and tokens[index][0] == "space":
            index += 1
            continue
        parts: list[tuple[str, Style]] = [(" " * indent, PLAIN)] if indent else []
        used = indent
        row_start = index
        placed = False
        while index < count:
            kind, pieces, wide = tokens[index]
            if kind == "space":
                if not placed:
                    if not rows and not indent:
                        parts.extend(pieces)
                        used += wide
                        placed = True
                        index += 1
                        continue
                    index += 1
                    continue
                if used + wide <= width and _styled_word_fits(tokens, index, used + wide, width):
                    parts.extend(pieces)
                    used += wide
                    index += 1
                    continue
                break
            if used + wide <= width:
                parts.extend(pieces)
                used += wide
                placed = True
                index += 1
                continue
            if placed:
                break
            if indent and used == indent and wide <= width:
                parts = []
                used = 0
            for grapheme, style in pieces:
                need = cells(grapheme)
                if parts and used + need > width:
                    rows.append(tuple(_merge(parts)))
                    parts = [(" " * hang, PLAIN)] if hang and hang + need <= width else []
                    used = hang if parts else 0
                    if hang and not parts:
                        used = 0
                if used + need > width and not parts:
                    parts = [(grapheme, style)]
                    rows.append(tuple(parts))
                    parts = []
                    used = 0
                    continue
                parts.append((grapheme, style))
                used += need
            index += 1
            placed = False
            if parts:
                rows.append(tuple(_merge(parts)))
                parts = []
                used = 0
            break
        else:
            if parts:
                rows.append(tuple(_merge(_strip_trailing_space(parts, keep_all_space=not rows and row_start == 0))))
            continue
        if index == row_start:
            pieces = tokens[index][1]
            grapheme, style = pieces[0]
            rows.append(((grapheme, style),))
            index += 1
            continue
        if parts:
            rows.append(tuple(_merge(_strip_trailing_space(parts, keep_all_space=False))))
    return rows or [()]


def _strip_trailing_space(parts: list[tuple[str, Style]], keep_all_space: bool) -> list[tuple[str, Style]]:
    if keep_all_space or not any(not text.isspace() for text, _style in parts):
        return parts
    end = len(parts)
    while end > 0 and parts[end - 1][0].isspace():
        end -= 1
    return parts[:end]


def _styled_word_fits(tokens: list[tuple[str, list[tuple[str, Style]], int]], space_index: int, used: int, width: int) -> bool:
    look = space_index + 1
    while look < len(tokens) and tokens[look][0] == "space":
        look += 1
    if look >= len(tokens):
        return used <= width
    return used + tokens[look][2] <= width


def _styled_tokens(items: list[tuple[str, Style, bool]]) -> list[tuple[str, list[tuple[str, Style]], int]]:
    tokens: list[tuple[str, list[tuple[str, Style]], int]] = []
    kind: str | None = None
    pieces: list[tuple[str, Style]] = []
    wide = 0
    for grapheme, style, is_space in items:
        this = "space" if is_space else "word"
        need = cells(grapheme)
        if kind is None:
            kind, pieces, wide = this, [(grapheme, style)], need
        elif this == kind:
            pieces.append((grapheme, style))
            wide += need
        else:
            tokens.append((kind, pieces, wide))
            kind, pieces, wide = this, [(grapheme, style)], need
    if kind is not None:
        tokens.append((kind, pieces, wide))
    return tokens


def hard_rows(spans: list[Span], width: int, mark: str = CONTINUATION) -> list[Line]:
    """Cut code into rows. A row that continues ends with `mark`, which is not part of the code."""
    if width < 1:
        width = 1
    parts = [(text, style) for text, style in spans if text]
    if not parts:
        return [()]
    total = sum(cells(text) for text, _style in parts)
    if total <= width:
        return [tuple(_merge(parts))]
    mark_w = cells(mark)
    use_mark = mark_w < width
    room = width - mark_w if use_mark else width
    if room < 1:
        room = width
        use_mark = False
    graphemes: list[tuple[str, Style]] = []
    for text, style in parts:
        for grapheme in clusters(text):
            graphemes.append((grapheme, style))
    rows: list[Line] = []
    current: list[tuple[str, Style]] = []
    used = 0

    def flush(continued: bool) -> None:
        nonlocal current, used
        merged = _merge(current)
        if continued and use_mark and merged:
            merged.append((mark, _MARK))
        rows.append(tuple(merged) if merged else ())
        current = []
        used = 0

    for grapheme, style in graphemes:
        need = cells(grapheme)
        if current and used + need > room:
            flush(True)
        if not current and need > room:
            current.append((grapheme, style))
            flush(False)
            continue
        current.append((grapheme, style))
        used += need
    if current:
        flush(False)
    return rows or [()]


def plain_rows(text: str, width: int) -> list[str]:
    """Word-wrap plain text. Rows joined with the dropped break spaces rebuild nothing;
    use `plain_layout` when the source offsets matter.
    """
    return [text[start:end] for start, end in plain_layout(text, width)]


def plain_layout(text: str, width: int) -> list[tuple[int, int]]:
    """Source slices for each visual row. Gaps are spaces dropped at a break."""
    if width < 1 or not text:
        return []
    tokens = _tokens(text)
    rows: list[tuple[int, int]] = []
    index = 0
    count = len(tokens)
    while index < count:
        if rows and tokens[index][0] == "space":
            index += 1
            continue
        used = 0
        row_start: int | None = None
        row_end: int | None = None
        start_index = index
        while index < count:
            kind, start, end, wide = tokens[index]
            if kind == "space":
                if row_start is None:
                    if not rows:
                        row_start = start
                        row_end = end
                        used += wide
                        index += 1
                        continue
                    index += 1
                    continue
                if used + wide <= width and _next_word_fits(tokens, index, used + wide, width):
                    used += wide
                    index += 1
                    continue
                break
            if used + wide <= width:
                if row_start is None:
                    row_start = start
                row_end = end
                used += wide
                index += 1
                continue
            if row_start is not None:
                break
            # One word longer than the row: split on clusters, never on a wide character.
            for piece_start, piece_end in _split_word(text, start, end, width):
                rows.append((piece_start, piece_end))
            index += 1
            row_start = None
            break
        if row_start is not None and row_end is not None and row_end > row_start:
            rows.append((row_start, row_end))
        elif index == start_index:
            kind, start, end, _wide = tokens[index]
            rows.append((start, end if end > start else start + 1))
            index += 1
    return rows


def _next_word_fits(tokens: list[tuple[str, int, int, int]], space_index: int, used_after_space: int, width: int) -> bool:
    look = space_index + 1
    while look < len(tokens) and tokens[look][0] == "space":
        look += 1
    if look >= len(tokens):
        return used_after_space <= width
    return used_after_space + tokens[look][3] <= width


def _split_word(text: str, start: int, end: int, width: int) -> list[tuple[int, int]]:
    rows: list[tuple[int, int]] = []
    cursor = start
    while cursor < end:
        used = 0
        last = cursor
        for grapheme in clusters(text[cursor:end]):
            need = cells(grapheme)
            if used + need > width and last > cursor:
                break
            used += need
            last += len(grapheme)
            if used >= width:
                break
        if last == cursor:
            grapheme = clusters(text[cursor:end])[0]
            last = cursor + len(grapheme)
        rows.append((cursor, last))
        cursor = last
    return rows


def _tokens(text: str) -> list[tuple[str, int, int, int]]:
    """(kind, start, end, columns) runs of spaces or of everything else."""
    tokens: list[tuple[str, int, int, int]] = []
    index = 0
    kind: str | None = None
    start = 0
    wide = 0
    for grapheme in clusters(text):
        end = index + len(grapheme)
        this = "space" if grapheme.isspace() else "word"
        need = cells(grapheme)
        if kind is None:
            kind, start, wide = this, index, need
        elif this == kind:
            wide += need
        else:
            tokens.append((kind, start, index, wide))
            kind, start, wide = this, index, need
        index = end
    if kind is not None:
        tokens.append((kind, start, index, wide))
    return tokens
