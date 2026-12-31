"""Project notes from the open folder. Text for Brain, never a setting."""

from __future__ import annotations

from pathlib import Path

# Long enough for a real note, short enough that the prompt still has room.
CAP = 1200

_seen: set[str] = set()


def read(root: Path) -> str:
    """BRAIN.md, at most CAP characters. Empty when the folder has none."""
    try:
        text = (root / "BRAIN.md").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text[:CAP]


def first_open(root: Path, seen: set[str] | None = None) -> str:
    """One sentence the first time this folder's notes are opened, then nothing.

    The note informs Brain. It does not change a setting, so the person is told that once.
    """
    if not read(root):
        return ""
    try:
        key = str(root.resolve())
    except OSError:
        key = str(root)
    bag = _seen if seen is None else seen
    if key in bag:
        return ""
    bag.add(key)
    return "This folder has notes in BRAIN.md. They inform Brain and change no setting."


def forget(root: Path | None = None) -> None:
    """Drop the remembered first look. Tests start from a clean process."""
    if root is None:
        _seen.clear()
        return
    try:
        _seen.discard(str(root.resolve()))
    except OSError:
        _seen.discard(str(root))
