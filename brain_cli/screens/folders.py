"""Pick a folder by typing a few letters of its name."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from brain_cli.contracts import App, Canvas, InputEvent, Setting
from brain_cli.ui.listbox import ListBox, accept, dismiss

SETTINGS = [
    Setting("projects.dir", "none", "Folder of projects the picker lists."),
    Setting(
        "projects.open",
        "brain",
        "brain opens a folder here. grok starts Grok there instead.",
        kind="choice",
        choices=("brain", "grok"),
    ),
]

_LIMIT = 500


@dataclass(frozen=True)
class FolderChoice:
    title: str
    path: str


def _tilde(path: Path) -> str:
    try:
        rest = path.resolve().relative_to(Path.home())
    except (OSError, ValueError):
        return str(path)
    if str(rest) == ".":
        return "~"
    return "~/" + rest.as_posix()


def _set(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text in ("", "none") else text


def folder_choices(cwd: Path, projects: str | None, *, limit: int = _LIMIT) -> tuple[list[FolderChoice], str]:
    """This folder, then project folders, then folders inside the one open now.

    A missing projects folder is a sentence, not an empty screen.
    """
    try:
        here = cwd.resolve()
    except OSError:
        here = cwd
    rows = [FolderChoice(f"this folder ({_tilde(here)})", str(here))]
    seen = {str(here)}
    warning = ""
    bases: list[Path] = []
    raw = _set(projects)
    if raw:
        base = Path(raw).expanduser()
        if not base.is_absolute():
            base = here / base
        if not base.is_dir():
            warning = f"No folder {raw}."
        else:
            bases.append(base)
    bases.append(here)
    count = 0
    for base in bases:
        if count >= limit:
            break
        try:
            children = sorted(base.iterdir(), key=lambda path: path.name.casefold())
        except OSError:
            continue
        for path in children:
            if count >= limit:
                break
            name = path.name
            if not name or name.startswith("."):
                continue
            try:
                if not path.is_dir():
                    continue
                resolved = str(path.resolve())
            except OSError:
                continue
            if resolved in seen:
                continue
            seen.add(resolved)
            rows.append(FolderChoice(name, resolved))
            count += 1
    return rows, warning


def start_grok(path: str) -> str:
    """Replace this process with Grok in the folder, as 0.1.0 did. A sentence on failure."""
    grok = shutil.which("grok")
    if not grok:
        return "grok is not on PATH."
    previous = os.getcwd()
    try:
        os.chdir(path)
        os.execvp(grok, [grok, "--cwd", path])
    except OSError:
        try:
            os.chdir(previous)
        except OSError:
            pass
        return "Could not start grok."
    return ""


class Folders:
    name = "folders"

    def __init__(self) -> None:
        self.box: ListBox[FolderChoice] = ListBox(key=lambda row: row.title, empty="No folders yet.")

    def enter(self, app: App, **kwargs: Any) -> None:
        self.box.clear_query()
        if "items" in kwargs:
            self.box.set_items(list(kwargs["items"]))
            return
        projects = _set(app.context.settings.get("projects.dir"))
        rows, warning = folder_choices(app.context.cwd, projects or None)
        self.box.set_items(rows)
        if warning:
            app.notify(warning)

    def draw(self, canvas: Canvas, app: App) -> None:
        self.box.draw(canvas, 0, 0, canvas.rows, canvas.cols, title="Open folder")

    def key(self, event: InputEvent, app: App) -> bool:
        if self.box.key(event):
            return True
        if accept(event):
            picked = self.box.current()
            if picked is None:
                return True
            if _set(app.context.settings.get("projects.open")) == "grok":
                problem = start_grok(picked.path)
                if problem:
                    app.notify(problem)
                    return True
                app.pop()
                return True
            app.pop()
            app.open_folder(picked.path)
            return True
        if dismiss(event):
            app.pop()
            return True
        return False

    def tick(self, app: App) -> bool:
        return False

    def hints(self, app: App) -> list[tuple[str, str]]:
        return [("enter", "open"), ("esc", "back")]


SCREEN = Folders
