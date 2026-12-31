"""Build one prompt that stays inside the hub's limit.

Worth, highest first: the seed, the folder's notes, the latest message whole,
files attached to it, this turn's steps with the newest kept whole, earlier
messages newest first, then the file list. Anything past the limit is left out.
The latest message is never cut: it is there whole, or the turn is too long.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from .contracts import BrainError, Message, Thread, Workspace
from .notes import read as read_notes

_ATTACH = re.compile(r"(?:^|\s)@(\S+?)#(\d+)-(\d+)(?=\s|$)|(?:^|\s)@(\S+)")

SEED = (
    "You are Density Brain, a standalone builder.\n"
    "Stay inside the folder. Do not run commands, use the web, or start other agents.\n"
    "To list: TOOL list path\n"
    "To read: TOOL read path or TOOL read path#start-end\n"
    "To search: TOOL search words\n"
    "To replace one place: TOOL replace path then <<<OLD>>> the old text <<<NEW>>> the new text <<<END>>>\n"
    "To write: TOOL write path then <<<FILE>>> the whole file <<<END>>>\n"
    "edit is another name for write. Put reads before a change. A change ends that reply.\n"
    "To answer the person, send the message and no TOOL line."
)

PLAIN_SEED = (
    "You are Density Brain. Answer the person directly and plainly. "
    "No folder is open, so you cannot read or write files."
)

_TAIL = "Reply to the latest user message."
_ROLES = {"you": "user", "brain": "assistant", "note": "note"}


@dataclass(frozen=True)
class Prompt:
    text: str
    left_out: int  # Earlier messages that did not fit.
    used: int


def build(thread: Thread, workspace: Workspace | None, steps: Sequence[str], limit: int) -> Prompt:
    """The prompt for this turn. Raises BrainError too_long when the latest message cannot fit."""
    seed = SEED if workspace is not None else PLAIN_SEED
    notes = read_notes(workspace.root) if workspace is not None else ""
    last = _latest_index(thread)
    latest = thread.messages[last].text if last >= 0 else ""
    earlier = [_line(msg) for msg in thread.messages[: max(0, last)] if msg.role in _ROLES]
    attached = _attachments(latest, workspace)
    listing = _listing(workspace)

    frame = _render(seed, notes, "", [], latest, [], [])
    empty = _render(seed, notes, "", [], "", [], [])
    room = limit - len(empty)
    if len(latest) > room:
        fit = max(0, room)
        raise BrainError(
            "too_long",
            f"That is {len(latest):,} characters. Brain takes {fit:,} here.",
            "Send a file with -f, or a part of it.",
        )

    kept_files: list[str] = []
    for item in attached:
        if _fits(seed, notes, "", [], latest, [*kept_files, item], [], limit):
            kept_files.append(item)

    kept_steps: list[str] = []
    for step in reversed(list(steps)):
        trial = [step, *kept_steps]
        if _fits(seed, notes, "", [], latest, kept_files, trial, limit):
            kept_steps.insert(0, step)
            continue
        if not kept_steps:
            cut = _cut_step(step, seed, notes, latest, kept_files, limit)
            if cut:
                kept_steps = [cut]
        break

    kept_earlier: list[str] = []
    left_out = 0
    ordered = list(reversed(earlier))
    for at, line in enumerate(ordered):
        if _fits(seed, notes, "", [line, *kept_earlier], latest, kept_files, kept_steps, limit):
            kept_earlier.insert(0, line)
        else:
            left_out = len(ordered) - at
            break

    files = listing
    if files and not _fits(seed, notes, files, kept_earlier, latest, kept_files, kept_steps, limit):
        rows = files.splitlines()
        while rows and not _fits(
            seed, notes, "\n".join(rows), kept_earlier, latest, kept_files, kept_steps, limit
        ):
            rows.pop()
        files = "\n".join(rows)

    text = _render(seed, notes, files, kept_earlier, latest, kept_files, kept_steps)
    if len(text) > limit:  # The frame was checked; optional parts must not push it over.
        text = frame
        left_out = len(earlier)
    return Prompt(text, left_out, len(text))


def _latest_index(thread: Thread) -> int:
    for index in range(len(thread.messages) - 1, -1, -1):
        if thread.messages[index].role == "you":
            return index
    return -1


def _line(msg: Message) -> str:
    return f"{_ROLES[msg.role]}: {msg.text}"


def _render(
    seed: str,
    notes: str,
    files: str,
    earlier: list[str],
    latest: str,
    attached: list[str],
    steps: list[str],
) -> str:
    chunks = [seed]
    if notes:
        chunks.append("Notes:\n" + notes)
    if files:
        chunks.append("Files:\n" + files)
    chunks.extend(earlier)
    chunks.append("user: " + latest)
    if attached:
        chunks.append("Attached:\n" + "\n\n".join(attached))
    chunks.extend(steps)
    chunks.append(_TAIL)
    return "\n\n".join(chunks)


def _fits(
    seed: str,
    notes: str,
    files: str,
    earlier: list[str],
    latest: str,
    attached: list[str],
    steps: list[str],
    limit: int,
) -> bool:
    return len(_render(seed, notes, files, earlier, latest, attached, steps)) <= limit


def _cut_step(step: str, seed: str, notes: str, latest: str, attached: list[str], limit: int) -> str:
    """The newest step is kept whole when it fits, and cut only when it is the one that does not."""
    note = "\nThis was cut."
    best = ""
    lo, hi = 0, len(step)
    while lo <= hi:
        mid = (lo + hi) // 2
        candidate = step[:mid] + note
        if _fits(seed, notes, "", [], latest, attached, [candidate], limit):
            best = candidate
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def _attachments(latest: str, workspace: Workspace | None) -> list[str]:
    if workspace is None:
        return []
    found: list[str] = []
    for match in _ATTACH.finditer(latest):
        if match.group(4):
            path, start, end = match.group(4), None, None
        else:
            path, start, end = match.group(1), int(match.group(2)), int(match.group(3))
        found.append(_one_file(workspace, path, start, end))
    return found


def _one_file(workspace: Workspace, path: str, start: int | None, end: int | None) -> str:
    label = path if start is None else f"{path}#{start}-{end}"
    try:
        text = workspace.read(path)
    except BrainError as error:
        return f"@{label}\n{error.message}"
    if start is not None and end is not None:
        lines = text.splitlines()
        lo, hi = (start, end) if start <= end else (end, start)
        text = "\n".join(lines[max(0, lo - 1) : hi])
    return f"@{label}\n{text}"


def _listing(workspace: Workspace | None) -> str:
    if workspace is None:
        return ""
    try:
        names = workspace.files()
    except (OSError, BrainError):
        return ""
    return "\n".join(names)
