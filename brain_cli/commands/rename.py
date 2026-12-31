"""brain rename: give a thread a title that is not its first line."""

from __future__ import annotations

from typing import Any

from brain_cli.contracts import OK, BrainError, Command, Context
from brain_cli.commands._common import chosen, report, resolve
from brain_cli.export import one_line


def add_args(parser: Any) -> None:
    parser.add_argument("title", nargs="+", help="the new title")


def run(args: Any, context: Context) -> int:
    try:
        return _run(args, context)
    except BrainError as error:
        return report(context, error)


def _title(args: Any) -> str:
    raw = getattr(args, "title", "")
    if isinstance(raw, str):
        text = raw
    else:
        text = " ".join(str(part) for part in raw)
    return one_line(text)


def _run(args: Any, context: Context) -> int:
    title = _title(args)
    if not title:
        raise BrainError("usage", "A thread needs a title.")
    thread = resolve(context, chosen(args, None))
    context.store.rename(thread, title)
    if getattr(args, "json", False):
        context.console.json({"id": thread.id, "title": thread.title})
        return OK
    context.console.out(f"{thread.id}  {one_line(thread.title)}")
    return OK


COMMAND = Command(
    name="rename",
    help="give a thread a new title",
    run=run,
    add_args=add_args,
    order=36,
    examples=('brain rename "a better title"', 'brain rename -t last "a better title"'),
)
