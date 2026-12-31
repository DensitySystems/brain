"""brain export: save a thread as Markdown, plain text, JSON or JSON lines."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from brain_cli.commands._common import chosen, confirm_or_yes, output_of, report, resolve
from brain_cli.contracts import OK, REFUSED, BrainError, Command, Context
from brain_cli.export import code_blocks, render, write_file


def add_args(parser: Any) -> None:
    parser.add_argument("name", nargs="?", help='an id, the start of one, or "last"')
    parser.add_argument(
        "--format", choices=("md", "markdown", "text", "json", "jsonl"), help="md, text, json or jsonl",
    )
    parser.add_argument("-x", "--code", action="store_true", help="print only the code")


def run(args: Any, context: Context) -> int:
    try:
        return _run(args, context)
    except BrainError as error:
        return report(context, error)


def _format(args: Any) -> str:
    chosen_format = getattr(args, "format", None)
    if getattr(args, "json", False):
        if chosen_format not in (None, "json"):
            raise BrainError("usage", "--json and --format disagree.", "Use one of them.")
        return "json"
    return chosen_format or "md"


def _body(thread: Any, fmt: str, code: bool) -> str:
    if code and fmt == "json":
        blocks = code_blocks(thread)
        if not blocks:
            raise BrainError("empty", "This thread has no code block.", "Show the whole thread.")
        return json.dumps(blocks, ensure_ascii=False) + "\n"
    return render(thread, fmt, code=code)


def _run(args: Any, context: Context) -> int:
    thread = resolve(context, chosen(args, getattr(args, "name", None)))
    text = _body(thread, _format(args), bool(getattr(args, "code", False)))
    destination = output_of(args)
    if destination is None:
        context.console.out(text, end="")
        return OK
    path = Path(destination).expanduser()
    if not path.is_absolute():
        path = context.cwd / path
    if path.exists() and not confirm_or_yes(
        context, args, f"Replace {path.name}? [y/N]", "Nothing was written.",
        f"{path} is already there. Add --yes to replace it.",
    ):
        return REFUSED
    write_file(path, text)
    if context.console.err_tty and not getattr(context.console, "quiet", False):
        context.console.err(f"Wrote {path}.")
    return OK


COMMAND = Command(
    name="export",
    help="save a thread as a file",
    run=run,
    add_args=add_args,
    order=35,
    examples=("brain export", "brain export -o thread.md", "brain export --format jsonl -o thread.jsonl"),
)
