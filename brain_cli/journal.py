"""File changes that can be taken back after the program has quit.

The record is written only after the rename has landed. A kill during the
write then leaves the old file and nothing to undo.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .contracts import BrainError


class Journal:
    """One stack of turns for one folder, kept under the app home."""

    def __init__(self, home: Path, root: Path) -> None:
        digest = hashlib.sha256(str(root).encode("utf-8")).hexdigest()[:20]
        self.directory = Path(home) / "journal"
        self.path = self.directory / f"{digest}.jsonl"

    def push(self, changes: list[dict[str, Any]]) -> None:
        with self._lock():
            turns = self._read()
            turns.append(changes)
            self._write(turns)

    def peek(self) -> list[dict[str, Any]] | None:
        with self._lock():
            turns = self._read()
        return turns[-1] if turns else None

    def pop(self) -> list[dict[str, Any]] | None:
        with self._lock():
            turns = self._read()
            if not turns:
                return None
            last = turns.pop()
            self._write(turns)
            return last

    @contextmanager
    def _lock(self) -> Iterator[None]:
        self.directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        try:
            os.chmod(self.directory, 0o700)
        except OSError:
            pass
        flag = self.path.with_name(self.path.name + ".lock")
        deadline = time.monotonic() + 5
        while True:
            try:
                fd = os.open(flag, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(fd)
                break
            except FileExistsError:
                try:
                    if time.time() - flag.stat().st_mtime > 30:
                        flag.unlink()
                        continue
                except OSError:
                    pass
                if time.monotonic() > deadline:
                    raise BrainError("storage", "The change record is busy.", "Try again in a moment.") from None
                time.sleep(0.01)
        try:
            yield
        finally:
            try:
                flag.unlink()
            except OSError:
                pass

    def _read(self) -> list[list[dict[str, Any]]]:
        if not self.path.exists():
            return []
        turns: list[list[dict[str, Any]]] = []
        try:
            text = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            raise BrainError("storage", "The change record could not be read.", "Try again.") from exc
        for line in text.splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                # A kill can tear the last line. The turns before it still stand.
                continue
            if isinstance(row, list):
                turns.append(row)
        return turns

    def _write(self, turns: list[list[dict[str, Any]]]) -> None:
        data = "".join(json.dumps(turn, ensure_ascii=False) + "\n" for turn in turns).encode("utf-8")
        tmp = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
        try:
            os.write(fd, data)
            os.fsync(fd)
        except OSError as exc:
            os.close(fd)
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise BrainError("storage", "The change record could not be written.", "Free some space and try again.") from exc
        os.close(fd)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
