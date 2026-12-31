"""Shared bits for the thread commands. The loader skips a module whose name starts with _."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from brain_cli.contracts import BrainError, Context, Thread
from brain_cli.export import one_line


def report(context: Context, error: BrainError) -> int:
    text = error.message if not error.hint else f"{error.message} {error.hint}"
    context.console.err(text)
    return error.exit_code


def limit_of(args: Any, default: int) -> int:
    value = getattr(args, "limit", None)
    if value is None:
        return default
    if not isinstance(value, int) or value < 0:
        raise BrainError("usage", "How many has to be zero or more.")
    return value


def chosen(args: Any, positional: str | None = None) -> str:
    """The thread a command applies to. -t, -c and a positional id all mean one thread."""
    flagged = getattr(args, "thread", None) or ""
    if flagged and positional and flagged != positional:
        raise BrainError("usage", "Say one thread, not two.", "Use the id, or -t, not both.")
    if getattr(args, "resume", False) and (flagged or positional) not in ("", "last"):
        raise BrainError("usage", "Continue the last thread, or name one.", "Use -c or -t, not both.")
    if getattr(args, "resume", False):
        return "last"
    return str(flagged or positional or "last")


def resolve(context: Context, name: str) -> Thread:
    """The thread and its messages. find() may return a summary, so load() follows."""
    try:
        found = context.store.find(name)
    except BrainError:
        raise
    except KeyError as exc:
        raise BrainError("usage", f"No single thread matches {name}.", "brain threads") from exc
    except OSError as exc:
        raise BrainError("storage", "A thread could not be read.", "brain threads") from exc
    try:
        return context.store.load(found.id)
    except BrainError:
        raise
    except KeyError as exc:
        raise BrainError("usage", f"No thread {found.id}.", "brain threads") from exc
    except OSError as exc:
        raise BrainError("storage", "A thread could not be read.", "brain threads") from exc


def open_saved(context: Context, thread_id: str) -> Thread:
    try:
        return context.store.load(thread_id)
    except BrainError:
        raise
    except KeyError as exc:
        raise BrainError("usage", f"No thread {thread_id}.", "brain threads") from exc
    except OSError as exc:
        raise BrainError("storage", "A thread could not be read.", "brain threads") from exc


def when_label(updated: float) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(updated))
    except (OverflowError, OSError, ValueError):
        return ""


def listing_line(thread: Thread) -> str:
    return f"{thread.id:18}  {when_label(thread.updated)}  {one_line(thread.title)}"


def folder_of(context: Context, raw: str | None) -> str | None:
    if not raw:
        return None
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = context.cwd / path
    if not path.is_dir():
        raise BrainError("usage", f"No folder {raw}.", "Pass a folder that exists.")
    return str(path.resolve())


def output_of(args: Any) -> str | None:
    """A path to write, or None for stdout. `-` is stdout, as everywhere else."""
    value = getattr(args, "output", None)
    if value in (None, "", "-"):
        return None
    return str(value)


def confirm_or_yes(context: Context, args: Any, question: str, refusal: str, unattended: str) -> bool:
    if getattr(args, "yes", False) or getattr(context.console, "yes", False):
        return True
    if not context.console.in_tty:
        raise BrainError("usage", unattended)
    if context.console.confirm(question):
        return True
    context.console.err(refusal)
    return False
