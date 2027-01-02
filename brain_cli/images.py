"""A picture ask that must not hold the chat open on one long call.

The public door cuts a call at about 100 seconds. Starting a picture returns a
job id at once. The chat keeps showing that a picture is being made, and the
bytes are fetched later. A failure or a slow job is a line in the same chat.
"""

from __future__ import annotations

import re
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
    return (
        job if isinstance(job, str) else "",
        ImageView(
            state,
            text if isinstance(text, str) else "",
            path if isinstance(path, str) else "",
            detail if isinstance(detail, str) else "",
        ),
    )


def ready_line(view: ImageView) -> str:
    """What the same chat shows once the file is here."""
    words = view.text.strip() or "Here is the image."
    path = view.path.strip()
    if not path:
        return FAILED
    return f"{words}\nImage: {path}"
