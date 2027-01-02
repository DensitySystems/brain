"""Threads on this computer.

One JSON-lines file per thread, the same lines 0.3.1 writes. New lines add
``at``, and the roles ``note``, ``title`` and ``fork``. The index next to the
files is a cache: throw it away and the threads are still there.

``step`` and ``error`` stay on the thread in memory and are never written.
0.3.1 stored the whole seed in the file; those lines are left in place and are
not messages.
"""

from __future__ import annotations

import contextlib
import datetime
import errno
import json
import os
import stat
import time
from collections.abc import Iterator
from pathlib import Path

from .contracts import BrainError, Message, Setting, Thread, clean

SETTINGS = [
    Setting(
        key="chat.save",
        default=True,
        help="keep threads on this computer",
        kind="bool",
    ),
]

_KEPT = ("you", "brain", "note")
_SAID = ("you", "brain", "grok", "note", "seed", "title")
_SNAPSHOT = ".index"
_JOURNAL = ".index.journal"
_RESERVED = ".reserved"


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _title_from_you(text: str) -> str:
    """The same short title 0.3.1 shows: the first line of the first thing said."""
    body = str(text or "").strip()
    first = body.splitlines()[0].strip() if body else ""
    return clean(first)[:80] or "Thread"


def _plain_title(title: str) -> str:
    body = clean(str(title or "")).strip()
    first = body.splitlines()[0].strip() if body else ""
    return first[:500]


def _as_text(value: object) -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    return str(value)


def _parse(raw: bytes) -> dict | None:
    """One record, or None when the line is cut, empty, or not a record."""
    try:
        text = raw.decode("utf-8", "replace").strip()
    except UnicodeError:
        return None
    if not text:
        return None
    try:
        rec = json.loads(text)
    except json.JSONDecodeError:
        return None
    return rec if isinstance(rec, dict) else None


def _dump(role: str, text: str, at: str = "") -> bytes:
    record = {"role": role, "text": text}
    if at:
        record["at"] = at
    return (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8", "replace")


def _cache_row(value: object) -> tuple[int, int, str, str] | None:
    if not isinstance(value, list) or len(value) != 4:
        return None
    size, mtime_ns, title, folder = value
    if type(size) is not int or type(mtime_ns) is not int:
        return None
    if not isinstance(title, str) or not isinstance(folder, str):
        return None
    return size, mtime_ns, title, folder


class Store:
    """Threads in ``home / "logs"``. Safe for two processes to append at once."""

    def __init__(self, home: Path) -> None:
        self.home = Path(home)
        self.logs = self.home / "logs"
        self._folders: dict[str, str] = {}

    def new(self, folder: str = "") -> Thread:
        with self._lock():
            thread_id = self._alloc_id()
        return Thread(id=thread_id, folder=folder, updated=time.time())

    def list(self, limit: int = 50, query: str = "") -> list[Thread]:
        if limit < 0:
            limit = 0
        with self._lock():
            files = self._scan()
            cache, journal = self._load_cache()
            rows: list[tuple[float, str, str, str]] = []
            dirty: list[str] = []
            for thread_id, (size, mtime_ns, mtime) in files.items():
                rec = cache.get(thread_id)
                if rec is None or rec[0] != size or rec[1] != mtime_ns:
                    dirty.append(thread_id)
                else:
                    rows.append((mtime, thread_id, rec[2], rec[3]))
            if dirty or journal:
                for thread_id in dirty:
                    size, mtime_ns, mtime = files[thread_id]
                    title, folder = self._summarize(thread_id)
                    cache[thread_id] = (size, mtime_ns, title, folder)
                    rows.append((mtime, thread_id, title, folder))
                for thread_id in list(cache):
                    if thread_id not in files:
                        del cache[thread_id]
                self._store_cache(cache)
        rows.sort(reverse=True)
        if query:
            needle = query.casefold()
            found: list[Thread] = []
            for mtime, thread_id, title, folder in rows:
                hit = self._hit(thread_id, needle, title)
                if hit is None:
                    continue
                thread = Thread(id=thread_id, title=title, folder=folder, updated=mtime)
                thread.match = hit  # The line a search found. List still carries no messages.
                found.append(thread)
                if len(found) >= limit:
                    break
            return found
        return [
            Thread(id=thread_id, title=title, folder=folder, updated=mtime)
            for mtime, thread_id, title, folder in rows[:limit]
        ]

    def load(self, thread_id: str) -> Thread:
        path = self._path(thread_id)
        try:
            data = path.read_bytes()
        except OSError as exc:
            if exc.errno == errno.ENOENT:
                raise BrainError("usage", f"No thread {thread_id}.", "brain threads") from exc
            raise BrainError("storage", "This thread could not be read.", "Check the disk and try again.") from exc
        messages: list[Message] = []
        title = "New thread"
        has_title = False
        folder = ""
        saw_you = False
        derived = "New thread"
        for raw in data.splitlines(keepends=True):
            rec = _parse(raw)
            if rec is None:
                continue
            role = rec.get("role")
            text = _as_text(rec.get("text"))
            if role == "title":
                has_title = True
                title = _plain_title(text) or "New thread"
            elif role == "folder":
                folder = text
            elif role == "you" and not saw_you:
                saw_you = True
                derived = _title_from_you(text)
            if role == "grok":
                role = "brain"
            if role in _KEPT:
                at = rec.get("at")
                messages.append(Message(role, text, at if isinstance(at, str) else ""))
        if not has_title:
            title = derived if saw_you else "New thread"
        try:
            updated = path.stat().st_mtime
        except OSError:
            updated = 0.0
        self._folders[thread_id] = folder
        return Thread(id=thread_id, title=title, folder=folder, updated=updated, messages=messages)

    def find(self, name: str) -> Thread:
        rows = self.list(limit=1_000_000)
        if name == "last":
            close = rows[:1]
        else:
            exact = [row for row in rows if row.id == name]
            close = exact or [row for row in rows if row.id.startswith(name)]
        if len(close) != 1:
            raise BrainError("usage", f"No single thread matches {name}.", "brain threads")
        return self.load(close[0].id)

    def append(self, thread: Thread, message: Message) -> None:
        if message.role in ("step", "error"):
            thread.messages.append(message)
            return
        if message.role not in _KEPT:
            raise BrainError("usage", "A thread keeps what was said.", "")
        at = message.at or _now()
        kept = Message(message.role, message.text, at)
        records = self._folder_records(thread)
        records.append(_dump(message.role, message.text, at))
        if message.role == "you" and thread.title == "New thread":
            title = _title_from_you(message.text)
        else:
            title = thread.title
        self._append(thread, records, title, thread.folder)
        thread.title = title
        thread.messages.append(kept)
        thread.updated = time.time()

    def rename(self, thread: Thread, title: str) -> None:
        title = _plain_title(title) or "New thread"
        records = self._folder_records(thread)
        records.append(_dump("title", title, _now()))
        self._append(thread, records, title, thread.folder)
        thread.title = title
        thread.updated = time.time()

    def set_folder(self, thread: Thread, folder: str) -> None:
        if self._folders.get(thread.id) == folder:
            thread.folder = folder
            return
        if thread.id in self._folders:
            self._append(thread, [_dump("folder", folder)], thread.title, folder)
        thread.folder = folder

    def fork(self, thread: Thread, upto: int) -> Thread:
        if upto < 0:
            upto = 0
        kept = list(thread.messages[:upto])
        copy = Thread(id="", title=thread.title, folder=thread.folder, updated=time.time(), messages=kept)
        plain = _plain_title(thread.title) or "New thread"
        copy.title = plain
        records = [_dump("fork", thread.id, _now()), _dump("title", plain, _now())]
        if thread.folder:
            records.append(_dump("folder", thread.folder))
        for message in kept:
            if message.role not in _KEPT:
                continue
            records.append(_dump(message.role, message.text, message.at or _now()))
        with self._lock():
            copy.id = self._alloc_id()
            self._append_locked(copy, records, copy.title, copy.folder)
        copy.updated = time.time()
        return copy

    def delete(self, thread_id: str) -> None:
        path = self._path(thread_id)
        with self._lock():
            if not path.is_file():
                raise BrainError("usage", f"No thread {thread_id}.", "brain threads")
            try:
                path.unlink()
            except OSError as exc:
                raise BrainError(
                    "storage", "This thread could not be deleted.", "Check the disk and try again."
                ) from exc
            self._folders.pop(thread_id, None)
            cache, _journal = self._load_cache()
            cache.pop(thread_id, None)
            self._store_cache(cache)
            self._drop_reserved(thread_id)

    def _folder_records(self, thread: Thread) -> list[bytes]:
        known = self._folders.get(thread.id)
        if known == thread.folder or (known is None and not thread.folder):
            return []
        return [_dump("folder", thread.folder)]

    def _append(self, thread: Thread, records: list[bytes], title: str, folder: str) -> None:
        with self._lock():
            self._append_locked(thread, records, title, folder)

    def _append_locked(self, thread: Thread, records: list[bytes], title: str, folder: str) -> None:
        if not records:
            self._folders[thread.id] = folder
            return
        data = b"".join(records)
        path = self._path(thread.id)
        existed = path.exists()
        try:
            fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
        except OSError as exc:
            raise self._storage(exc) from exc
        try:
            if not existed:
                try:
                    os.chmod(path, 0o600)
                except OSError:
                    pass
            end = os.lseek(fd, 0, os.SEEK_END)
            try:
                wrote = os.write(fd, data)
            except OSError as exc:
                raise self._storage(exc) from exc
            if wrote != len(data):
                try:
                    os.ftruncate(fd, end)
                except OSError:
                    pass
                raise self._storage(OSError(errno.ENOSPC, "No space left on device"))
        finally:
            os.close(fd)
        try:
            st = path.stat()
        except OSError as exc:
            raise self._storage(exc) from exc
        self._folders[thread.id] = folder
        try:
            self._journal(thread.id, (st.st_size, st.st_mtime_ns, title, folder))
        except OSError:
            pass  # The lines are already in the file. The index is only a cache.

    def _hit(self, thread_id: str, needle: str, title: str) -> str | None:
        path = self._path(thread_id)
        try:
            with path.open("rb") as handle:
                for raw in handle:
                    rec = _parse(raw)
                    if rec is None or rec.get("role") not in _SAID:
                        continue
                    text = _as_text(rec.get("text"))
                    lines = text.splitlines() or ([text] if text else [])
                    for line in lines:
                        if needle in line.casefold():
                            return line
        except OSError:
            pass
        if needle in title.casefold():
            return title
        return None

    def _summarize(self, thread_id: str) -> tuple[str, str]:
        title = "New thread"
        has_title = False
        folder = ""
        saw_you = False
        derived = "New thread"
        path = self._path(thread_id)
        try:
            with path.open("rb") as handle:
                for raw in handle:
                    rec = _parse(raw)
                    if rec is None:
                        continue
                    role = rec.get("role")
                    text = _as_text(rec.get("text"))
                    if role == "title":
                        has_title = True
                        title = _plain_title(text) or "New thread"
                    elif role == "folder":
                        folder = text
                    elif role == "you" and not saw_you:
                        saw_you = True
                        derived = _title_from_you(text)
        except OSError:
            return "New thread", ""
        if not has_title:
            title = derived if saw_you else "New thread"
        return title, folder

    def _scan(self) -> dict[str, tuple[int, int, float]]:
        found: dict[str, tuple[int, int, float]] = {}
        try:
            entries = list(os.scandir(self.logs))
        except FileNotFoundError:
            return found
        for entry in entries:
            name = entry.name
            if not name.endswith(".jsonl") or name.startswith("."):
                continue
            try:
                if entry.is_symlink():
                    continue  # A link is not a thread, and must not be followed out of the folder.
                st = entry.stat()
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            if st.st_size <= 0:
                continue
            found[name[:-6]] = (st.st_size, st.st_mtime_ns, st.st_mtime)
        return found

    def _load_cache(self) -> tuple[dict[str, tuple[int, int, str, str]], bool]:
        cache: dict[str, tuple[int, int, str, str]] = {}
        snapshot = self.logs / _SNAPSHOT
        try:
            data = json.loads(snapshot.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            data = None
        if isinstance(data, dict):
            for key, value in data.items():
                if not isinstance(key, str):
                    continue
                row = _cache_row(value)
                if row is not None:
                    cache[key] = row
        journal = self.logs / _JOURNAL
        try:
            raw = journal.read_bytes()
        except OSError:
            raw = b""
        used = bool(raw.strip())
        for line in raw.splitlines():
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict) or not isinstance(rec.get("id"), str):
                continue
            if rec.get("gone"):
                cache.pop(rec["id"], None)
                continue
            row = _cache_row(rec.get("row"))
            if row is not None:
                cache[rec["id"]] = row
        return cache, used

    def _store_cache(self, cache: dict[str, tuple[int, int, str, str]]) -> None:
        payload = {thread_id: [size, mtime_ns, title, folder] for thread_id, (size, mtime_ns, title, folder) in cache.items()}
        tmp = self.logs / ".index.tmp"
        try:
            tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, self.logs / _SNAPSHOT)
            journal = self.logs / _JOURNAL
            if journal.exists():
                journal.unlink()
        except OSError:
            return

    def _journal(self, thread_id: str, row: tuple[int, int, str, str]) -> None:
        line = json.dumps({"id": thread_id, "row": [row[0], row[1], row[2], row[3]]}, ensure_ascii=False, separators=(",", ":"))
        self._append_hidden(_JOURNAL, (line + "\n").encode("utf-8", "replace"))

    def _alloc_id(self) -> str:
        """Caller holds the lock. The id is reserved so a second brain will not take it."""
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        taken = set(self._scan())
        taken.update(self._reserved_ids())
        thread_id = stamp
        extra = 2
        while thread_id in taken:
            thread_id = f"{stamp}-{extra}"
            extra += 1
        self._append_hidden(_RESERVED, (thread_id + "\n").encode("ascii"))
        return thread_id

    def _reserved_ids(self) -> Iterator[str]:
        try:
            raw = (self.logs / _RESERVED).read_text(encoding="utf-8")
        except OSError:
            return
        for line in raw.splitlines():
            line = line.strip()
            if line:
                yield line

    def _drop_reserved(self, thread_id: str) -> None:
        path = self.logs / _RESERVED
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return
        kept = [line for line in lines if line.strip() != thread_id]
        if len(kept) == len(lines):
            return
        try:
            path.write_text("".join(f"{line}\n" for line in kept), encoding="utf-8")
        except OSError:
            pass

    def _append_hidden(self, name: str, data: bytes) -> None:
        path = self.logs / name
        fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
        try:
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            os.write(fd, data)
        finally:
            os.close(fd)

    def _path(self, thread_id: str) -> Path:
        if (
            not thread_id
            or thread_id in (".", "..")
            or thread_id.startswith(".")
            or "/" in thread_id
            or "\\" in thread_id
            or "\x00" in thread_id
        ):
            raise BrainError("usage", f"No thread {thread_id}.", "brain threads")
        return self.logs / f"{thread_id}.jsonl"

    def _ensure(self) -> None:
        try:
            self.logs.mkdir(parents=True, mode=0o700, exist_ok=True)
            if os.name != "nt":
                os.chmod(self.logs, 0o700)
        except OSError as exc:
            raise BrainError(
                "storage", "Threads could not be saved here.", "Free some disk space and try again."
            ) from exc

    @contextlib.contextmanager
    def _lock(self):
        """One lock for every writer. A single O_APPEND write is not atomic on Windows."""
        self._ensure()
        path = self.logs / ".lock"
        fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
        try:
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            if os.name == "nt":
                import msvcrt

                if os.fstat(fd).st_size < 1:
                    os.lseek(fd, 0, os.SEEK_SET)
                    os.write(fd, b"\0")
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                yield
            finally:
                if os.name == "nt":
                    import msvcrt

                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    @staticmethod
    def _storage(exc: OSError) -> BrainError:
        return BrainError("storage", "This thread could not be saved.", "Free some disk space and try again.")
