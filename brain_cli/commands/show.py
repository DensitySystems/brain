"""brain show: print one thread, or only the code in it."""

from __future__ import annotations

import json
from typing import Any

from brain_cli.commands._common import chosen, report, resolve
from brain_cli.contracts import OK, BrainError, Command, Context
from brain_cli.export import as_text, code_blocks, show_record


def add_args(parser: Any) -> None:
    parser.add_argument("name", nargs="?", help='an id, the start of one, or "last"')
    parser.add_argument("-x", "--code", action="store_true", help="print only the code")


def run(args: Any, context: Context) -> int:
    try:
        return _run(args, context)
    except BrainError as error:
        return report(context, error)


def _run(args: Any, context: Context) -> int:
    thread = resolve(context, chosen(args, getattr(args, "name", None)))
    if getattr(args, "code", False):
        blocks = code_blocks(thread)
        if not blocks:
            raise BrainError("empty", "This thread has no code block.", "Show the whole thread.")
        if getattr(args, "json", False):
            context.console.out(json.dumps(blocks, ensure_ascii=False), end="")
            context.console.out("")
            return OK
        context.console.out("\n\n".join(blocks))
        return OK
    if getattr(args, "json", False):
        context.console.json(show_record(thread))
        return OK
    text = as_text(thread)
    if text:
        context.console.out(text, end="")
    return OK


COMMAND = Command(
    name="show",
    help="print a thread",
    run=run,
    add_args=add_args,
    order=31,
    examples=('brain show last', 'brain show --json', 'brain show -x'),
)
