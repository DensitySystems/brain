"""One line of roles, as the terminal should print it.

No colour means no codes at all: a dumb terminal and a pipe stay plain.
"""

from __future__ import annotations

from ..contracts import Line, Style, clean
from ..ui.theme import Theme

# Headings, the name and a failure stay heavy, and a link stays underlined,
# so a gray theme can still tell them apart.
_BOLD = frozenset({"head", "brand", "error", "warn", "select"})
_UNDERLINE = frozenset({"link", "error", "ok"})

# xterm's sixteen. Lower index wins a tie.
_PAL16: tuple[tuple[int, int, int], ...] = (
    (0, 0, 0), (205, 0, 0), (0, 205, 0), (205, 205, 0),
    (0, 0, 238), (205, 0, 205), (0, 205, 205), (229, 229, 229),
    (127, 127, 127), (255, 0, 0), (0, 255, 0), (255, 255, 0),
    (92, 92, 255), (255, 0, 255), (0, 255, 255), (255, 255, 255),
)
_LEVELS = (0, 95, 135, 175, 215, 255)


def palette(depth: int) -> tuple[tuple[int, int, int], ...]:
    if depth == 16:
        return _PAL16
    colours = list(_PAL16)
    for red in _LEVELS:
        for green in _LEVELS:
            for blue in _LEVELS:
                colours.append((red, green, blue))
    for step in range(24):
        gray = 8 + step * 10
        colours.append((gray, gray, gray))
    return tuple(colours)


def _rgb(colour: str) -> tuple[int, int, int]:
    red, green, blue = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return red, green, blue


def nearest(colour: str, depth: int) -> int:
    """Index of the closest colour in the 16- or 256-colour set."""
    red, green, blue = _rgb(colour)
    best_at, best = 0, 1 << 30
    for index, (r, g, b) in enumerate(palette(depth)):
        distance = (red - r) ** 2 + (green - g) ** 2 + (blue - b) ** 2
        if distance < best:
            best_at, best = index, distance
    return best_at


def _sgr16(index: int, background: bool) -> str:
    if index < 8:
        return str((40 if background else 30) + index)
    return str((100 if background else 90) + (index - 8))


def _codes(style: Style, fg: str, bg: str, depth: str) -> str:
    parts: list[str] = []
    if style.bold or style.role in _BOLD:
        parts.append("1")
    if style.dim:
        parts.append("2")
    if style.italic:
        parts.append("3")
    if style.underline or style.role in _UNDERLINE:
        parts.append("4")
    if style.reverse:
        parts.append("7")
    if depth == "24":
        parts.append("38;2;%d;%d;%d" % _rgb(fg))
        if bg:
            parts.append("48;2;%d;%d;%d" % _rgb(bg))
    elif depth == "256":
        parts.append(f"38;5;{nearest(fg, 256)}")
        if bg:
            parts.append(f"48;5;{nearest(bg, 256)}")
    else:
        parts.append(_sgr16(nearest(fg, 16), False))
        if bg:
            parts.append(_sgr16(nearest(bg, 16), True))
    return ";".join(parts)


def _link(url: str) -> str:
    # A reply must not be able to close the link and write its own codes.
    url = clean(url)
    if url.startswith("https://") or url.startswith("http://"):
        return url
    return ""


def ansi(line: Line, theme: Theme) -> str:
    chunks: list[str] = []
    for text, style in line:
        shown = clean(text)
        if not shown:
            continue
        if not theme.coloured:
            chunks.append(shown)
            continue
        fg, bg = theme.colour(style.role)
        if style.block and not bg:
            bg = theme.background
        link = _link(style.link)
        if link:
            chunks.append(f"\x1b]8;;{link}\x1b\\")
        chunks.append(f"\x1b[{_codes(style, fg, bg, theme.depth)}m{shown}\x1b[0m")
        if link:
            chunks.append("\x1b]8;;\x1b\\")
    return "".join(chunks)
