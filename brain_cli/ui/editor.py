"""The draft: events in, text and cursor out. Nothing here touches the screen.

Up and Down move by the rows `layout` would draw, then through what was sent.
The draft file is skipped while those rows are showing so a kill still offers
the unsent text, which is already on disk.
"""

from __future__ import annotations

import os
import unicodedata
from pathlib import Path

from ..contracts import InputEvent, Key, Paste, Resize, Scroll, cells
from .history import History

_UNDO_CAP = 200
_State = tuple[str, int, tuple[tuple[int, int, str], ...]]


def _chmod(path: Path, mode: int) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _write_private(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    _chmod(tmp, 0o600)
    os.replace(tmp, path)
    _chmod(path, 0o600)


def _attaches(ch: str) -> bool:
    if unicodedata.category(ch) in ("Mn", "Mc", "Me"):
        return True
    code = ord(ch)
    if 0x1F3FB <= code <= 0x1F3FF:
        return True
    return 0xE0020 <= code <= 0xE007F


def _regional(ch: str) -> bool:
    return 0x1F1E6 <= ord(ch) <= 0x1F1FF


def _continues(text: str, index: int) -> bool:
    """True when text[index] is still the same character a person sees."""
    if index <= 0:
        return False
    ch = text[index]
    prev = text[index - 1]
    if ch == "\n" or prev == "\n":
        return False
    if _attaches(ch) or ch == "\u200d" or prev == "\u200d":
        return True
    if _regional(ch) and _regional(prev):
        run = 1
        cursor = index
        while cursor > 0 and _regional(text[cursor - 1]):
            run += 1
            cursor -= 1
        return run % 2 == 0
    return False


def _grapheme_end(text: str, start: int) -> int:
    """One flag, one family, or a base plus its accent. Never past a newline."""
    limit = len(text)
    if start >= limit:
        return limit
    if text[start] == "\n":
        return start + 1
    end = start + 1
    if _regional(text[start]):
        if end < limit and _regional(text[end]):
            end += 1
        while end < limit and _attaches(text[end]):
            end += 1
        return end
    while end < limit and _continues(text, end):
        end += 1
    return end


def _grapheme_start(text: str, index: int) -> int:
    if index <= 0:
        return 0
    start = index - 1
    while start > 0 and _continues(text, start):
        start -= 1
    return start


def _plain_segments(text: str, start: int, end: int) -> list[tuple[int, int, str]]:
    segments: list[tuple[int, int, str]] = []
    index = start
    while index < end:
        if text[index] == "\n":
            segments.append((index, index + 1, "\n"))
            index += 1
            continue
        nxt = _grapheme_end(text, index)
        if nxt > end or nxt <= index:
            nxt = min(end, index + 1)
        segments.append((index, nxt, text[index:nxt]))
        index = nxt
    return segments


def _paste_label(text: str) -> str | None:
    """A paste of several lines is one chip. One line is typed text."""
    if "\n" not in text:
        return None
    count = text.count("\n") if text.endswith("\n") else text.count("\n") + 1
    if count < 2:
        return None
    return f"[pasted {count} line]" if count == 1 else f"[pasted {count} lines]"


def _typed_char(key: Key) -> str | None:
    if key.ctrl or key.alt:
        return None
    if key.name == "space":
        return " "
    if len(key.name) != 1 or not key.name.isprintable():
        return None
    if key.shift and key.name.isalpha():
        return key.name.upper()
    return key.name


class Editor:
    """Multi-line draft. `key` is false when the screen still has to act."""

    def __init__(
        self,
        history: History | None = None,
        draft: str | Path | None = None,
        width: int = 80,
    ) -> None:
        self._history = history if history is not None else History()
        self._draft = Path(draft) if draft is not None else None
        self._width = width if width > 0 else 1
        self._text = ""
        self._cursor = 0
        self._atoms: list[tuple[int, int, str]] = []
        self._undo: list[_State] = []
        self._redo: list[_State] = []
        self._kills: list[str] = []
        self._kill_at = 0
        self._yank_index = 0
        self._yank_at = 0
        self._last_edit = ""
        self._goal_col: int | None = None
        self._browsing = False
        self._pending: _State | None = None
        self._hist_i = 0
        self._searching = False
        self._query = ""
        self._matches: list[str] = []
        self._match_i = 0
        self._saved: _State = ("", 0, ())
        self._stash: _State | None = None
        self._esc_armed = False
        self._rows: list[str] = [""]
        self._points: list[tuple[int, int, int]] = [(0, 0, 0)]
        self.recovered = False
        self.offered: str | None = None
        self._load_draft()
        self._load_stash()

    @property
    def text(self) -> str:
        return self._text

    @text.setter
    def text(self, value: str) -> None:
        self.set(value)

    @property
    def cursor(self) -> int:
        return self._cursor

    @cursor.setter
    def cursor(self, value: int) -> None:
        self._cursor = self._clamp(value)
        self._goal_col = None
        self._last_edit = ""

    @property
    def searching(self) -> bool:
        return self._searching

    @property
    def query(self) -> str:
        return self._query

    def set(self, text: str) -> None:
        self._searching = False
        self._browsing = False
        self._pending = None
        self._query = ""
        self._text = text
        self._cursor = len(text)
        self._atoms = []
        self._undo.clear()
        self._redo.clear()
        self._goal_col = None
        self._last_edit = ""
        self._esc_armed = False
        self._save_draft()

    def insert(self, text: str) -> None:
        self._exit_search_for_edit()
        self._splice(self._cursor, self._cursor, text)
        self._last_edit = "insert"
        self._goal_col = None

    def take(self) -> str:
        """Empty the draft, keep what was sent, and give the text back."""
        if self._searching:
            self._commit_search()
        text = self._text
        if self._browsing and self._pending is not None and self._pending[0] and self._pending[0] != text:
            self._stash = self._pending
            self._persist_stash()
        self._history.add(text)
        self._browsing = False
        self._pending = None
        self._searching = False
        self._query = ""
        self._text = ""
        self._cursor = 0
        self._atoms = []
        self._undo.clear()
        self._redo.clear()
        self._goal_col = None
        self._last_edit = ""
        self._save_draft()
        return text

    def undo(self) -> bool:
        if self._searching:
            self._cancel_search()
        if not self._undo:
            return False
        self._redo.append(self._capture())
        self._apply(self._undo.pop(), record=False)
        self._browsing = False
        self._pending = None
        self._last_edit = ""
        return True

    def redo(self) -> bool:
        if self._searching:
            self._commit_search()
        if not self._redo:
            return False
        self._undo.append(self._capture())
        self._apply(self._redo.pop(), record=False)
        self._last_edit = ""
        return True

    def offer(self) -> str | None:
        """The unsent draft a crash left behind, if there was one."""
        return self.offered

    def word_at(self) -> tuple[int, str]:
        """Where the word under the cursor starts, and the word."""
        text = self._text
        index = self._clamp(self._cursor)
        if index > 0 and (index == len(text) or text[index].isspace()) and not text[index - 1].isspace():
            index -= 1
        if index >= len(text) or text[index].isspace():
            return index, ""
        start = index
        while start > 0 and not text[start - 1].isspace():
            start -= 1
        end = index + 1
        while end < len(text) and not text[end].isspace():
            end += 1
        return start, text[start:end]

    def layout(self, width: int) -> tuple[list[str], int, int]:
        """Rows as they look, then the cursor's row and column."""
        self._width = width if width > 0 else 1
        segments = self._segments()
        rows: list[list[str]] = [[]]
        widths = [0]
        points: list[tuple[int, int, int]] = []
        for start, _end, visual in segments:
            if visual == "\n":
                points.append((len(rows) - 1, widths[-1], start))
                rows.append([])
                widths.append(0)
                continue
            wide = cells(visual)
            if widths[-1] > 0 and wide > 0 and widths[-1] + wide > self._width:
                rows.append([])
                widths.append(0)
            points.append((len(rows) - 1, widths[-1], start))
            rows[-1].append(visual)
            widths[-1] += wide
        if not points or points[-1][2] != len(self._text):
            points.append((len(rows) - 1, widths[-1], len(self._text)))
        self._rows = ["".join(parts) for parts in rows] or [""]
        self._points = points or [(0, 0, 0)]
        row, col = self._point_for(self._cursor)
        return self._rows, row, col

    def key(self, event: InputEvent) -> bool:
        """False when the key is not an editing key."""
        if isinstance(event, Paste):
            self._esc_armed = False
            self._exit_search_for_edit()
            return self._paste(event)
        if isinstance(event, Resize):
            if event.cols > 0:
                self._width = event.cols
            return False
        if isinstance(event, Scroll) or not isinstance(event, Key):
            return False
        if self._searching:
            return self._search_key(event)
        bare_esc = event.name == "esc" and not (event.ctrl or event.alt or event.shift)
        if not bare_esc:
            self._esc_armed = False
        return self._command(event)

    def _command(self, key: Key) -> bool:
        name = key.name
        if name == "esc" and not (key.ctrl or key.alt or key.shift):
            if self._esc_armed and self._text:
                self._esc_armed = False
                self._history.add(self._text)
                self._clear_text()
                return True
            self._esc_armed = True
            return False
        if name == "enter" and not key.ctrl:
            if key.shift or key.alt:
                self._splice(self._cursor, self._cursor, "\n")
                return True
            if self._cursor > 0 and self._text[self._cursor - 1] == "\\":
                self._splice(self._cursor - 1, self._cursor, "\n")
                return True
            return False
        if name == "j" and key.ctrl and not key.alt:
            self._splice(self._cursor, self._cursor, "\n")
            return True
        if name == "c" and key.ctrl and not key.alt:
            if not self._text:
                return False
            self._clear_text()
            return True
        if name == "d" and key.ctrl and not key.alt:
            if not self._text:
                return False
            self._delete_forward()
            return True
        if name == "s" and key.ctrl and not key.alt:
            self._toggle_stash()
            return True
        if name == "r" and key.ctrl and not key.alt:
            self._begin_search()
            return True
        if key.ctrl and not key.alt and name in ("_", "-"):
            self.undo()
            return True
        if key.alt and not key.ctrl and name in ("_", "-"):
            self.redo()
            return True
        if name in ("up", "down") and not key.ctrl:
            self._vertical(-1 if name == "up" else 1)
            return True
        if name in ("left", "right") and not key.ctrl:
            self._horizontal(-1 if name == "left" else 1)
            return True
        if name == "b" and key.ctrl and not key.alt:
            self._horizontal(-1)
            return True
        if name == "f" and key.ctrl and not key.alt:
            self._horizontal(1)
            return True
        if name in ("home", "end") or (key.ctrl and not key.alt and name in ("a", "e")):
            self._line_edge(start=name in ("home", "a"))
            return True
        if name == "backspace" and not key.ctrl:
            self._backspace()
            return True
        if name == "delete" and not (key.ctrl or key.alt):
            self._delete_forward()
            return True
        if name == "k" and key.ctrl and not key.alt:
            self._kill_end()
            return True
        if name == "u" and key.ctrl and not key.alt:
            self._kill_start()
            return True
        if name == "w" and key.ctrl and not key.alt:
            self._kill_word()
            return True
        if name == "y" and key.ctrl and not key.alt:
            self._yank()
            return True
        if name == "y" and key.alt and not key.ctrl:
            self._yank_pop()
            return True
        typed = _typed_char(key)
        if typed is not None:
            self._splice(self._cursor, self._cursor, typed)
            self._last_edit = "type"
            self._goal_col = None
            return True
        return False

    def _search_key(self, key: Key) -> bool:
        name = key.name
        if name == "esc" and not (key.ctrl or key.alt or key.shift):
            self._cancel_search()
            return True
        if name == "enter" and not (key.shift or key.alt or key.ctrl):
            self._commit_search()
            return False
        if (name == "r" and key.ctrl and not key.alt) or (name == "up" and not key.ctrl):
            self._search_move(1)
            return True
        if name == "down" and not key.ctrl:
            self._search_move(-1)
            return True
        if name == "backspace" and not (key.ctrl or key.alt):
            self._query = self._query[:-1]
            self._match_i = 0
            self._matches = self._history.search(self._query)
            self._apply_search()
            return True
        typed = _typed_char(key)
        if typed is not None:
            self._query += typed
            self._match_i = 0
            self._matches = self._history.search(self._query)
            self._apply_search()
            return True
        self._commit_search()
        return self._command(key)

    def _begin_search(self) -> None:
        self._saved = self._capture()
        self._searching = True
        self._esc_armed = False
        self._query = ""
        self._match_i = 0
        self._matches = self._history.search("")
        self._apply_search()

    def _apply_search(self) -> None:
        if not self._matches:
            self._apply(self._saved, record=False)
            return
        if self._match_i >= len(self._matches):
            self._match_i = len(self._matches) - 1
        if self._match_i < 0:
            self._match_i = 0
        chosen = self._matches[self._match_i]
        self._text = chosen
        self._cursor = len(chosen)
        self._atoms = []

    def _search_move(self, delta: int) -> None:
        if not self._matches:
            self._matches = self._history.search(self._query)
        nxt = self._match_i + delta
        if nxt < 0 or nxt >= len(self._matches):
            return
        self._match_i = nxt
        self._apply_search()

    def _cancel_search(self) -> None:
        self._searching = False
        self._query = ""
        self._esc_armed = False
        self._apply(self._saved, record=False)

    def _commit_search(self) -> None:
        saved = self._saved
        self._searching = False
        self._query = ""
        if self._capture() != saved:
            self._undo.append(saved)
            if len(self._undo) > _UNDO_CAP:
                del self._undo[0]
            self._redo.clear()
        self._save_draft()

    def _exit_search_for_edit(self) -> None:
        if self._searching:
            self._commit_search()

    def _paste(self, paste: Paste) -> bool:
        text = paste.text
        if not text:
            return True
        label = _paste_label(text)
        start = self._cursor
        self._splice(start, start, text)
        if label is not None:
            self._atoms.append((start, start + len(text), label))
        self._last_edit = "paste"
        self._goal_col = None
        return True

    def _vertical(self, delta: int) -> None:
        self.layout(self._width)
        row, col = self._point_for(self._cursor)
        if self._goal_col is None:
            self._goal_col = col
        target = row + delta
        if target < 0:
            self._older()
            return
        if target >= len(self._rows):
            self._newer()
            return
        self._cursor = self._cursor_on_row(target, self._goal_col)
        self._last_edit = ""

    def _horizontal(self, delta: int) -> None:
        self._goal_col = None
        self._last_edit = ""
        if delta < 0:
            if self._cursor <= 0:
                return
            for start, end, _label in self._atoms:
                if end == self._cursor or start < self._cursor < end:
                    self._cursor = start
                    return
            self._cursor = _grapheme_start(self._text, self._cursor)
            return
        if self._cursor >= len(self._text):
            return
        for start, end, _label in self._atoms:
            if start == self._cursor or start < self._cursor < end:
                self._cursor = end
                return
        self._cursor = _grapheme_end(self._text, self._cursor)

    def _line_edge(self, start: bool) -> None:
        self._goal_col = None
        self._last_edit = ""
        text = self._text
        if start:
            self._cursor = text.rfind("\n", 0, self._cursor) + 1
            return
        end = text.find("\n", self._cursor)
        self._cursor = len(text) if end < 0 else end

    def _backspace(self) -> None:
        self._goal_col = None
        if self._cursor <= 0:
            return
        for start, end, _label in self._atoms:
            if end == self._cursor or start < self._cursor <= end:
                self._splice(start, end, "")
                self._last_edit = "delete"
                return
        begin = _grapheme_start(self._text, self._cursor)
        self._splice(begin, self._cursor, "")
        self._last_edit = "delete"

    def _delete_forward(self) -> None:
        self._goal_col = None
        if self._cursor >= len(self._text):
            return
        for start, end, _label in self._atoms:
            if start == self._cursor or start <= self._cursor < end:
                self._splice(start, end, "")
                self._last_edit = "delete"
                return
        end = _grapheme_end(self._text, self._cursor)
        self._splice(self._cursor, end, "")
        self._last_edit = "delete"

    def _kill_end(self) -> None:
        _start, end = self._line_bounds()
        if self._cursor < end:
            self._kill(self._cursor, end, "right")
            return
        if self._cursor < len(self._text) and self._text[self._cursor] == "\n":
            self._kill(self._cursor, self._cursor + 1, "right")

    def _kill_start(self) -> None:
        start, _end = self._line_bounds()
        if self._cursor > start:
            self._kill(start, self._cursor, "left")

    def _kill_word(self) -> None:
        if self._cursor <= 0:
            return
        index = self._cursor
        text = self._text
        while index > 0 and text[index - 1].isspace():
            index -= 1
        while index > 0 and not text[index - 1].isspace():
            index -= 1
        if index < self._cursor:
            self._kill(index, self._cursor, "left")

    def _kill(self, start: int, end: int, side: str) -> None:
        if start >= end:
            return
        cut = self._text[start:end]
        if self._last_edit == "kill" and self._kills and self._kill_at == (start if side == "right" else end):
            if side == "right":
                self._kills[-1] = self._kills[-1] + cut
            else:
                self._kills[-1] = cut + self._kills[-1]
        else:
            self._kills.append(cut)
        self._splice(start, end, "")
        self._kill_at = self._cursor
        self._last_edit = "kill"
        self._goal_col = None

    def _yank(self) -> None:
        if not self._kills:
            return
        self._yank_index = len(self._kills) - 1
        text = self._kills[self._yank_index]
        self._yank_at = self._cursor
        self._splice(self._cursor, self._cursor, text)
        self._last_edit = "yank"
        self._goal_col = None

    def _yank_pop(self) -> None:
        # The undo step is the one the yank already took, so a pop only swaps the chip.
        if self._last_edit != "yank" or len(self._kills) < 2:
            return
        previous = self._kills[self._yank_index]
        start = self._yank_at
        end = start + len(previous)
        if self._text[start:end] != previous:
            return
        self._yank_index = (self._yank_index - 1) % len(self._kills)
        replacement = self._kills[self._yank_index]
        self._text = self._text[:start] + replacement + self._text[end:]
        shift = len(replacement) - len(previous)
        kept: list[tuple[int, int, str]] = []
        for atom_start, atom_end, label in self._atoms:
            if atom_end <= start:
                kept.append((atom_start, atom_end, label))
            elif atom_start >= end:
                kept.append((atom_start + shift, atom_end + shift, label))
        self._atoms = kept
        self._cursor = start + len(replacement)
        self._last_edit = "yank"
        self._save_draft()

    def _toggle_stash(self) -> None:
        current = self._capture()
        if self._text:
            held = self._stash
            if held is not None:
                self._snapshot()
                self._apply(held, record=False)
                self._stash = current
            else:
                self._stash = current
                self._clear_text()
        elif self._stash is not None:
            held = self._stash
            self._stash = None
            self._snapshot()
            self._apply(held, record=False)
        self._persist_stash()
        self._last_edit = "stash"

    def _older(self) -> None:
        rows = self._history.lines()
        if not rows:
            return
        if not self._browsing:
            self._pending = self._capture()
            self._browsing = True
            self._hist_i = len(rows) - 1
        elif self._hist_i <= 0:
            return
        else:
            self._hist_i -= 1
        self._show_history(rows[self._hist_i])

    def _newer(self) -> None:
        if not self._browsing:
            return
        rows = self._history.lines()
        if 0 <= self._hist_i < len(rows) - 1:
            self._hist_i += 1
            self._show_history(rows[self._hist_i])
            return
        self._browsing = False
        pending = self._pending
        self._pending = None
        if pending is not None:
            self._apply(pending, record=False)
        self._goal_col = None

    def _show_history(self, text: str) -> None:
        # Leave the draft file alone: it still holds the unsent line.
        self._text = text
        self._cursor = len(text)
        self._atoms = []
        self._goal_col = None
        self._last_edit = ""

    def _clear_text(self) -> None:
        self._browsing = False
        self._pending = None
        if not self._text and not self._atoms:
            self._cursor = 0
            self._save_draft()
            return
        self._snapshot()
        self._text = ""
        self._cursor = 0
        self._atoms = []
        self._goal_col = None
        self._save_draft()

    def _line_bounds(self) -> tuple[int, int]:
        text = self._text
        start = text.rfind("\n", 0, self._cursor) + 1
        end = text.find("\n", self._cursor)
        if end < 0:
            end = len(text)
        return start, end

    def _splice(self, start: int, end: int, new: str) -> None:
        if self._browsing:
            # The recalled line is now the draft. Keep the unsent one on the stash.
            if self._stash is None and self._pending is not None and self._pending[0]:
                self._stash = self._pending
                self._persist_stash()
            self._browsing = False
            self._pending = None
        self._snapshot()
        self._text = self._text[:start] + new + self._text[end:]
        shift = len(new) - (end - start)
        kept: list[tuple[int, int, str]] = []
        for atom_start, atom_end, label in self._atoms:
            if atom_end <= start:
                kept.append((atom_start, atom_end, label))
            elif atom_start >= end:
                kept.append((atom_start + shift, atom_end + shift, label))
        self._atoms = kept
        self._cursor = start + len(new)
        self._save_draft()

    def _snapshot(self) -> None:
        self._undo.append(self._capture())
        if len(self._undo) > _UNDO_CAP:
            del self._undo[0]
        self._redo.clear()

    def _capture(self) -> _State:
        return self._text, self._cursor, tuple(self._atoms)

    def _apply(self, state: _State, record: bool) -> None:
        if record:
            self._snapshot()
        text, cursor, atoms = state
        self._text = text
        self._cursor = min(max(cursor, 0), len(text))
        self._atoms = list(atoms)
        self._goal_col = None
        self._save_draft()

    def _segments(self) -> list[tuple[int, int, str]]:
        text = self._text
        segments: list[tuple[int, int, str]] = []
        pos = 0
        for start, end, label in sorted(self._atoms):
            if start > pos:
                segments.extend(_plain_segments(text, pos, start))
            if end > start:
                segments.append((start, end, label))
            pos = max(pos, end)
        if pos < len(text):
            segments.extend(_plain_segments(text, pos, len(text)))
        return segments

    def _point_for(self, cursor: int) -> tuple[int, int]:
        chosen = self._points[0]
        for point in self._points:
            if point[2] <= cursor:
                chosen = point
            else:
                break
        return chosen[0], chosen[1]

    def _cursor_on_row(self, row: int, column: int) -> int:
        choices = [point for point in self._points if point[0] == row]
        if not choices:
            return self._cursor
        best = choices[0]
        for point in choices:
            if point[1] <= column:
                best = point
            else:
                break
        return best[2]

    def _clamp(self, value: int) -> int:
        if value < 0:
            value = 0
        if value > len(self._text):
            value = len(self._text)
        for start, end, _label in self._atoms:
            if start < value < end:
                return end if value - start >= end - value else start
        return value

    def _load_draft(self) -> None:
        if self._draft is None or not self._draft.is_file():
            return
        try:
            text = self._draft.read_text(encoding="utf-8")
        except OSError:
            return
        if not text:
            return
        self._text = text
        self._cursor = len(text)
        self.recovered = True
        self.offered = text

    def _load_stash(self) -> None:
        path = self._stash_path()
        if path is None or not path.is_file():
            return
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            return
        if text:
            self._stash = (text, len(text), ())

    def _stash_path(self) -> Path | None:
        if self._draft is None:
            return None
        return self._draft.with_name(self._draft.name + ".stash")

    def _persist_stash(self) -> None:
        path = self._stash_path()
        if path is None:
            return
        if self._stash is None or not self._stash[0]:
            path.unlink(missing_ok=True)
            return
        _write_private(path, self._stash[0].encode("utf-8"))

    def _save_draft(self) -> None:
        if self._draft is None or self._browsing or self._searching:
            return
        if not self._text:
            if self._draft.exists():
                self._draft.unlink()
            return
        _write_private(self._draft, self._text.encode("utf-8"))
