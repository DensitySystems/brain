"""brain fork: copy a thread, and optionally only the first messages."""

from __future__ import annotations

from typing import Any

from brain_cli.commands._common import chosen, report, resolve
from brain_cli.contracts import OK, BrainError, Command, Context
from brain_cli.export import one_line


def add_args(parser: Any) -> None:
    parser.add_argument("name", nargs="?", help='an id, the start of one, or "last"')
    parser.add_argument("--upto", type=int, help="copy only this many messages")


def run(args: Any, context: Context) -> int:
    try:
        return _run(args, context)
    except BrainError as error:
        return report(context, error)


def _run(args: Any, context: Context) -> int:
    thread = resolve(context, chosen(args, getattr(args, "name", None)))
    upto = getattr(args, "upto", None)
    if upto is None:
        upto = len(thread.messages)
    elif not isinstance(upto, int) or upto < 0:
        raise BrainError("usage", "Keep zero or more messages.", "Leave --upto off to copy the whole thread.")
    copy = context.store.fork(thread, upto)
    if getattr(args, "json", False):
        context.console.json({
            "id": copy.id,
            "title": copy.title,
            "from": thread.id,
            "messages": len(copy.messages),
        })
        return OK
    context.console.out(f"{copy.id}  {one_line(copy.title)}")
    return OK


COMMAND = Command(
    name="fork",
    help="copy a thread",
    run=run,
    add_args=add_args,
    order=37,
    examples=("brain fork", "brain fork last --upto 2"),
)
