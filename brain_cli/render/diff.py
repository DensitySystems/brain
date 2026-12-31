"""The view of a file change, and whether it is allowed.

A folder must not decide this. ``changes.mode`` is never a project setting:
the open folder is the thing being changed.
"""

from __future__ import annotations

import difflib
import unicodedata

from brain_cli.contracts import Answer, Change, Line, Setting, Style, cells, char_cells, clean

MODES = ("ask", "write", "read-only")

# A project file must not widen what Brain may do to it.
SETTINGS = [
    Setting(
        key="changes.mode",
        default="ask",
        help="ask before a change, write it, or stay read-only",
        kind="choice",
        choices=MODES,
        project=False,
    )
]

_ROLE = {"add": "add", "remove": "remove", "context": "text", "hunk": "hint", "note": "warn"}


def canonical(mode: object) -> str:
    """One of the three modes. Anything else is ask, never write."""
    if mode in ("readonly", "read_only"):
        mode = "read-only"
    if isinstance(mode, str) and mode in MODES:
        return mode
    return "ask"


def next_mode(mode: str) -> str:
    """The mode shift+tab moves to."""
    current = canonical(mode)
    return MODES[(MODES.index(current) + 1) % len(MODES)]


def decide(mode: str) -> Answer | None:
    """Yes or no when the mode already decided. None means the person must see it."""
    chosen = canonical(mode)
    if chosen == "write":
        return "yes"
    if chosen == "read-only":
        return "no"
    return None


def allows(mode: str, answer: Answer | None) -> bool:
    """Whether the file may be written. Read-only is never a yes, and silence is not one either."""
    chosen = canonical(mode)
    if chosen == "read-only" or answer == "no":
        return False
    if answer in ("yes", "always"):
        return True
    return chosen == "write"


def headline(change: Change | None) -> str:
    """The one line that names the file and what would happen to it."""
    if change is None or (change.old is None and change.new is None):
        return "Nothing would change."
    path = _path(change)
    if change.old is None:
        return f"Brain wants to add {path}"
    if change.new is None:
        return f"Brain wants to remove {path}"
    if change.old == change.new:
        return f"Nothing would change in {path}"
    return f"Brain wants to change {path}"


def summary(change: Change | None) -> str:
    """The counts, or a short reason when there is no added or removed line."""
    if change is None or (change.old is None and change.new is None):
        return "nothing would change"
    pieces = _pieces(change)
    added = sum(kind == "add" for kind, _text in pieces)
    removed = sum(kind == "remove" for kind, _text in pieces)
    if change.old is None:
        return f"new file  +{added}"
    if change.new is None:
        return f"remove  -{removed}"
    if change.old == change.new or (added == 0 and removed == 0 and not _ending_changed(change)):
        return "nothing would change"
    if added == 0 and removed == 0:
        return "line endings would change"
    if added and removed:
        return f"+{added}  -{removed}"
    return f"+{added}" if added else f"-{removed}"


def render(change: Change | None, width: int) -> list[Line]:
    """The lines of the change. Each one fits in ``width`` and cannot drive the terminal."""
    if change is None:
        return []
    return [((fit(text, width), Style(_ROLE[kind])),) for kind, text in _pieces(change)]


def plain(change: Change | None, width: int) -> str:
    """The same view as text, for a command and for tests."""
    parts = [fit(headline(change), width), fit(summary(change), width)]
    parts.extend("".join(text for text, _style in line) for line in render(change, width))
    return "\n".join(parts)


def fit(text: str, width: int) -> str:
    """Cut to ``width`` columns. The mark is kept, and a wide character is never split."""
    if width <= 0:
        return ""
    if cells(text) <= width:
        return text
    mark = "..."
    if width <= len(mark):
        return _take(text, width)
    return _take(text, width - len(mark)) + mark


def _path(change: Change) -> str:
    shown = clean(change.path).replace("\n", " ").strip()
    return shown or "this file"


def _lines(text: str | None) -> list[str]:
    if not text:
        return []
    return text.splitlines()


def _safe(line: str) -> tuple[str, bool]:
    """Drop control characters other than a tab. The bool says one was dropped."""
    kept: list[str] = []
    dropped = False
    for ch in line:
        if ch != "\t" and unicodedata.category(ch) == "Cc":
            dropped = True
            continue
        kept.append(ch)
    return "".join(kept), dropped


def _ending(text: str | None) -> str:
    if not text:
        return "none"
    kind = ""
    if "\r\n" in text:
        kind = "crlf"
    bare = text.replace("\r\n", "")
    if "\n" in bare or "\r" in bare:
        other = "lf" if "\n" in bare else "cr"
        kind = "mixed" if kind else other
    return kind or "none"


def _ending_changed(change: Change) -> bool:
    return change.old is not None and change.new is not None and _ending(change.old) != _ending(change.new)


def _pieces(change: Change) -> list[tuple[str, str]]:
    old, new = change.old, change.new
    if old is None and new is None:
        return []
    if old is None:
        return _marked("add", "+", new)
    if new is None:
        return _marked("remove", "-", old)
    if old == new:
        return []
    old_lines, new_lines = _lines(old), _lines(new)
    pieces: list[tuple[str, str]] = []
    hidden = False
    # autojunk would hide a real change in a file of repeated lines.
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    groups = list(matcher.get_grouped_opcodes(3))
    for group in groups:
        a_start, a_end = group[0][1], group[-1][2]
        b_start, b_end = group[0][3], group[-1][4]
        pieces.append(("hunk", f"@@ -{a_start + 1},{a_end - a_start} +{b_start + 1},{b_end - b_start} @@"))
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                hidden = _extend(pieces, "context", " ", old_lines[i1:i2]) or hidden
            elif tag == "delete":
                hidden = _extend(pieces, "remove", "-", old_lines[i1:i2]) or hidden
            elif tag == "insert":
                hidden = _extend(pieces, "add", "+", new_lines[j1:j2]) or hidden
            else:
                hidden = _extend(pieces, "remove", "-", old_lines[i1:i2]) or hidden
                hidden = _extend(pieces, "add", "+", new_lines[j1:j2]) or hidden
    if groups and _ending_changed(change):
        pieces.append(("note", "Line endings would change."))
    if hidden:
        pieces.append(("note", "Control characters are left out of this view."))
    return pieces


def _marked(kind: str, mark: str, text: str | None) -> list[tuple[str, str]]:
    pieces: list[tuple[str, str]] = []
    hidden = _extend(pieces, kind, mark, _lines(text))
    if hidden:
        pieces.append(("note", "Control characters are left out of this view."))
    return pieces


def _extend(pieces: list[tuple[str, str]], kind: str, mark: str, lines: list[str]) -> bool:
    hidden = False
    for line in lines:
        shown, dropped = _safe(line)
        hidden = hidden or dropped
        pieces.append((kind, mark + shown))
    return hidden


def _take(text: str, width: int) -> str:
    out: list[str] = []
    used = 0
    for ch in text:
        wide = char_cells(ch)
        if wide == 0:
            if out:
                out.append(ch)
            continue
        if used + wide > width:
            break
        out.append(ch)
        used += wide
    return "".join(out)
