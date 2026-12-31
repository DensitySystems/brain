"""Pick a file in the open folder. Enter puts @path into the draft."""

from __future__ import annotations

from typing import Any

from brain_cli.contracts import App, BrainError, Canvas, InputEvent
from brain_cli.ui.listbox import ListBox, accept, dismiss


class Files:
    name = "files"

    def __init__(self) -> None:
        self.box: ListBox[str] = ListBox(empty="No files yet.")

    def enter(self, app: App, **kwargs: Any) -> None:
        self.box.clear_query()
        self.box.empty = "No files yet."
        if "items" in kwargs:
            self.box.set_items(list(kwargs["items"]))
            return
        workspace = app.workspace
        if workspace is None:
            self.box.empty = "No folder is open."
            self.box.set_items([])
            return
        try:
            self.box.set_items(list(workspace.files()))
        except BrainError as error:
            self.box.empty = error.message
            self.box.set_items([])

    def draw(self, canvas: Canvas, app: App) -> None:
        self.box.draw(canvas, 0, 0, canvas.rows, canvas.cols, title="Files")

    def key(self, event: InputEvent, app: App) -> bool:
        if self.box.key(event):
            return True
        if accept(event):
            picked = self.box.current()
            if picked is None:
                return True
            draft = app.draft
            insert = getattr(draft, "insert", None)
            if callable(insert):
                insert("@" + picked)
                app.pop()
            else:
                app.pop()
                app.notify(picked)
            return True
        if dismiss(event):
            app.pop()
            return True
        return False

    def tick(self, app: App) -> bool:
        return False

    def hints(self, app: App) -> list[tuple[str, str]]:
        return [("enter", "attach"), ("esc", "back")]


SCREEN = Files
