"""The screen where one key allows a file change, or refuses it."""

from __future__ import annotations

from brain_cli.contracts import PLAIN, Answer, Canvas, Change, InputEvent, Key, Paste, Scroll, Style, cells
from brain_cli.render.diff import canonical, fit, headline, next_mode, render, summary

_MODE_ROLE = {"ask": "hint", "write": "ok", "read-only": "warn"}


class Approve:
    """Shows the change. y writes it, n and esc refuse, a allows the rest, shift+tab switches."""

    name = "approve"

    def __init__(self) -> None:
        self.change: Change | None = None
        self.mode = "ask"
        self.answer: Answer | None = None
        self.at = 0
        self.note = ""
        self.view_rows = 8

    def enter(self, app: object, **kwargs: object) -> None:
        change = kwargs.get("change")
        self.change = change if isinstance(change, Change) else None
        given = kwargs.get("mode")
        if given is None and hasattr(app, "context"):
            given = app.context.settings.get("changes.mode")
        self.mode = canonical(given)
        self.answer = None
        self.at = 0
        self.note = ""

    def draw(self, canvas: Canvas, app: object) -> None:
        rows, cols = canvas.rows, canvas.cols
        if rows < 1 or cols < 1:
            return
        canvas.fill(0, 0, rows, cols)
        canvas.put(0, 0, fit(headline(self.change), cols), Style("head", bold=True))
        if rows == 1:
            return
        body = render(self.change, cols)
        height = max(0, rows - 3)
        self.view_rows = height or 1  # Page keys have no canvas, so they use the last window.
        top = _window(self.at, len(body), height)
        left = max(0, len(body) - (top + height)) if height else len(body)
        if rows >= 3:
            canvas.put_line(1, 0, _summary_line(self.change, self.mode, cols))
            for slot in range(height):
                index = top + slot
                if index >= len(body):
                    break
                canvas.put_line(2 + slot, 0, body[index])
        canvas.put(rows - 1, 0, fit(self._footer(cols, left), cols), Style("accent"))

    def key(self, event: InputEvent, app: object) -> bool:
        if isinstance(event, Scroll):
            self.at += event.lines
            self._clamp(len(render(self.change, 1)))
            return True
        if isinstance(event, Paste):
            return True
        if not isinstance(event, Key):
            return False
        if event.shift and event.name == "tab" and not event.ctrl and not event.alt:
            self.mode = next_mode(self.mode)
            self.note = ""
            return True
        if event.name in ("up", "down", "pageup", "pagedown") and not (event.ctrl or event.alt or event.shift):
            step = {"up": -1, "down": 1, "pageup": -self.view_rows, "pagedown": self.view_rows}[event.name]
            self.at += step
            self._clamp(len(render(self.change, 1)))
            return True
        letter = _letter(event)
        if letter == "y":
            return self._choose(app, "yes")
        if letter == "n":
            return self._choose(app, "no")
        if letter == "a":
            return self._choose(app, "always")
        if event.ctrl or event.alt or event.shift:
            return False
        if event.name == "enter":
            return self._choose(app, "yes")
        if event.name == "esc":
            self.answer = "no"
            return False
        return False

    def tick(self, app: object) -> bool:
        return False

    def hints(self, app: object) -> list[tuple[str, str]]:
        if self.mode == "read-only":
            return [("n", "close"), ("shift+tab", "switch")]
        if self.mode == "write":
            return [("n", "refuse this one"), ("shift+tab", "switch")]
        return [("y", "write it"), ("n", "refuse"), ("a", "allow the rest"), ("shift+tab", "switch")]

    def _choose(self, app: object, answer: Answer) -> bool:
        if self.mode == "read-only" and answer in ("yes", "always"):
            self.note = "Changes are not allowed."
            return True
        self.answer = answer
        self.note = ""
        pop = getattr(app, "pop", None)
        if pop is not None:
            pop()
        return True

    def _clamp(self, count: int) -> None:
        limit = max(0, count - max(1, self.view_rows))
        self.at = min(max(0, self.at), limit)

    def _footer(self, width: int, left: int) -> str:
        if self.note:
            short = "n close" if self.mode == "read-only" else "n refuse"
            both = f"{self.note}  {short}"
            return both if cells(both) <= width else self.note
        text = _keys(self.mode, short=cells(_keys(self.mode, short=False)) > width)
        more = f"  {left} more" if left else ""
        if more and cells(text) + cells(more) <= width:
            return text + more
        return text


SCREEN = Approve


def _letter(event: Key) -> str:
    if event.ctrl or event.alt:
        return ""
    name = event.name.lower()
    if name in ("y", "n", "a") and len(event.name) == 1:
        return name
    return ""


def _keys(mode: str, short: bool) -> str:
    if mode == "read-only":
        return "n close" if short else "n close    shift+tab switch"
    if mode == "write":
        return "n refuse" if short else "n refuse this one    shift+tab switch"
    if short:
        return "y write  n refuse  a rest"
    return "y write it    n refuse    a allow the rest    shift+tab switch"


def _summary_line(change: Change | None, mode: str, width: int) -> tuple[tuple[str, Style], ...]:
    text = summary(change)
    mode_style = Style(_MODE_ROLE[canonical(mode)])
    if text.startswith("+") and "  -" in text:
        plus, minus = text.split("  ", 1)
        left: tuple[tuple[str, Style], ...] = ((plus, Style("add")), ("  ", PLAIN), (minus, Style("remove")))
        used = cells(plus) + 2 + cells(minus)
    elif text.startswith("+") and text[1:].isdigit():
        left = ((text, Style("add")),)
        used = cells(text)
    elif text.startswith("-") and text[1:].isdigit():
        left = ((text, Style("remove")),)
        used = cells(text)
    else:
        left = ((text, Style("hint")),)
        used = cells(text)
    gap = width - used - cells(mode)
    if gap >= 2:
        return (*left, (" " * gap, PLAIN), (mode, mode_style))
    return ((fit(f"{text}  {mode}", width), mode_style),)


def _window(at: int, count: int, height: int) -> int:
    if height <= 0:
        return 0
    return min(max(0, at), max(0, count - height))
