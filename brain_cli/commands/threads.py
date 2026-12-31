"""brain threads: list what is kept on this computer, newest first."""

from __future__ import annotations

from typing import Any

from brain_cli.commands._common import limit_of, listing_line, report, when_label
from brain_cli.contracts import OK, BrainError, Command, Context


def add_args(parser: Any) -> None:
    parser.add_argument("--ids", action="store_true", help="print only the ids, all of them")


def run(args: Any, context: Context) -> int:
    try:
        return _run(args, context)
    except BrainError as error:
        return report(context, error)


def _run(args: Any, context: Context) -> int:
    limit = limit_of(args, 20)
    ident = bool(getattr(args, "ids", False))
    rows = context.store.list(limit=1_000_000 if ident else limit)
    if ident:
        for thread in rows:
            context.console.out(thread.id)
        return OK
    if getattr(args, "json", False):
        context.console.json([
            {"id": thread.id, "when": when_label(thread.updated), "title": thread.title}
            for thread in rows
        ])
        return OK
    for thread in rows:
        context.console.out(listing_line(thread))
    if not rows and context.store.list(limit=1):
        return OK
    if not rows:
        context.console.err("No threads yet.")
    return OK


COMMAND = Command(
    name="threads",
    help="list threads, newest first",
    run=run,
    add_args=add_args,
    order=30,
    examples=("brain threads", "brain threads --ids", "brain threads --json -n 5"),
)
