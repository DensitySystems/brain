"""brain undo. Puts back the last file changes in a folder, after a restart too."""

from __future__ import annotations

from typing import Any

from brain_cli.contracts import OK, BrainError, Command, Context


def add_args(parser: Any) -> None:
    parser.add_argument("folder", nargs="?", default="", help="folder to take back")


def run(args: Any, ctx: Context) -> int:
    folder = str(getattr(args, "folder", "") or "") or str(ctx.cwd)
    try:
        changes = ctx.open_folder(folder).undo()
    except BrainError as error:
        ctx.console.err(f"{error.message} {error.hint}".strip())
        return error.exit_code
    ctx.console.out("Took back " + ", ".join(change.path for change in changes) + ".")
    return OK


COMMAND = Command(
    name="undo",
    help="take back the last file changes in a folder",
    run=run,
    add_args=add_args,
    order=40,
    examples=("brain undo", "brain undo ~/work/site"),
)
