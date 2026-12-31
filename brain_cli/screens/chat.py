"""The chat screen. The answer is drawn as it arrives, and finished lines stay put."""

from __future__ import annotations

import time
from dataclasses import dataclass

from brain_cli.contracts import (
    PLAIN, BrainError, Canvas, ChangeEvent, DoneEvent, FailedEvent, InputEvent, Key, Line, Paste, ResetEvent,
    Resize, Scroll, StatusEvent, StepEvent, Style, TextEvent, cells,
)
from brain_cli.screens._chat_layout import MarkerGate, render_message, shorten, visible_answer, wrap_line

_ESC_GAP = 0.4


@dataclass
class Item:
    kind: str
    text: str
    failed: bool = False
    live: bool = False


_STYLE = {
    "text": Style("text"),
    "head": Style("head", bold=True),
    "code": Style("code"),
    "you": Style("you"),
    "error": Style("error"),
    "step": Style("hint"),
    "note": Style("hint"),
    "queued": Style("you", dim=True),
    "status": Style("hint", italic=True),
}


def _line(kind: str, text: str) -> Line:
    return ((text, _STYLE.get(kind, PLAIN)),)


class Chat:
    """One thread, the draft, and the answer while it is still being written.

    The app posts each turn event to note(), on the app thread. draw only reads.
    """

    name = "chat"

    def __init__(self) -> None:
        self.clock = time.monotonic
        self.follow = True
        self.view = 0
        self.folded = True
        self._items: list[Item] = []
        self._seen = 0
        self._optimistic: list[str] = []
        self._queued: list[str] = []
        self._past: list[str] = []
        self._past_at = 0
        self._stash = ""
        self._back = -1
        self._text = ""
        self._cursor = 0
        self._status = ""
        self._gate = MarkerGate()
        self._seconds = 0
        self._wait_from = 0.0
        self._esc_at = 0.0
        self._bang_thread = ""
        self._height = 1
        self._total = 0

    def enter(self, app: object, **kwargs: object) -> None:
        setting = app.context.settings.get("screen.fold_steps")  # type: ignore[attr-defined]
        self.folded = True if setting is None else bool(setting)
        self.follow = True
        self.view = 0
        self._items = []
        self._optimistic.clear()
        self._queued.clear()
        self._past.clear()
        self._past_at = 0
        self._stash = ""
        self._back = -1
        self._text = ""
        self._cursor = 0
        self._status = ""
        self._gate.reset()
        self._seconds = 0
        self._wait_from = 0.0
        self._esc_at = 0.0
        self._bang_thread = ""
        self._seen = 0
        self._sync(app)

    def note(self, event: object) -> bool:
        """Take one turn event. True when the picture changed."""
        if isinstance(event, TextEvent):
            shown = self._gate.feed(event.text)
            if not shown:
                return False
            self._append_live(shown)
            return True
        if isinstance(event, StepEvent):
            self._insert_before_live(Item("step", event.text, failed=event.failed))
            return True
        if isinstance(event, ChangeEvent):
            word = "wrote" if event.written else "wants to write"
            self._insert_before_live(Item("note", f"{word} {event.change.path}"))
            return True
        if isinstance(event, StatusEvent):
            self._status = event.text
            return True
        if isinstance(event, ResetEvent):
            self._drop_live()
            self._gate.reset()
            return True
        if isinstance(event, DoneEvent):
            held = self._gate.flush()
            if held:
                self._append_live(held)
            final = visible_answer(event.reply.text) if event.reply.text else self._live_text()
            self._finish(final)
            self._status = ""
            self._gate.reset()
            return True
        if isinstance(event, FailedEvent):
            self._drop_live()
            self._status = ""
            self._gate.reset()
            text = event.error.message
            if event.error.hint:
                text = f"{text} {event.error.hint}"
            self._items.append(Item("error", text))
            return True
        return False

    def draw(self, canvas: Canvas, app: object) -> None:
        self._sync(app)
        rows, cols = canvas.rows, canvas.cols
        if rows < 1 or cols < 1:
            return
        if rows < 6 or cols < 8:
            canvas.put(0, 0, "Window is too small", Style("warn", bold=True))
            return
        self._header(canvas, app)
        draft_rows = self._draft_rows(app, rows, cols)
        hint_row = rows - 1
        draft_top = hint_row - draft_rows
        rule = draft_top - 1
        trans_top = 2
        height = max(1, rule - trans_top)
        self._height = height
        width = max(4, cols - 4)
        lines = self._rows(app, width)
        self._total = len(lines)
        top_max = max(0, len(lines) - height)
        if self.follow:
            self.view = top_max
        else:
            self.view = max(0, min(self.view, top_max))
        if not lines and not self._busy(app):
            self._tips(canvas, app, trans_top, cols)
        else:
            for slot in range(height):
                index = self.view + slot
                if 0 <= index < len(lines):
                    canvas.put_line(trans_top + slot, 1, lines[index])
        canvas.put(rule, 0, "-" * cols, Style("hint"))
        below = len(lines) - self.view - height
        if below > 0:
            canvas.put(rule, 2, f" {below} more below ", Style("hint"))
        self._draw_draft(canvas, app, draft_top, draft_rows, cols)
        if app.message:  # type: ignore[attr-defined]
            canvas.put(hint_row, 2, app.message, Style("accent"))  # type: ignore[attr-defined]
        else:
            canvas.put(hint_row, 2, self._bar(app, cols), Style("hint"))

    def key(self, event: InputEvent, app: object) -> bool:
        if isinstance(event, Resize):
            return True
        if isinstance(event, Scroll):
            # Negative is up, toward the start of the thread.
            self._scroll_by(event.lines)
            return True
        if isinstance(event, Paste):
            self._insert(app, event.text)
            return True
        if not isinstance(event, Key):
            return False
        if event == Key("c", ctrl=True):
            return False
        if event == Key("l", ctrl=True):
            return True
        if event == Key("o", ctrl=True):
            self.folded = not self.folded
            return True
        if event == Key("n", ctrl=True):
            folder = app.thread.folder  # type: ignore[attr-defined]
            app.open_thread(app.context.store.new(folder))  # type: ignore[attr-defined]
            self.enter(app)
            return True
        if event == Key("t", ctrl=True):
            app.push("threads")  # type: ignore[attr-defined]
            return True
        if event == Key("g", ctrl=True):
            return self._edit_external(app)
        if event == Key("d", ctrl=True) and not self._draft(app):
            return False
        if event.name in ("f1",) or (event.name == "?" and not self._draft(app) and not event.ctrl):
            return False
        if event == Key("tab", shift=True) or event in (Key("p", ctrl=True), Key("r", ctrl=True), Key("s", ctrl=True)):
            return False
        if event.name == "esc" and not event.ctrl and not event.alt:
            return self._esc(app)
        if event in (Key("enter", shift=True), Key("enter", alt=True), Key("j", ctrl=True)):
            self._insert(app, "\n")
            return True
        if event == Key("enter"):
            if self._backslash(app):
                return True
            self._submit(app)
            return True
        if event.name in ("pageup", "pagedown") and not event.ctrl:
            step = max(1, self._height - 1)
            self._scroll_by(-step if event.name == "pageup" else step)
            return True
        if event.name in ("home", "end") and not event.ctrl and not self._draft(app):
            if event.name == "home":
                self.follow = False
                self.view = 0
            else:
                self.follow = True
            return True
        if event.name == "up" and not event.ctrl and not event.alt and not self._draft(app) and self._queued:
            self._recall(app)
            return True
        if event.name in ("up", "down") and not event.ctrl and not event.alt and self._at_edge(app, event.name):
            if event.name == "up":
                self._history(app, -1)
            else:
                self._history(app, 1)
            return True
        return self._edit(app, event)

    def tick(self, app: object) -> bool:
        changed = self._sync(app)
        if self._esc_at and self.clock() - self._esc_at >= _ESC_GAP:
            self._esc_at = 0.0
            app.pop()  # type: ignore[attr-defined]
            changed = True
        if self._busy(app):
            if self._wait_from <= 0:
                self._wait_from = self.clock()
            seconds = int(self.clock() - self._wait_from)
            if seconds != self._seconds:
                self._seconds = seconds
                changed = True
        elif self._seconds or self._wait_from:
            self._seconds = 0
            self._wait_from = 0.0
            changed = True
        return changed

    def _bar(self, app: object, cols: int) -> str:
        """As many hints as fit, and never a word cut in half."""
        room = max(1, cols - 4)
        chosen: list[str] = []
        for key, label in self.hints(app):
            piece = f"{key} {label}"
            trial = "   ".join([*chosen, piece])
            if chosen and cells(trial) > room:
                break
            chosen.append(piece)
        return "   ".join(chosen)

    def hints(self, app: object) -> list[tuple[str, str]]:
        if self._busy(app):
            return [("esc", "stop")]
        draft = self._draft(app)
        if not draft and self._items and self._items[-1].kind == "error":
            return [("enter", "try again"), ("esc", "home"), ("f1", "help")]
        if draft.startswith("/") and not draft.startswith("//"):
            return [("enter", "run"), ("tab", "complete")]
        if "@" in draft:
            return [("enter", "send"), ("@", "attach")]
        return [
            ("enter", "send"), ("shift+enter", "new line"), ("pgup", "scroll"),
            ("ctrl+o", "steps"), ("f1", "help"),
        ]

    # ---------------------------------------------------------------- events

    def _append_live(self, text: str) -> None:
        item = self._live()
        if item is None:
            item = Item("brain", "", live=True)
            self._items.append(item)
        item.text += text

    def _live(self) -> Item | None:
        if self._items and self._items[-1].live:
            return self._items[-1]
        return None

    def _live_text(self) -> str:
        item = self._live()
        return item.text if item else ""

    def _drop_live(self) -> None:
        if self._live() is not None:
            self._items.pop()

    def _finish(self, text: str) -> None:
        item = self._live()
        if not text:
            self._drop_live()
            return
        if item is None:
            self._items.append(Item("brain", text))
        else:
            item.text = text
            item.live = False

    def _insert_before_live(self, item: Item) -> None:
        if self._live() is not None:
            self._items.insert(len(self._items) - 1, item)
        else:
            self._items.append(item)

    def _sync(self, app: object) -> bool:
        messages = app.thread.messages  # type: ignore[attr-defined]
        if self._seen > len(messages):
            self._seen = 0
            self._items.clear()
            self._optimistic.clear()
        changed = False
        while self._seen < len(messages):
            message = messages[self._seen]
            self._seen += 1
            changed = True
            if message.role == "you" and self._optimistic and self._optimistic[0] == message.text:
                self._optimistic.pop(0)
                continue
            if message.role == "brain" and self._items and self._items[-1].kind == "brain" and self._items[-1].text == message.text:
                self._items[-1].live = False
                continue
            if message.role == "error" and self._items and self._items[-1].kind == "error" and self._items[-1].text == message.text:
                continue
            if message.role == "step":
                self._insert_before_live(Item("step", message.text))
                continue
            self._items.append(Item(message.role, message.text))
        return changed

    # ---------------------------------------------------------------- drawing

    def _busy(self, app: object) -> bool:
        return bool(app.busy)  # type: ignore[attr-defined]

    def _header(self, canvas: Canvas, app: object) -> None:
        cols = canvas.cols
        raw = ""
        workspace = app.workspace  # type: ignore[attr-defined]
        if workspace is not None:
            raw = str(workspace.root)
        elif app.thread.folder:  # type: ignore[attr-defined]
            raw = app.thread.folder
        where = shorten(raw, max(1, cols // 3)) if raw else ""
        title_room = max(1, cols - cells(where) - 4)
        title = shorten(app.thread.title or "New thread", title_room)  # type: ignore[attr-defined]
        canvas.put(0, 1, title, Style("head", bold=True))
        if where:
            canvas.put(0, cols - cells(where) - 1, where, Style("hint"))
        canvas.put(1, 0, "-" * cols, Style("hint"))

    def _tips(self, canvas: Canvas, app: object, top: int, cols: int) -> None:
        tips = ["Ask Brain something."]
        if app.workspace is not None or app.thread.folder:  # type: ignore[attr-defined]
            tips.append("Brain can read this folder, and asks before it changes a file.")
            tips.append("File names and the files it reads are sent with the question.")
        else:
            tips.append("Open a folder when you want Brain to work on files.")
        width = max(4, cols - 4)
        row = top
        for tip in tips:
            for line in wrap_line(tip, width):
                if row >= canvas.rows:
                    return
                canvas.put(row, 1, line, Style("hint"))
                row += 1

    def _rows(self, app: object, width: int) -> list[Line]:
        rows: list[Line] = []
        steps: list[Item] = []

        def flush() -> None:
            if not steps:
                return
            if self.folded and len(steps) > 1:
                rows.append(_line("step", f"{len(steps)} steps"))
            else:
                for step in steps:
                    kind = "error" if step.failed else "step"
                    rows.append(_line(kind, "- " + step.text))
            steps.clear()

        for item in self._items:
            if item.kind == "step":
                steps.append(item)
                continue
            flush()
            rows.extend(self._item_rows(item, width))
            rows.append(_line("text", ""))
        flush()
        while rows and rows[-1] == _line("text", ""):
            rows.pop()
        live = self._live_text()
        if self._status and not live:
            rows.append(_line("status", self._status))
        elif self._busy(app) and not live and not self._status:
            label = "thinking" if self._seconds <= 0 else f"thinking {self._seconds}s"
            rows.append(_line("status", label))
        for text in self._queued:
            rows.append(_line("queued", "queued " + text))
        return rows

    def _item_rows(self, item: Item, width: int) -> list[Line]:
        if item.kind == "brain":
            return [_line(kind, line) for kind, line in render_message(item.text, width)]
        kind = item.kind if item.kind in _STYLE else "text"
        return [_line(kind, line) for line in wrap_line(item.text, width)]

    def _draft_rows(self, app: object, rows: int, cols: int) -> int:
        count = len(self._layout(app, max(4, cols - 4))[0])
        count = max(1, min(count, 8, max(1, rows // 3)))
        while count > 1 and rows - count - 4 < 1:
            count -= 1
        return count

    def _draw_draft(self, canvas: Canvas, app: object, top: int, slots: int, cols: int) -> None:
        width = max(1, cols - 4)
        lines, row, col = self._layout(app, width)
        start = 0
        if row >= slots:
            start = row - slots + 1
        for offset, line in enumerate(lines[start:start + slots]):
            mark = "> " if start + offset == 0 else "  "
            canvas.put(top + offset, 0, mark + line, Style("you"))
        cursor_row = top + row - start
        cursor_col = min(cols - 1, 2 + col)
        if 0 <= cursor_row < canvas.rows:
            canvas.cursor = (cursor_row, cursor_col)

    def _layout(self, app: object, width: int) -> tuple[list[str], int, int]:
        draft = app.draft  # type: ignore[attr-defined]
        if draft is not None and hasattr(draft, "layout"):
            return draft.layout(width)
        return self._own_layout(width)

    def _own_layout(self, width: int) -> tuple[list[str], int, int]:
        width = max(1, width)
        lines: list[str] = []
        row = col = 0
        line = ""
        marked = False
        for index, ch in enumerate(self._text + "\0"):
            if index == self._cursor and not marked:
                row, col = len(lines), cells(line)
                marked = True
            if ch == "\0":
                break
            if ch == "\n" or (line and cells(line) + cells(ch) > width):
                lines.append(line)
                line = ""
                if ch == "\n":
                    continue
            line += ch
        lines.append(line)
        if not marked:
            row, col = len(lines) - 1, cells(line)
        return lines or [""], row, col

    # ---------------------------------------------------------------- typing

    def _draft(self, app: object) -> str:
        draft = app.draft  # type: ignore[attr-defined]
        if draft is not None and hasattr(draft, "text"):
            return str(draft.text)
        return self._text

    def _set_draft(self, app: object, text: str) -> None:
        draft = app.draft  # type: ignore[attr-defined]
        if draft is not None and hasattr(draft, "set"):
            draft.set(text)
            return
        self._text = text
        self._cursor = len(text)

    def _insert(self, app: object, text: str) -> None:
        draft = app.draft  # type: ignore[attr-defined]
        if draft is not None and hasattr(draft, "insert"):
            draft.insert(text)
        else:
            self._text = self._text[:self._cursor] + text + self._text[self._cursor:]
            self._cursor += len(text)
        self._past_at = len(self._past)
        self._back = -1

    def _take(self, app: object) -> str:
        draft = app.draft  # type: ignore[attr-defined]
        if draft is not None and hasattr(draft, "take"):
            return str(draft.take())
        text = self._text
        self._text = ""
        self._cursor = 0
        return text

    def _at_edge(self, app: object, name: str) -> bool:
        draft = app.draft  # type: ignore[attr-defined]
        if draft is not None and hasattr(draft, "layout"):
            lines, row, _col = draft.layout(80)
            if name == "up":
                return row == 0
            return row >= len(lines) - 1
        if "\n" not in self._text:
            return True
        if name == "up":
            return "\n" not in self._text[:self._cursor]
        return "\n" not in self._text[self._cursor:]

    def _edit(self, app: object, event: Key) -> bool:
        draft = app.draft  # type: ignore[attr-defined]
        if draft is not None and hasattr(draft, "key"):
            return bool(draft.key(event))
        text, at = self._text, self._cursor
        if event == Key("backspace"):
            if at:
                self._text = text[:at - 1] + text[at:]
                self._cursor = at - 1
            return True
        if event.name == "delete" or event == Key("d", ctrl=True):
            self._text = text[:at] + text[at + 1:]
            return True
        if event.name == "left" or event == Key("b", ctrl=True):
            self._cursor = max(0, at - 1)
            return True
        if event.name == "right" or event == Key("f", ctrl=True):
            self._cursor = min(len(text), at + 1)
            return True
        if event.name == "home" or event == Key("a", ctrl=True):
            start = text.rfind("\n", 0, at) + 1
            self._cursor = start
            return True
        if event.name == "end" or event == Key("e", ctrl=True):
            end = text.find("\n", at)
            self._cursor = len(text) if end < 0 else end
            return True
        if event == Key("k", ctrl=True):
            end = text.find("\n", at)
            end = len(text) if end < 0 else end
            self._text = text[:at] + text[end:]
            return True
        if event == Key("u", ctrl=True):
            start = text.rfind("\n", 0, at) + 1
            self._text = text[:start] + text[at:]
            self._cursor = start
            return True
        if event == Key("w", ctrl=True):
            cut = at
            while cut and text[cut - 1] == " ":
                cut -= 1
            while cut and text[cut - 1] != " ":
                cut -= 1
            self._text = text[:cut] + text[at:]
            self._cursor = cut
            return True
        if event.name == "space":
            self._insert(app, " ")
            return True
        if len(event.name) == 1 and not event.ctrl and not event.alt:
            self._insert(app, event.name)
            return True
        return False

    def _backslash(self, app: object) -> bool:
        text = self._draft(app)
        draft = app.draft  # type: ignore[attr-defined]
        at_end = True
        if draft is None or not hasattr(draft, "text"):
            at_end = self._cursor == len(self._text)
        elif hasattr(draft, "cursor"):
            at_end = draft.cursor == len(text)
        if not (text.endswith("\\") and at_end):
            return False
        self._set_draft(app, text[:-1] + "\n")
        return True

    def _submit(self, app: object) -> None:
        text = self._take(app).strip()
        if not text:
            if not self._busy(app) and self._items and self._items[-1].kind == "error":
                app.retry()  # type: ignore[attr-defined]
            return
        if text.startswith("!"):
            self._bang(app, text)
            return
        if text.startswith("/") and not text.startswith("//"):
            self._slash(app, text)
            return
        if text.startswith("//"):
            text = text[1:]
        self._send(app, text)

    def _send(self, app: object, text: str) -> None:
        was_busy = self._busy(app)
        before = len(app.thread.messages)  # type: ignore[attr-defined]
        app.send(text)  # type: ignore[attr-defined]
        self._past.append(text)
        self._past_at = len(self._past)
        self._stash = ""
        self._back = -1
        self.follow = True
        if was_busy:
            self._queued.append(text)
        self._sync(app)
        if was_busy:
            return
        echoed = any(
            message.role == "you" and message.text == text
            for message in app.thread.messages[before:]  # type: ignore[attr-defined]
        )
        if not echoed:
            self._items.append(Item("you", text))
            self._optimistic.append(text)

    def _bang(self, app: object, text: str) -> None:
        # A command is typed by the person. It is never taken from an answer.
        thread_id = app.thread.id  # type: ignore[attr-defined]
        if self._bang_thread != thread_id:
            self._bang_thread = thread_id
            self._set_draft(app, text)
            app.notify("Run this on this computer? Enter again to allow it.")  # type: ignore[attr-defined]
            return
        command = text[1:].strip()
        if not command:
            app.notify("Type a command after the !.")  # type: ignore[attr-defined]
            return
        try:
            from brain_cli.local.shell import run
        except ImportError:
            self._set_draft(app, text)
            app.notify("Commands typed here need the tools on this computer.")  # type: ignore[attr-defined]
            return
        from brain_cli.contracts import Cancel

        chunks: list[str] = []
        cwd = str(app.context.cwd)  # type: ignore[attr-defined]
        workspace = app.workspace  # type: ignore[attr-defined]
        if workspace is not None:
            cwd = str(workspace.root)
        try:
            run(command, cwd, chunks.append, Cancel())
        except BrainError as error:
            app.notify(error.message)  # type: ignore[attr-defined]
            return
        shown = "".join(chunks).strip()
        body = f"! {command}" if not shown else f"! {command}\n{shown}"
        self._items.append(Item("note", body))
        self.follow = True

    def _slash(self, app: object, text: str) -> None:
        name, _, arg = text[1:].partition(" ")
        command = None
        try:
            from brain_cli.loader import slashes

            command = slashes().get(name)
        except ImportError:
            command = None
        if command is None:
            app.notify(f"No command /{name}.")  # type: ignore[attr-defined]
            return
        command.run(app, arg.strip())

    def _recall(self, app: object) -> None:
        # recall, when the app has it, drops the queued send. The screen cannot unsend alone.
        if not self._queued:
            return
        text = self._queued.pop()
        hook = getattr(app, "recall", None)
        if callable(hook):
            hook()
        self._set_draft(app, text)

    def _history(self, app: object, step: int) -> None:
        if not self._past and step < 0:
            return
        if step < 0:
            if self._past_at == len(self._past):
                self._stash = self._draft(app)
            if self._past_at == 0:
                return
            self._past_at -= 1
            self._set_draft(app, self._past[self._past_at])
            return
        if self._past_at >= len(self._past):
            return
        self._past_at += 1
        if self._past_at == len(self._past):
            self._set_draft(app, self._stash)
        else:
            self._set_draft(app, self._past[self._past_at])

    def _esc(self, app: object) -> bool:
        if self._busy(app):
            self._esc_at = 0.0
            app.stop()  # type: ignore[attr-defined]
            return True
        now = self.clock()
        if self._esc_at and now - self._esc_at < _ESC_GAP:
            self._esc_at = 0.0
            self._esc_twice(app)
            return True
        self._esc_at = now
        return True

    def _esc_twice(self, app: object) -> None:
        text = self._draft(app)
        if text:
            if not self._past or self._past[-1] != text:
                self._past.append(text)
            self._past_at = len(self._past)
            self._stash = ""
            self._set_draft(app, "")
            return
        yours = [item.text for item in self._items if item.kind == "you"]
        if not yours:
            app.notify("No earlier message.")  # type: ignore[attr-defined]
            return
        if self._back < 0:
            self._back = len(yours) - 1
        else:
            self._back = max(0, self._back - 1)
        self._set_draft(app, yours[self._back])

    def _edit_external(self, app: object) -> bool:
        try:
            from brain_cli.local.editor import edit
        except ImportError:
            return False
        current = self._draft(app)

        def work() -> str:
            return edit(current)

        def then(text: object) -> None:
            self._set_draft(app, str(text))

        app.call(work, then)  # type: ignore[attr-defined]
        return True

    def _scroll_by(self, delta: int) -> None:
        height = max(1, self._height)
        top_max = max(0, self._total - height)
        self.view = max(0, min(self.view + delta, top_max))
        self.follow = self.view >= top_max


SCREEN = Chat
