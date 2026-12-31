"""Pick a thread by typing a few letters of its title."""

from __future__ import annotations

import time
from typing import Any

from brain_cli.contracts import App, BrainError, Canvas, InputEvent, Key, Thread
from brain_cli.ui.listbox import ListBox, accept, dismiss


def _title(thread: Thread) -> str:
    return thread.title or thread.id


def _when(thread: Thread) -> str:
    """The person's clock. An unsaved thread has no time yet."""
    if not thread.updated:
        return ""
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(thread.updated))


class Threads:
    name = "threads"

    def __init__(self) -> None:
        self.box: ListBox[Thread] = ListBox(key=_title, detail=_when, empty="No threads yet.")

    def enter(self, app: App, **kwargs: Any) -> None:
        self.box.clear_query()
        self.box.empty = "No threads yet."
        try:
            rows = list(kwargs["items"]) if "items" in kwargs else app.context.store.list(limit=10_000)
        except BrainError as error:
            rows = []
            self.box.empty = error.message
        self.box.set_items(rows)

    def draw(self, canvas: Canvas, app: App) -> None:
        self.box.draw(canvas, 0, 0, canvas.rows, canvas.cols, title="Threads")

    def key(self, event: InputEvent, app: App) -> bool:
        if self.box.key(event):
            return True
        if accept(event):
            picked = self.box.current()
            if picked is None:
                return True
            # Pop first so the picker does not stay above the thread it opened.
            app.pop()
            app.open_thread(picked)
            return True
        if dismiss(event):
            app.pop()
            return True
        if isinstance(event, Key) and event.ctrl and event.name == "n" and not event.alt:
            folder = app.thread.folder if app.thread else ""
            made = app.context.store.new(folder)
            app.pop()
            app.open_thread(made)
            return True
        return False

    def tick(self, app: App) -> bool:
        return False

    def hints(self, app: App) -> list[tuple[str, str]]:
        return [("enter", "open"), ("esc", "back"), ("ctrl+n", "new thread")]


SCREEN = Threads
