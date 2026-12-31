"""The first screen: the brain, and a line to ask from."""

from __future__ import annotations

from typing import Any

from brain_cli.contracts import (
    App, Canvas, InputEvent, Key, Paste, Resize, Scroll, Setting, Style, char_cells, cells,
)
from brain_cli.ui.art import Art

SETTINGS = [
    Setting("screen.art", True, "The brain on the home screen", "bool"),
    Setting("screen.motion", True, "Move the rain and the ring", "bool", env="BRAIN_NO_MOTION"),
]


def _flag(app: App, key: str, default: bool) -> bool:
    value = app.context.settings.get(key)
    if isinstance(value, str):
        return value.strip().lower() not in {"0", "false", "no", "off"}
    if value is None:
        return default
    return bool(value)


def _too_small(canvas: Canvas) -> None:
    words = "Window is too small"
    style = Style("warn", bold=True)
    if canvas.cols >= len(words):
        canvas.put(0, 0, words, style)
        return
    canvas.put(0, 0, "Window is"[:canvas.cols], style)
    if canvas.rows > 1:
        canvas.put(1, 0, "too small"[:canvas.cols], style)


def _signed_in(app: App) -> bool:
    return app.context.auth.state() == "signed_in"


def _fit(text: str, width: int) -> str:
    if cells(text) <= width or width <= 0:
        return text if width > 0 else ""
    if width <= 3:
        return text[:width]
    kept: list[str] = []
    used = 0
    for ch in text:
        w = char_cells(ch)
        if used + w > width - 3:
            break
        kept.append(ch)
        used += w
    return "".join(kept) + "..."


def _slice(text: str, cursor: int, width: int) -> tuple[str, int]:
    """The part of the line that fits, and the cursor's column in it."""
    if width <= 0:
        return "", 0
    start = 0
    before = text[:cursor]
    while cells(before[start:]) >= width:
        start += 1
    out: list[str] = []
    used = 0
    for ch in text[start:]:
        w = char_cells(ch)
        if used + w > width:
            break
        out.append(ch)
        used += w
    return "".join(out), cells(before[start:])


class _Draft:
    """A single line used until the shared editor exists."""

    def __init__(self) -> None:
        self.text = ""
        self.cursor = 0

    def set(self, text: str) -> None:
        self.text = text
        self.cursor = len(text)

    def insert(self, text: str) -> None:
        self.text = self.text[:self.cursor] + text + self.text[self.cursor:]
        self.cursor += len(text)

    def take(self) -> str:
        text = self.text
        self.text = ""
        self.cursor = 0
        return text

    def key(self, event: InputEvent) -> bool:
        if not isinstance(event, Key) or event.alt and event.name != "enter":
            return False
        if event.name == "enter" and (event.shift or event.alt):
            self.insert("\n")
            return True
        if event.ctrl and event.name == "j" and not event.alt:
            self.insert("\n")
            return True
        if event.ctrl or event.alt:
            return False
        if event.name == "backspace":
            if self.cursor:
                self.text = self.text[:self.cursor - 1] + self.text[self.cursor:]
                self.cursor -= 1
            return True
        if event.name == "delete":
            self.text = self.text[:self.cursor] + self.text[self.cursor + 1:]
            return True
        if event.name == "left":
            self.cursor = max(0, self.cursor - 1)
            return True
        if event.name == "right":
            self.cursor = min(len(self.text), self.cursor + 1)
            return True
        if event.name == "home":
            self.cursor = 0
            return True
        if event.name == "end":
            self.cursor = len(self.text)
            return True
        if event.name == "space":
            self.insert(" ")
            return True
        if len(event.name) == 1 and event.name.isprintable():
            self.insert(event.name)
            return True
        return False


class Home:
    name = "home"

    def __init__(self) -> None:
        self._art = Art()
        self._local = _Draft()
        self.focus = "signin"

    def enter(self, app: App, **kwargs: Any) -> None:
        self.focus = "type" if _signed_in(app) else "signin"

    def _editor(self, app: App) -> Any:
        draft = getattr(app, "draft", None)
        if draft is not None and hasattr(draft, "key") and hasattr(draft, "text") and hasattr(draft, "take"):
            return draft
        return self._local

    def draw(self, canvas: Canvas, app: App) -> None:
        if canvas.cols < 20 or canvas.rows < 8:
            _too_small(canvas)
            return
        if _signed_in(app):
            self.focus = "type"
        if _flag(app, "screen.art", True):
            self._art.paint(
                canvas, motion=_flag(app, "screen.motion", True), version=str(app.context.version), bottom=2,
            )
        else:
            canvas.put(1, 2, "Density Brain", Style("accent", bold=True))
            canvas.put(2, 2, "densitysystems.tech", Style("hint"))
        self._chrome(canvas, app)

    def _chrome(self, canvas: Canvas, app: App) -> None:
        rows, cols = canvas.rows, canvas.cols
        hint = app.message or self._hint_line(app, cols)
        if hint and rows >= 2:
            canvas.put(rows - 2, max(0, (cols - cells(hint)) // 2), _fit(hint, cols), Style("hint"))
        y = rows - 1
        x = 1
        if not _signed_in(app):
            label = "[ sign in ]"
            chosen = self.focus == "signin"
            canvas.put(y, x, label, Style("select" if chosen else "accent", bold=True, reverse=chosen))
            x += len(label) + 2
        canvas.put(y, x, ">", Style("hint"))
        x += 2
        draft = self._editor(app)
        shown = str(draft.text).replace("\n", " ")
        width = max(0, cols - x - 1)
        if not shown:
            canvas.put(y, x, _fit("ask Brain something", width), Style("hint"))
            if self.focus == "type" and x < cols:
                canvas.cursor = (y, x)
            return
        cursor = int(getattr(draft, "cursor", len(shown)))
        visible, col = _slice(shown, min(max(0, cursor), len(shown)), width)
        canvas.put(y, x, visible, Style("you"))
        if self.focus == "type":
            cx = min(cols - 1, x + col)
            ch, _style = canvas.grid[y][cx]
            canvas.grid[y][cx] = (ch or " ", Style("you", reverse=True))
            canvas.cursor = (y, cx)

    def _hint_line(self, app: App, cols: int) -> str:
        parts = [f"{key}  {label}" for key, label in self.hints(app)]
        while parts and cells("    ".join(parts)) > max(0, cols - 2):
            parts.pop()
        return "    ".join(parts)

    def key(self, event: InputEvent, app: App) -> bool:
        if isinstance(event, (Resize, Scroll)):
            return False
        if isinstance(event, Paste):
            self.focus = "type"
            self._editor(app).insert(event.text)
            return True
        if not isinstance(event, Key):
            return False
        if event.name == "enter" and not (event.ctrl or event.alt or event.shift):
            return self._send(app)
        if event.name == "tab" and not (event.ctrl or event.alt) and not _signed_in(app):
            self.focus = "type" if self.focus == "signin" else "signin"
            return True
        draft = self._editor(app)
        if (
            not _signed_in(app)
            and not draft.text
            and event.name in ("left", "right")
            and not (event.ctrl or event.alt)
        ):
            self.focus = "type" if self.focus == "signin" else "signin"
            return True
        # "?" on an empty line is help, which the app owns.
        if event.name == "?" and not (event.ctrl or event.alt) and not draft.text:
            return False
        if draft.key(event):
            self.focus = "type"
            return True
        return False

    def _send(self, app: App) -> bool:
        draft = self._editor(app)
        text = str(draft.text).strip()
        if text.startswith("/") and not text.startswith("//"):
            return False
        if text.startswith("//"):
            text = text[1:].strip()
        if not text:
            if not _signed_in(app) and self.focus == "signin":
                app.push("login")
            return True
        if not _signed_in(app):
            draft.take()

            def cancel(kept: str = text) -> None:
                self._editor(app).set(kept)

            def done(kept: str = text) -> None:
                app.send(kept)

            app.push("login", text=text, on_done=done, on_cancel=cancel)
            return True
        draft.take()
        app.send(text)
        return True

    def tick(self, app: App) -> bool:
        if not _flag(app, "screen.art", True) or not _flag(app, "screen.motion", True):
            return False
        self._art.advance()
        return True

    def hints(self, app: App) -> list[tuple[str, str]]:
        if not _signed_in(app):
            return [("tab", "sign in"), ("enter", "continue"), ("f1", "help")]
        return [("enter", "send"), ("ctrl+n", "new thread"), ("ctrl+t", "threads"), ("f1", "help")]


SCREEN = Home
