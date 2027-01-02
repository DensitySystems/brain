"""What was sent, shared by every run, newest last.

The file is appended under a lock so two editors cannot tear a line in half.
A leading space is how someone types a line that should not be kept.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_CAP = 2000
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _path_lock(path: Path) -> threading.Lock:
    key = str(path)
    with _locks_guard:
        lock = _locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _locks[key] = lock
        return lock


def _chmod(path: Path, mode: int) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _lock_handle(handle) -> None:
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        return
    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)


def _unlock_handle(handle) -> None:
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        return
    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextmanager
def _exclusive(path: Path) -> Iterator[None]:
    """Hold the sidecar, not the history file, so a rewrite cannot drop a lock."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    with _path_lock(lock_path.resolve()):
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
        chmod = getattr(os, "fchmod", None)
        if chmod is not None:
            try:
                chmod(fd, 0o600)
            except OSError:
                pass
        with os.fdopen(fd, "rb+") as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\n")
                handle.flush()
            _lock_handle(handle)
            try:
                yield
            finally:
                _unlock_handle(handle)


def _write_private(path: Path, data: bytes) -> None:
    """Atomic replace. A kill mid-write leaves the previous file or the new one."""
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


def _parse(raw: str) -> list[str]:
    found: list[str] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        text = obj.get("text") if isinstance(obj, dict) else None
        if not isinstance(text, str) or not text or text[0] == " ":
            continue
        if found and found[-1] == text:
            continue
        found.append(text)
    if len(found) > _CAP:
        return found[-_CAP:]
    return found


class History:
    """One file of what people sent. In memory when there is no path yet."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self._mem: list[str] = []
        self._mem_lock = threading.Lock()

    def add(self, text: str) -> None:
        """Keep text unless it is empty, starts with a space, or repeats the newest."""
        if not text or text[0] == " ":
            return
        if self.path is None:
            with self._mem_lock:
                if self._mem and self._mem[-1] == text:
                    return
                self._mem.append(text)
                if len(self._mem) > _CAP:
                    del self._mem[:-_CAP]
            return
        with _exclusive(self.path):
            rows = self._read()
            if rows and rows[-1] == text:
                return
            rows.append(text)
            if len(rows) > _CAP:
                rows = rows[-_CAP:]
            self._write(rows)

    def lines(self) -> list[str]:
        """Newest last. At most 2,000. A broken line is skipped."""
        if self.path is None:
            with self._mem_lock:
                return list(self._mem)
        with _exclusive(self.path):
            return self._read()

    def search(self, query: str) -> list[str]:
        """Newest first. An empty query is every line."""
        rows = self.lines()
        rows.reverse()
        if not query:
            return rows
        return [row for row in rows if query in row]

    def _read(self) -> list[str]:
        if self.path is None or not self.path.is_file():
            return []
        return _parse(self.path.read_text(encoding="utf-8"))

    def _write(self, rows: list[str]) -> None:
        if self.path is None:
            return
        payload = "".join(
            json.dumps({"text": row}, ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows
        )
        _write_private(self.path, payload.encode("utf-8"))
