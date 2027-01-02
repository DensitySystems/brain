"""Turn a thread into text someone can keep.

JSON and JSON lines stay byte-faithful. Markdown and plain text are cleaned,
so opening them in a terminal cannot run an escape sequence from an old reply.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from brain_cli.contracts import BrainError, Message, Thread, clean

_FENCE = re.compile(r"^\s*```[^\n]*\n(.*?)^\s*```", re.S | re.M)
_LABELS = {
    "you": "You",
    "brain": "Brain",
    "grok": "Brain",
    "note": "Note",
    "error": "Error",
    "step": "Step",
    "title": "Title",
    "fork": "Fork",
}


def messages_of(thread: Thread) -> list[Message]:
    """Messages a person said or Brain answered. A stored seed is not one of them."""
    return [message for message in thread.messages if message.role != "seed"]


def speak_role(role: str) -> str:
    return "brain" if role == "grok" else role


def one_line(text: str) -> str:
    return " ".join(clean(text).split())


def code_blocks(thread: Thread) -> list[str]:
    """Fenced code from Brain's replies, in order. The person's own fences stay put."""
    found: list[str] = []
    for message in messages_of(thread):
        if speak_role(message.role) != "brain":
            continue
        for block in _FENCE.findall(message.text):
            text = block.rstrip("\n")
            if text.strip():
                found.append(text)
    return found


def as_text(thread: Thread) -> str:
    rows = [f"{speak_role(message.role)}: {clean(message.text)}" for message in messages_of(thread)]
    return ("\n\n".join(rows) + "\n") if rows else ""


def show_record(thread: Thread) -> dict[str, object]:
    """The JSON `brain show` has printed since 0.3.1."""
    return {
        "id": thread.id,
        "title": thread.title,
        "messages": [
            {"role": speak_role(message.role), "text": message.text}
            for message in messages_of(thread)
        ],
    }


def _record(message: Message) -> dict[str, str]:
    row = {"role": speak_role(message.role), "text": message.text}
    if message.at:
        row["at"] = message.at
    return row


def archive_record(thread: Thread) -> dict[str, object]:
    return {
        "id": thread.id,
        "title": thread.title,
        "folder": thread.folder,
        "messages": [_record(message) for message in messages_of(thread)],
    }


def as_jsonl(thread: Thread) -> str:
    """Lines the thread store can read back: title, folder, then what was said."""
    rows: list[dict[str, str]] = [{"role": "title", "text": thread.title}]
    if thread.folder:
        rows.append({"role": "folder", "text": thread.folder})
    rows.extend(_record(message) for message in messages_of(thread))
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)


def as_markdown(thread: Thread) -> str:
    title = one_line(thread.title) or "New thread"
    lines = [f"# {title}", "", f"Thread: {thread.id}"]
    if thread.folder:
        lines.append(f"Folder: {thread.folder}")
    lines.append("")
    for message in messages_of(thread):
        lines.append(f"## {_LABELS.get(message.role, message.role)}")
        lines.append("")
        lines.append(clean(message.text).rstrip())
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render(thread: Thread, fmt: str, *, code: bool = False) -> str:
    if code:
        blocks = code_blocks(thread)
        if not blocks:
            raise BrainError("empty", "This thread has no code block.", "Show the whole thread.")
        return "\n\n".join(blocks) + "\n"
    key = "md" if fmt == "markdown" else fmt
    if key == "md":
        return as_markdown(thread)
    if key == "text":
        return as_text(thread)
    if key == "json":
        return json.dumps(archive_record(thread), ensure_ascii=False) + "\n"
    if key == "jsonl":
        return as_jsonl(thread)
    raise BrainError("usage", f"No format {fmt}.", "Use md, text, json or jsonl.")


def write_file(path: Path, text: str) -> None:
    """Replace path by renaming a private temp file, so a crash leaves the old one."""
    if path.exists() and not path.is_file():
        raise BrainError("usage", f"{path} is not a file.", "Pass a file name to --output.")
    parent = path.parent
    if not parent.is_dir():
        raise BrainError("usage", f"No folder {parent}.", "Choose a folder that exists.")
    temporary = parent / f".{path.name}.{os.getpid()}.tmp"
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
    except OSError as exc:
        raise BrainError("storage", f"Could not write {path.name}.", "Check the disk and try again.") from exc
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        os.replace(temporary, path)
    except OSError as exc:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise BrainError("storage", f"Could not write {path.name}.", "Check the disk and try again.") from exc
    try:
        if os.name != "nt":
            os.chmod(path, 0o600)
    except OSError:
        pass
