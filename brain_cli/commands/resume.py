"""brain resume: open a thread on the screen.

The screen belongs to another lane. Until it is here, a bad id still fails,
and a good one says to use `brain show` rather than pretending a screen opened.
When the screen lands, this writes the thread id where that lane reads it.
"""

from __future__ import annotations

import os
from typing import Any

from brain_cli.commands._common import chosen, folder_of, report, resolve
from brain_cli.contracts import BrainError, Command, Context, Thread


def add_args(parser: Any) -> None:
    parser.add_argument("name", nargs="?", help='an id, the start of one, or "last"')


def run(args: Any, context: Context) -> int:
    try:
        return _run(args, context)
    except BrainError as error:
        return report(context, error)


def _remember(context: Context, thread: Thread) -> None:
    marker = context.home / "open-thread"
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(thread.id + "\n", encoding="utf-8")
    except OSError as exc:
        raise BrainError("storage", "Could not remember the open thread.", f"brain show {thread.id}") from exc


def _launch(context: Context, thread: Thread, folder: str | None) -> int:
    if not context.console.tty or not context.console.in_tty:
        raise BrainError("usage", "The screen needs a terminal.", f"brain show {thread.id}")
    try:
        from brain_cli.app import run as app_run
        from brain_cli.ui.term import open_terminal
        from brain_cli.ui.theme import pick_theme
    except ImportError:
        app_run = None
    if app_run is not None:
        theme = pick_theme(context.settings, os.environ)
        terminal = open_terminal(theme)
        _remember(context, thread)
        return int(app_run(context, terminal, folder=folder or ""))
    try:
        from brain_cli import legacy
    except ImportError:
        raise BrainError("terminal", "The screen is not available.", f"brain show {thread.id}") from None
    argv = ["brain", "resume", thread.id]
    if folder:
        argv = ["brain", "-C", folder, "resume", thread.id]
    return int(legacy.main(argv))


def _run(args: Any, context: Context) -> int:
    thread = resolve(context, chosen(args, getattr(args, "name", None)))
    folder = folder_of(context, getattr(args, "folder", None))
    return _launch(context, thread, folder)


COMMAND = Command(
    name="resume",
    help="open a thread on the screen",
    run=run,
    add_args=add_args,
    order=32,
    examples=("brain resume", "brain resume last"),
)
