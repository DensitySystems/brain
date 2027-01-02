"""A picture ask that must not hold the chat open on one long call.

The public door cuts a call at about 100 seconds. Starting a picture returns a
job id at once. The chat keeps showing that a picture is being made, and the
bytes are fetched later. A failure or a slow job is a line in the same chat.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass

from .contracts import Thread

GENERATING = "Generating image"
FAILED = "The image failed."
SLOW = "The image is taking too long. The chat can go on."

_EXPLICIT = re.compile(r"^(?:/image\b|image:)\s*(\S.*?)\s*$", re.IGNORECASE)
_ASK = re.compile(
    r"^(?:please\s+)?(?:draw|paint|sketch|generate|make|create)\s+"
    r"(?:me\s+)?(?:a\s+|an\s+)?(?:picture|image|drawing|painting)\b\s*"
    r"(?:of\s+)?(\S.*?)\s*$",
    re.IGNORECASE,
)
_STATES = {"generating", "ready", "failed", "slow"}


@dataclass(frozen=True)
class ImageView:
    """One look at a picture job. ready is the only state with a file."""

    state: str
    text: str = ""
    path: str = ""
    detail: str = ""
    kind: str = "image"
    job_id: str = ""
    error: str = ""


def picture_prompt(text: str) -> str | None:
    """The picture words, or None when this message is ordinary chat."""
    stripped = text.strip()
    match = _EXPLICIT.match(stripped) or _ASK.match(stripped)
    if match is None:
        return None
    prompt = match.group(1).strip().rstrip(".!?")
    return prompt or None


def image_messages(thread: Thread) -> list[dict[str, str]]:
    """Earlier talk in this thread, for the reply after the picture."""
    rows: list[dict[str, str]] = []
    for message in thread.messages:
        if message.role == "you":
            rows.append({"role": "user", "content": message.text})
        elif message.role == "brain":
            rows.append({"role": "assistant", "content": message.text})
    return rows


def image_from_payload(payload: object) -> tuple[str, ImageView]:
    """job id and state from one tool result. Unknown shapes are a failure."""
    if not isinstance(payload, dict):
        return "", ImageView("failed")
    state = payload.get("state")
    if state not in _STATES:
        state = "failed"
    job = payload.get("job_id")
    text = payload.get("text")
    path = payload.get("path")
    detail = payload.get("detail")
    kind = payload.get("kind")
    error = payload.get("error")
    job_text = job if isinstance(job, str) else ""
    return (
        job_text,
        ImageView(
            state,
            text if isinstance(text, str) else "",
            path if isinstance(path, str) else "",
            detail if isinstance(detail, str) else "",
            kind.strip() if isinstance(kind, str) and kind.strip() else "image",
            job_text,
            error if isinstance(error, str) else "",
        ),
    )


def failed_line(view: ImageView) -> str:
    """A failed picture keeps the old sentence. Any other kind says the file failed."""
    kind = (view.kind or "image").strip() or "image"
    if kind == "image":
        return FAILED
    extra = (view.error or view.detail or "").strip()
    if extra and extra != "The file failed.":
        return "The file failed.\n" + extra
    return "The file failed."


def ready_line(view: ImageView) -> str:
    """What the same chat shows once the file is here."""
    kind = (view.kind or "image").strip() or "image"
    words = view.text.strip() or ("Here is the image." if kind == "image" else "Here is the file.")
    path = view.path.strip()
    if not path:
        return failed_line(view)
    if kind == "image":
        head = f"{words}\nImage: {path}"
    else:
        head = f"{words}\nFile: {path}"
    return "\n".join([
        head,
        f"kind: {kind}",
        f"state: {view.state}",
        f"job_id: {view.job_id}",
        "This file stays in the chat for a follow-up.",
    ])


_SAVED = re.compile(r"(?m)^(?:Image|File):[ \t]*(\S+)\s*$")
_OPEN = re.compile(
    r"^(?:please\s+)?open\s+(?:it|that|the\s+(?:file|picture|image|video|audio))"
    r"\s*\.?\s*$",
    re.IGNORECASE,
)


def saved_path(thread: Thread) -> str:
    """The last saved path printed in this thread. Empty when there is none."""
    found = ""
    for message in getattr(thread, "messages", None) or []:
        text = getattr(message, "text", "") or ""
        for match in _SAVED.finditer(text):
            found = match.group(1)
    return found


def open_ask(text: str) -> bool:
    """True when the person asked to open the file already in this chat."""
    return _OPEN.match(text.strip()) is not None


def _can_open(path: str) -> bool:
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
        return False
    if not os.path.isabs(path):
        return False
    try:
        if os.path.islink(path) or not os.path.isfile(path):
            return False
    except OSError:
        return False
    return True


def _open_with(path: str) -> None:
    subprocess.run(
        ["xdg-open", path],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def open_line(thread: Thread) -> str:
    """Open the saved file, or print the path when this session cannot show it."""
    path = saved_path(thread)
    if not path:
        return "There is no file in this chat."
    if not _can_open(path):
        return f"Saved file: {path}\nCould not open it from here."
    try:
        _open_with(path)
    except Exception:
        return f"Saved file: {path}\nCould not open it from here."
    return f"Opened {path}"
