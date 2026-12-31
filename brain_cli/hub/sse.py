"""Server-sent events, fed in pieces. A split may fall inside a character."""

from __future__ import annotations

import codecs
import json
from typing import Any

from brain_cli.contracts import BrainError


def _bad() -> BrainError:
    return BrainError(
        "protocol",
        "The hub sent an answer this version cannot read.",
        "brain update",
    )


class Parser:
    """Bytes in, one JSON object per complete event."""

    def __init__(self) -> None:
        self._dec = codecs.getincrementaldecoder("utf-8")()
        self._line = ""
        self._data: list[str] = []
        self._hold_cr = False

    def feed(self, data: bytes) -> list[dict[str, Any]]:
        try:
            text = self._dec.decode(data)
        except UnicodeDecodeError:
            raise _bad() from None
        return self._text(text)

    def finish(self) -> list[dict[str, Any]]:
        try:
            text = self._dec.decode(b"", final=True)
        except UnicodeDecodeError:
            raise _bad() from None
        events = self._text(text)
        if self._line or self._data or self._hold_cr:
            raise _bad()
        return events

    def _text(self, text: str) -> list[dict[str, Any]]:
        if self._hold_cr:
            text = "\r" + text
            self._hold_cr = False
        if text.endswith("\r"):
            text = text[:-1]
            self._hold_cr = True
        events: list[dict[str, Any]] = []
        for ch in text:
            if ch == "\n":
                line = self._line[:-1] if self._line.endswith("\r") else self._line
                self._line = ""
                event = self._dispatch(line)
                if event is not None:
                    events.append(event)
            else:
                self._line += ch
        return events

    def _dispatch(self, line: str) -> dict[str, Any] | None:
        if line == "":
            data = "\n".join(self._data)
            self._data = []
            if data == "":
                return None
            try:
                value = json.loads(data)
            except json.JSONDecodeError:
                raise _bad() from None
            if not isinstance(value, dict):
                raise _bad()
            return value
        if line.startswith(":"):
            return None
        if line.startswith("data:"):
            value = line[5:]
            self._data.append(value[1:] if value.startswith(" ") else value)
        return None
