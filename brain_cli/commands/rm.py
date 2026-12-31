"""brain rm: delete threads from this computer. Nothing goes until there is a yes."""

from __future__ import annotations

from typing import Any

from brain_cli.commands._common import confirm_or_yes, report, resolve
from brain_cli.contracts import OK, REFUSED, BrainError, Command, Context, Thread
from brain_cli.export import one_line


def add_args(parser: Any) -> None:
    parser.add_argument("names", nargs="*", help='an id, the start of one, or "last"')


def run(args: Any, context: Context) -> int:
    try:
        return _run(args, context)
    except BrainError as error:
        return report(context, error)


def _names(args: Any) -> list[str]:
    names = [str(name) for name in (getattr(args, "names", None) or [])]
    flagged = getattr(args, "thread", None)
    if flagged:
        names.insert(0, str(flagged))
    if getattr(args, "resume", False) and "last" not in names:
        names.append("last")
    return names


def _run(args: Any, context: Context) -> int:
    names = _names(args)
    if not names:
        raise BrainError("usage", "Say which thread to delete.", "brain threads")
    # Resolve every name first, so a miss deletes nothing.
    found: list[Thread] = []
    seen: set[str] = set()
    for name in names:
        thread = resolve(context, name)
        if thread.id not in seen:
            seen.add(thread.id)
            found.append(thread)
    asking = not (getattr(args, "yes", False) or getattr(context.console, "yes", False))
    if asking and context.console.in_tty:
        for thread in found:
            context.console.out(f"{thread.id}  {one_line(thread.title)}")
    if not confirm_or_yes(
        context, args, f"Delete {len(found)} for good? [y/N]", "Nothing was deleted.",
        "Add --yes to delete without being asked.",
    ):
        return REFUSED
    for thread in found:
        try:
            context.store.delete(thread.id)
        except BrainError:
            raise
        except KeyError as exc:
            raise BrainError("usage", f"No thread {thread.id}.", "brain threads") from exc
        except OSError as exc:
            raise BrainError("storage", f"Could not delete {thread.id}.", "Check the disk and try again.") from exc
    return OK


COMMAND = Command(
    name="rm",
    help="delete threads from this computer",
    run=run,
    add_args=add_args,
    order=33,
    examples=("brain rm last", "brain rm --yes last other"),
)
