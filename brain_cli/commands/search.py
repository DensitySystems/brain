"""brain search: find a line in what was said, not only in the title."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from brain_cli.commands._common import chosen, limit_of, open_saved, report, resolve
from brain_cli.contracts import OK, BrainError, Command, Context, Thread
from brain_cli.export import messages_of, one_line, speak_role


@dataclass(frozen=True)
class Hit:
    thread: Thread
    role: str
    line: int
    text: str


def add_args(parser: Any) -> None:
    parser.add_argument("words", nargs="+", help="what to look for")


def run(args: Any, context: Context) -> int:
    try:
        return _run(args, context)
    except BrainError as error:
        return report(context, error)


def _run(args: Any, context: Context) -> int:
    raw = getattr(args, "words", ())
    query = raw.strip() if isinstance(raw, str) else " ".join(str(part) for part in raw).strip()
    if not query:
        raise BrainError("usage", "Nothing to search for.", 'Try: brain search "the words"')
    limit = limit_of(args, 20)
    only = ""
    if getattr(args, "thread", None) or getattr(args, "resume", False):
        only = chosen(args, None)
    found = _hits(context, query, only)[:limit]
    if getattr(args, "json", False):
        context.console.json([
            {
                "id": hit.thread.id,
                "title": hit.thread.title,
                "role": hit.role,
                "line": hit.line,
                "text": hit.text,
            }
            for hit in found
        ])
        return OK
    for hit in found:
        shown = one_line(hit.text)
        if len(shown) > 160:
            shown = shown[:157].rstrip() + "..."
        if hit.role == "title":
            context.console.out(f"{hit.thread.id}  title: {shown}")
        else:
            context.console.out(f"{hit.thread.id}  {hit.line}  {hit.role}: {shown}")
    if not found and context.console.err_tty:
        context.console.err("Nothing matched.")
    return OK


def _hits(context: Context, query: str, only: str) -> list[Hit]:
    # list() does not carry messages. Load each thread so a title-only store still finds the line.
    if only:
        threads = [resolve(context, only)]
    else:
        threads = [open_saved(context, brief.id) for brief in context.store.list(limit=1_000_000)]
    needle = query.casefold()
    found: list[Hit] = []
    for thread in threads:
        found.extend(_in_thread(thread, needle))
    return found


def _in_thread(thread: Thread, needle: str) -> list[Hit]:
    found: list[Hit] = []
    for message in messages_of(thread):
        if message.role in ("step", "error"):
            continue
        role = speak_role(message.role)
        lines = message.text.splitlines() or ([message.text] if message.text else [])
        for number, line in enumerate(lines, start=1):
            if needle in line.casefold():
                found.append(Hit(thread, role, number, line))
    if found:
        return found
    if needle in thread.title.casefold():
        return [Hit(thread, "title", 0, thread.title)]
    return []


COMMAND = Command(
    name="search",
    help="find a line in a thread",
    run=run,
    add_args=add_args,
    order=34,
    examples=('brain search "the bug"', "brain search -t last needle"),
)
