"""Sign in with an 8-digit code or an API key. The key is never drawn."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from brain_cli.contracts import (
    PLAIN, App, BrainError, Cancel, Canvas, InputEvent, Key, Paste, Resize, Scroll, Style, cells,
)


def _fit(text: str, width: int) -> str:
    if width <= 0:
        return ""
    if cells(text) <= width:
        return text
    if width <= 3:
        return text[:width]
    return text[:width - 3] + "..."


def _redact(error: BrainError, secret: str) -> BrainError:
    # A refusal that quotes the key would paint it. Say the same thing without it.
    if len(secret) >= 8 and (secret in error.message or secret in error.hint):
        return BrainError(error.code, "That key was not accepted.", "Check the key, or use the 8-digit code.")
    return error


class Login:
    name = "login"

    def __init__(self) -> None:
        self.phase = "choose"
        self.choice = 0
        self.code = ""
        self.url = ""
        self.key_text = ""
        self.status = ""
        self.hint = ""
        self.failed = False
        self.running = False
        self.gen = 0
        self.cancel = Cancel()
        self.on_done: Callable[[], None] | None = None
        self.on_cancel: Callable[[], None] | None = None
        self.pending = ""

    def enter(self, app: App, **kwargs: Any) -> None:
        self.phase = "choose"
        self.choice = 0
        self.code = ""
        self.url = ""
        self.key_text = ""
        self.status = ""
        self.hint = ""
        self.failed = False
        self.running = False
        self.gen += 1
        self.cancel = Cancel()
        done = kwargs.get("on_done")
        cancel = kwargs.get("on_cancel")
        self.on_done = done if callable(done) else None
        self.on_cancel = cancel if callable(cancel) else None
        self.pending = str(kwargs.get("text") or "")

    def draw(self, canvas: Canvas, app: App) -> None:
        if canvas.cols < 20 or canvas.rows < 8:
            words = "Window is too small"
            style = Style("warn", bold=True)
            if canvas.cols >= len(words):
                canvas.put(0, 0, words, style)
            else:
                canvas.put(0, 0, "Window is"[:canvas.cols], style)
                if canvas.rows > 1:
                    canvas.put(1, 0, "too small"[:canvas.cols], style)
            return
        title, lines, foot = self._body(app)
        if canvas.cols < 60 or canvas.rows < 14:
            self._stack(canvas, title, lines, foot)
        else:
            self._box(canvas, title, lines, foot)

    def _body(self, app: App) -> tuple[str, list[tuple[str, Style]], str]:
        foot = "    ".join(f"{key}  {label}" for key, label in self.hints(app))
        if self.phase == "key":
            hidden = "*" * min(len(self.key_text), 24)
            lines = [
                ("The key stays hidden.", Style("text")),
                ("", PLAIN),
                ("> " + (hidden if hidden else "paste the key"), Style("accent", bold=True) if hidden else Style("hint")),
            ]
            title = "API key"
        elif self.phase == "none":
            lines = [
                ("No code was made.", Style("text")),
            ]
            title = "Sign in"
        elif self.phase == "code" and not self.code:
            lines = [
                ("Asking for a code.", Style("text")),
            ]
            title = "Sign in"
        elif self.phase == "code":
            if self.url.startswith("https://") or self.url.startswith("http://"):
                url_style = Style("link", underline=True, link=self.url)
            else:
                url_style = Style("text")
            lines = [
                ("Enter this code on the sign-in page.", Style("text")),
                ("", PLAIN),
                (self.url or "Waiting for the page.", url_style if self.url else Style("hint")),
                ("", PLAIN),
                (self.code, Style("accent", bold=True)),
            ]
            title = "Sign in with a code"
        else:
            lines = [
                ("Choose how this device signs in.", Style("text")),
                ("", PLAIN),
                (self._mark(0, "8-digit code"), self._mark_style(0)),
                (self._mark(1, "API key"), self._mark_style(1)),
            ]
            title = "Sign in"
        if self.pending and self.phase == "choose":
            lines.append(("", PLAIN))
            lines.append(("Your words are kept until you are signed in.", Style("hint")))
        if self.status or self.hint:
            lines.append(("", PLAIN))
            note = self.status
            if self.hint:
                note = f"{note} {self.hint}".strip()
            lines.append((note, Style("error" if self.failed else "hint", bold=self.failed)))
        return title, lines, foot

    def _mark(self, index: int, label: str) -> str:
        return ("> " if self.choice == index else "  ") + label

    def _mark_style(self, index: int) -> Style:
        if self.choice == index:
            return Style("select", bold=True, reverse=True)
        return Style("text")

    def _stack(self, canvas: Canvas, title: str, lines: list[tuple[str, Style]], foot: str) -> None:
        cols = canvas.cols
        canvas.put(0, 0, _fit(title, cols), Style("accent", bold=True))
        y = 2
        for text, style in lines:
            if y >= canvas.rows - 1:
                break
            canvas.put(y, 0, _fit(text, cols), style)
            y += 1
        canvas.put(canvas.rows - 1, 0, _fit(foot, cols), Style("hint"))

    def _box(self, canvas: Canvas, title: str, lines: list[tuple[str, Style]], foot: str) -> None:
        rows, cols = canvas.rows, canvas.cols
        longest = max([cells(title), cells(foot), *(cells(text) for text, _style in lines)], default=20)
        width = min(max(longest + 4, 48), cols - 4)
        height = min(max(len(lines) + 4, 12), rows - 2)
        if width < 24 or height < 8:
            self._stack(canvas, title, lines, foot)
            return
        top = max(0, (rows - height) // 2)
        left = max(0, (cols - width) // 2)
        gold = Style("accent", bold=True)
        inner = width - 4
        for y in range(top, top + height):
            canvas.put(y, left, "|" + " " * (width - 2) + "|", gold)
        bar = "+" + "-" * (width - 2) + "+"
        canvas.put(top, left, bar, gold)
        canvas.put(top + height - 1, left, bar, gold)
        canvas.put(top + 1, left + 2, _fit(title, inner), gold)
        canvas.put(top + 2, left, "|" + "-" * (width - 2) + "|", gold)
        for index, (text, style) in enumerate(lines):
            y = top + 3 + index
            if y >= top + height - 2:
                break
            canvas.put(y, left + 2, _fit(text, inner), style)
        canvas.put(top + height - 2, left + 2, _fit(foot, inner), Style("hint"))

    def key(self, event: InputEvent, app: App) -> bool:
        if isinstance(event, (Resize, Scroll)):
            return False
        if isinstance(event, Paste):
            if self.phase == "key" and not self.running:
                self._insert_key("".join(event.text.split()))
            return True
        if not isinstance(event, Key):
            return False
        if event.ctrl and event.name in ("c", "d") and not event.alt:
            return False
        if event.name == "esc" and not (event.ctrl or event.alt):
            self._esc(app)
            return True
        if self.phase == "choose":
            return self._choose_key(event, app)
        if self.phase == "none":
            return True
        if self.phase == "code":
            if event.name == "enter" and not self.running and not (event.ctrl or event.alt or event.shift):
                self._start_code(app)
            return True
        return self._key_key(event, app)

    def _choose_key(self, event: Key, app: App) -> bool:
        if event.name in ("up", "down") and not (event.ctrl or event.alt):
            self.choice = (self.choice + (1 if event.name == "down" else -1)) % 2
            return True
        if event.name == "enter" and not (event.ctrl or event.alt or event.shift):
            if self.choice == 0:
                self._start_code(app)
            else:
                self.phase = "key"
                self.status = ""
                self.hint = ""
                self.failed = False
            return True
        return True

    def _key_key(self, event: Key, app: App) -> bool:
        if self.running:
            return True
        if event.name == "enter" and not (event.ctrl or event.alt or event.shift):
            self._submit_key(app)
            return True
        if event.name == "backspace":
            self.key_text = self.key_text[:-1]
            return True
        if event.ctrl or event.alt or event.name == "space":
            return True
        if len(event.name) == 1 and event.name.isprintable():
            self._insert_key(event.name)
            return True
        return True

    def _insert_key(self, text: str) -> None:
        room = 256 - len(self.key_text)
        if room > 0 and text:
            self.key_text += text[:room]

    def _esc(self, app: App) -> None:
        if self.phase == "choose":
            self._leave(app)
            return
        self._stop()
        self.phase = "choose"
        self.key_text = ""
        self.code = ""
        self.url = ""
        self.status = ""
        self.hint = ""
        self.failed = False

    def _stop(self) -> None:
        self.cancel.cancel()
        self.gen += 1
        self.cancel = Cancel()
        self.running = False

    def _leave(self, app: App) -> None:
        self._stop()
        back = self.on_cancel
        self.on_done = None
        self.on_cancel = None
        if callable(back):
            back()
        app.pop()

    def _fail(self, error: BrainError) -> None:
        self.failed = True
        self.status = error.message
        self.hint = error.hint
        # A blank code line reads as "type a code". Nothing was issued.
        if self.phase == "code" and not self.code:
            self.phase = "none"

    def _finish(self, app: App) -> None:
        if app.context.auth.state() != "signed_in":
            self.failed = True
            self.status = "Not signed in."
            self.hint = "Try again."
            return
        done = self.on_done
        self.on_done = None
        self.on_cancel = None
        if callable(done):
            done()
        app.pop()

    def _shown(self, code: str, url: str) -> None:
        compact = "".join(code.split())
        if len(compact) == 8 and compact.isdigit():
            code = compact[:4] + " " + compact[4:]
        self.code = code.strip()
        self.url = url.strip()
        self.status = "Waiting for you to approve it."
        self.failed = False
        self.hint = ""

    def _start_code(self, app: App) -> None:
        if self.running:
            return
        self.phase = "code"
        self.running = True
        self.failed = False
        self.status = "Contacting the account site."
        self.hint = ""
        self.gen += 1
        gen = self.gen
        self.cancel = Cancel()
        cancel = self.cancel

        def work() -> BrainError | None:
            try:
                app.context.auth.sign_in_code(self._shown, cancel)
            except BrainError as error:
                return error
            except Exception:
                return BrainError("internal", "Sign-in stopped before it finished.", "Try again.")
            return None

        def then(result: BrainError | None) -> None:
            if gen != self.gen:
                return
            self.running = False
            if isinstance(result, BrainError):
                self._fail(result)
                return
            self._finish(app)

        app.call(work, then)

    def _submit_key(self, app: App) -> None:
        secret = "".join(self.key_text.split())
        self.key_text = ""
        if not secret:
            self.failed = True
            self.status = "No API key given."
            self.hint = "Paste the key, or use the 8-digit code."
            return
        self.running = True
        self.failed = False
        self.status = "Checking the key."
        self.hint = ""
        self.gen += 1
        gen = self.gen

        def work() -> BrainError | None:
            try:
                app.context.auth.sign_in_key(secret)
            except BrainError as error:
                return _redact(error, secret)
            except Exception:
                return BrainError("internal", "Sign-in stopped before it finished.", "Try again.")
            return None

        def then(result: BrainError | None) -> None:
            if gen != self.gen:
                return
            self.running = False
            if isinstance(result, BrainError):
                self._fail(result)
                return
            self._finish(app)

        app.call(work, then)

    def tick(self, app: App) -> bool:
        return False

    def hints(self, app: App) -> list[tuple[str, str]]:
        if self.phase == "none":
            return [("esc", "back")]
        if self.phase == "code":
            if self.running:
                return [("esc", "cancel")]
            if not self.code:
                return [("esc", "back")]
            return [("enter", "new code"), ("esc", "back")]
        if self.phase == "key":
            return [("enter", "sign in"), ("esc", "back")]
        return [("up", "choose"), ("down", "choose"), ("enter", "open"), ("esc", "back")]


SCREEN = Login
