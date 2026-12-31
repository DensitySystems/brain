"""A list other screens can embed: move, type a few letters, see the match.

The box draws into a rectangle of the canvas. It does not open anything.
Enter and a bare Esc are left for the screen that owns the box.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TypeVar

from brain_cli.contracts import Canvas, InputEvent, Key, Paste, Scroll, Style, cells, char_cells

from .fuzzy import rank

T = TypeVar("T")


def accept(event: InputEvent) -> bool:
    """Enter, and not a chord. The screen decides what opening means."""
    return isinstance(event, Key) and event.name == "enter" and not (event.ctrl or event.alt)


def dismiss(event: InputEvent) -> bool:
    """Esc once the filter is already empty."""
    return isinstance(event, Key) and event.name == "esc" and not (event.ctrl or event.alt)


class ListBox:
    """`key` is the text a person matches and sees. `detail` sits on the right."""

    def __init__(
        self,
        items: Sequence[T] = (),
        *,
        key: Callable[[T], str] | None = None,
        detail: Callable[[T], str] | None = None,
        empty: str = "Nothing here.",
    ) -> None:
        self._key = key or (lambda item: str(item))
        self._detail = detail
        self.empty = empty
        self._items: list[T] = []
        self._query = ""
        self._cache: list[tuple[T, list[int]]] | None = None
        self.selected = 0
        self.scroll = 0
        self.view = 8
        self.set_items(items)

    @property
    def query(self) -> str:
        return self._query

    def set_items(self, items: Sequence[T]) -> None:
        self._items = list(items)
        self._cache = None
        self._clamp()

    def clear_query(self) -> None:
        self._query = ""
        self._cache = None
        self.selected = 0
        self.scroll = 0

    def ranked(self) -> list[tuple[T, list[int]]]:
        if self._cache is None:
            self._cache = rank(self._query, self._items, self._key)
        return self._cache

    def current(self) -> T | None:
        rows = self.ranked()
        if not rows:
            return None
        return rows[min(self.selected, len(rows) - 1)][0]

    def move(self, steps: int) -> None:
        count = len(self.ranked())
        if count:
            self.selected = (self.selected + steps) % count

    def key(self, event: InputEvent) -> bool:
        """True when the list used the key. False lets the screen have it."""
        if isinstance(event, Scroll):
            if event.lines:
                self.move(event.lines)
            return True
        if isinstance(event, Paste):
            piece = event.text.split("\n", 1)[0]
            if piece:
                self._query += piece
                self._restart()
            return True
        if not isinstance(event, Key) or event.ctrl or event.alt:
            return False
        typed = _typed(event)
        if typed is not None:
            self._query += typed
            self._restart()
            return True
        if event.name in ("backspace", "delete"):
            self._query = self._query[:-1]
            self._restart()
            return True
        if event.name == "up":
            self.move(-1)
            return True
        if event.name == "down":
            self.move(1)
            return True
        if event.name == "pageup":
            self._page(-1)
            return True
        if event.name == "pagedown":
            self._page(1)
            return True
        if event.name == "home":
            self.selected = 0
            return True
        if event.name == "end":
            count = len(self.ranked())
            self.selected = max(0, count - 1)
            return True
        if event.name == "esc" and self._query:
            self.clear_query()
            return True
        return False

    def draw(self, canvas: Canvas, top: int, left: int, rows: int, cols: int, *, title: str = "") -> None:
        """Paint one rectangle. A short window still gets the title or the filter."""
        if rows <= 0 or cols <= 0:
            return
        # The screen is given the whole canvas, which may still hold the last frame.
        canvas.fill(top, left, rows, cols)
        if rows == 1 or cols < 4:
            canvas.put(top, left, title or self._foot(), Style("text"))
            return
        title_rows = 1 if title else 0
        body = rows - title_rows - 1
        if body < 1:
            canvas.put(top, left, title, Style("accent", bold=True))
            canvas.put(top + rows - 1, left, self._foot(), Style("hint", dim=True))
            return
        self.view = body
        self._reveal()
        if title:
            canvas.put(top, left, title, Style("accent", bold=True))
        ranked = self.ranked()
        start = self.scroll
        for slot in range(body):
            y = top + title_rows + slot
            index = start + slot
            if index >= len(ranked):
                break
            item, positions = ranked[index]
            self._row(canvas, y, left, cols, item, positions, index == self.selected)
        if not ranked:
            note = "Nothing matches" if self._query else self.empty
            canvas.put(top + title_rows, left + 2, note, Style("hint", dim=True))
        canvas.put(top + rows - 1, left, self._foot(), Style("hint", dim=True))

    def _foot(self) -> str:
        if self._query:
            return "filter: " + self._query
        return f"{len(self.ranked())} shown"

    def _row(
        self,
        canvas: Canvas,
        y: int,
        left: int,
        cols: int,
        item: T,
        positions: list[int],
        selected: bool,
    ) -> None:
        if selected:
            canvas.fill(y, left, 1, cols, Style("select", block=True))
        style = Style("select", bold=True) if selected else Style("text")
        canvas.put(y, left, "> " if selected else "  ", style)
        label = self._key(item).replace("\n", " ")
        detail = self._detail(item).replace("\n", " ") if self._detail else ""
        room = cols - 2
        detail_cells = cells(detail)
        label_room = room
        # One space stays between the name and the time, or the time is dropped.
        if detail and detail_cells + 2 < room:
            label_room = room - detail_cells - 1
            canvas.put(y, left + cols - detail_cells, detail, Style("hint", dim=True))
        _paint(canvas, y, left + 2, label, positions, label_room, style, Style("accent", bold=True))

    def _restart(self) -> None:
        """The best match of a new query is the first row, as a person expects."""
        self._cache = None
        self.selected = 0
        self.scroll = 0

    def _clamp(self) -> None:
        count = len(self.ranked())
        self.selected = min(self.selected, max(0, count - 1))

    def _page(self, direction: int) -> None:
        count = len(self.ranked())
        if not count:
            return
        step = max(1, self.view)
        self.selected = max(0, min(count - 1, self.selected + direction * step))

    def _reveal(self) -> None:
        count = len(self.ranked())
        view = max(1, self.view)
        if not count:
            self.selected = 0
            self.scroll = 0
            return
        self.selected = min(self.selected, count - 1)
        if self.selected < self.scroll:
            self.scroll = self.selected
        elif self.selected >= self.scroll + view:
            self.scroll = self.selected - view + 1


def _typed(event: Key) -> str | None:
    if event.name == "space":
        return " "
    if len(event.name) != 1 or not event.name.isprintable():
        return None
    if event.shift and event.name.isalpha():
        return event.name.upper()
    return event.name


def _paint(
    canvas: Canvas,
    y: int,
    x: int,
    text: str,
    positions: list[int],
    width: int,
    style: Style,
    marked: Style,
) -> None:
    hot = set(positions)
    column = 0
    for index, ch in enumerate(text):
        if ch == "\n":
            ch = " "
        taken = char_cells(ch)
        if taken and column + taken > width:
            break
        canvas.put(y, x + column, ch, marked if index in hot else style)
        column += taken
