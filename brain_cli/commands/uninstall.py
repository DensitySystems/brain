"""Remove the installed command. Threads and the sign-in stay unless the person says so."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from brain_cli.contracts import OK, Command, Context

from brain_cli.commands.update import (
    InstallError,
    forget_home,
    installed_archive,
    remove_install,
    tool_sentence,
    which_tool,
)


def run(args: Any, context: Context) -> int:
    # Ask before deleting anything, so a missing answer leaves the copy in place.
    if getattr(args, "forget", False):
        drop = True
    elif context.console.in_tty:
        drop = bool(context.console.confirm("Remove threads and the sign-in?"))
    else:
        drop = False
    kind = which_tool(sys_prefix(), sys_argv0())
    if kind:
        context.console.out(tool_sentence(kind, "uninstall"))
    else:
        archive = installed_archive(sys_argv0())
        if archive is None or not _present(archive):
            context.console.err("No installed copy was found.")
            return 1
        remove_install(archive)
        context.console.out("Removed the installed command.")
    if drop:
        try:
            forget_home(Path(context.home))
        except InstallError as exc:
            context.console.err(exc.message)
            return 1
        context.console.out("Threads and the sign-in were removed.")
    else:
        context.console.out("Threads and the sign-in were kept.")
    return OK


def sys_prefix() -> str:
    import sys

    return sys.prefix


def sys_argv0() -> str:
    import sys

    return sys.argv[0]


def _present(archive: Path) -> bool:
    if archive.is_file() or archive.is_symlink():
        return True
    return archive.with_name("brain.cmd").is_file()


def add_args(parser: Any) -> None:
    parser.add_argument("--forget", action="store_true", help="also remove threads and the sign-in")


COMMAND = Command(
    name="uninstall",
    help="remove the installed command from this computer",
    run=run,
    add_args=add_args,
    order=81,
    examples=("brain uninstall", "brain uninstall --forget"),
)
