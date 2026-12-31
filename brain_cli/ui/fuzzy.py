"""Find a row from a few letters.

`rank` keeps every item the query can be typed through, best first, and the
indexes of the letters that matched. An empty query is the list unchanged.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Sequence
from typing import TypeVar

T = TypeVar("T")

# A consecutive run beats the same letters with gaps. A match at the start,
# or just after a separator, beats the same run later in the name.
_BASE, _CONSEC, _GAP = 16, 24, 8
_START, _BOUNDARY, _CAMEL = 16, 12, 8
_SEPARATORS = "/\\._- "
_NEG = -10**9


def rank(query: str, items: Sequence[T], key: Callable[[T], str]) -> list[tuple[T, list[int]]]:
    """Best match first. The ints are indexes into `key(item)`, in order."""
    if not query:
        return [(item, []) for item in items]
    found: list[tuple[int, int, T, list[int]]] = []
    for index, item in enumerate(items):
        scored = _match(query, key(item))
        if scored is None:
            continue
        score, positions = scored
        found.append((score, index, item, positions))
    found.sort(key=lambda row: (-row[0], row[1]))
    return [(item, positions) for _score, _index, item, positions in found]


def _fold(ch: str) -> str:
    """One character, case and accents folded, so Café matches cafe."""
    base = unicodedata.normalize("NFD", ch.casefold())
    base = "".join(part for part in base if unicodedata.category(part) != "Mn")
    if len(base) == 1:
        return base
    folded = ch.casefold()
    return folded if len(folded) == 1 else ch


def _bonus(text: str, index: int) -> int:
    if index <= 0:
        return _START
    prev = text[index - 1]
    if prev in _SEPARATORS:
        return _BOUNDARY
    if text[index].isupper() and prev.islower():
        return _CAMEL
    return 0


def _match(query: str, text: str) -> tuple[int, list[int]] | None:
    query_chars = [_fold(ch) for ch in query]
    text_chars = [_fold(ch) for ch in text]
    n, m = len(query_chars), len(text_chars)
    if n == 0:
        return 0, []
    if n > m or not _could_match(query_chars, text_chars):
        return None
    scores = [[_NEG] * m for _ in range(n)]
    previous = [[-1] * m for _ in range(n)]
    for column in range(m):
        if text_chars[column] == query_chars[0]:
            scores[0][column] = _BASE + _bonus(text, column)
    for row in range(1, n):
        best, best_at = _NEG, -1
        for column in range(m):
            if text_chars[column] == query_chars[row] and column > 0 and best > _NEG // 2:
                chosen, chosen_at = best + _GAP, best_at
                before = scores[row - 1][column - 1]
                if before > _NEG // 2 and before + _CONSEC >= chosen:
                    chosen, chosen_at = before + _CONSEC, column - 1
                scores[row][column] = chosen + _bonus(text, column)
                previous[row][column] = chosen_at
            if scores[row - 1][column] > best:
                best, best_at = scores[row - 1][column], column
    end, best_score = -1, _NEG
    for column, score in enumerate(scores[n - 1]):
        if score > best_score:
            best_score, end = score, column
    if end < 0:
        return None
    positions = [0] * n
    column = end
    for row in range(n - 1, -1, -1):
        positions[row] = column
        column = previous[row][column]
    return best_score, positions


def _could_match(query: list[str], text: list[str]) -> bool:
    """False when the query is not even a subsequence. Avoids the table."""
    start = 0
    limit = len(text)
    for ch in query:
        while start < limit and text[start] != ch:
            start += 1
        if start >= limit:
            return False
        start += 1
    return True
