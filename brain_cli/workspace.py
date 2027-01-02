"""The open folder. Nothing outside it is read or written, and a write can be undone.

A write lands by renaming a finished temp file over the old one. Until that
rename, a kill leaves the previous bytes. The path is checked again at the
rename, because a link can be swapped in after the first look.
"""

from __future__ import annotations

import errno
import os
import re
import secrets
import stat
from collections.abc import Callable
from pathlib import Path

from .contracts import BrainError, Change
from .ignore import IgnoreRules, reserved_name
from .journal import Journal

LIST_CAP = 200
SEARCH_CAP = 30
READ_CAP = 200_000
_SEARCH_BYTES = 1_000_000

_BINARY = getattr(os, "O_BINARY", 0)
_OUTSIDE = "That path is outside the folder."
_LINK = "That path is a link, so nothing was written."


def _default_home() -> Path:
    raw = os.environ.get("BRAIN_HOME", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".config" / "brain"


def _case_fold(root: Path) -> bool:
    """True when two names that differ only by case are the same file."""
    probe = root / ".brain-case-MiX"
    other = root / ".brain-case-mix"
    try:
        fd = os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        try:
            return other.exists() and os.path.samefile(probe, other)
        except OSError:
            return False
    except OSError:
        return False
    finally:
        try:
            probe.unlink()
        except OSError:
            pass


def _size(n: int) -> str:
    if n < 1024:
        return f"{n}b"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f}k"
    return f"{n / 1024 / 1024:.1f}m"


class Workspace:
    """One real folder. `resolve` is none when a path is off limits."""

    def __init__(self, root: Path | str, home: Path | str | None = None) -> None:
        self.root = Path(root).expanduser().resolve()
        if not self.root.is_dir():
            raise BrainError("usage", "That folder is not a folder.", "Open a folder.")
        self.home = Path(home).expanduser().resolve() if home is not None else _default_home().resolve()
        self.case_fold = _case_fold(self.root)
        self.ignore = IgnoreRules(self.root)
        self.journal = Journal(self.home, self.root)
        self._whole: set[str] = set()
        self.before_publish: Callable[[], None] | None = None

    def resolve(self, raw: str) -> Path | None:
        try:
            rel = self.place(raw)
        except BrainError:
            return None
        path = self._path(rel)
        return path if path.exists() else None

    def files(self) -> list[str]:
        found: list[str] = []
        self._collect(self.root, "", found)
        return found

    def read(self, raw: str) -> str:
        text, _whole = self.read_span(raw, None, None)
        return text

    def exact(self, raw: str) -> str:
        """Every byte of a file, decoded, with its line endings left as they were."""
        rel = self.place(raw)
        return self._text_at(self._path(rel), rel)

    def read_span(self, raw: str, start: int | None, end: int | None) -> tuple[str, bool]:
        """The text Brain asked for, and whether it was every byte of the file."""
        rel = self.place(raw)
        path = self._path(rel)
        text = self._text_at(path, rel)
        lines = text.splitlines(keepends=True)
        if start is None:
            shown, whole = text, True
        else:
            if start < 1 or (end is not None and end < start):
                raise BrainError("usage", "That line range is not usable.", "Ask for a range like #120-240.")
            if start > len(lines):
                raise BrainError("usage", f"{rel} has {len(lines)} lines.", "Ask for a line that is there.")
            stop = len(lines) if end is None else min(end, len(lines))
            shown = "".join(lines[start - 1 : stop])
            whole = start == 1 and stop == len(lines)
        if len(shown) > READ_CAP:
            shown = shown[:READ_CAP] + "\nThis read was cut. Ask for a shorter range."
            whole = False
        self.note_read(rel, whole)
        return shown, whole

    def place(self, raw: str, *, allow_missing: bool = False) -> str:
        """A forward-slash path inside the folder, or a plain reason why not."""
        try:
            return self._relative(raw, allow_missing=allow_missing)
        except BrainError as error:
            if error.code == "usage":
                raise
            raise BrainError("usage", error.message, error.hint) from None

    def note_read(self, rel: str, whole: bool) -> None:
        if whole and rel:
            self._whole.add(rel)

    def saw_whole(self, rel: str) -> bool:
        return rel in self._whole

    def list_text(self, raw: str) -> str:
        rel = self.place(raw or ".")
        path = self._path(rel)
        if path.is_symlink():
            raise BrainError("usage", _LINK)
        if not path.is_dir():
            raise BrainError("usage", "That path is not a folder.")
        rows, capped = self._rows(path, rel)
        if capped:
            rows.append(f"stopped at {LIST_CAP}")
        return "\n".join(rows) if rows else "Empty."

    def search_text(self, words: str) -> str:
        needle = words.strip()
        if not needle:
            raise BrainError("usage", "Nothing to search for.")
        hits: list[str] = []
        self._search(self.root, "", needle.casefold(), hits)
        return "\n".join(hits) if hits else "No matches."

    def apply(self, change: Change) -> None:
        self.apply_turn([change])

    def apply_turn(self, changes: list[Change]) -> None:
        """One turn. Undo puts every file in it back, or none of them."""
        if not changes:
            raise BrainError("usage", "There is nothing to change.")
        staged: list[tuple[Change, Path, str, int]] = []
        for change in changes:
            staged.append(self._prepare(change))
        done: list[tuple[Path, str | None, int]] = []
        try:
            for change, path, rel, mode in staged:
                self._write_change(path, rel, change, mode)
                done.append((path, change.old, mode))
            self.journal.push([
                {"path": rel, "old": change.old, "new": change.new, "mode": mode}
                for change, _path, rel, mode in staged
            ])
        except Exception:
            for path, old, mode in reversed(done):
                try:
                    self._force(path, old, mode)
                except (OSError, BrainError):
                    pass
            raise

    def undo(self) -> list[Change]:
        turn = self.journal.peek()
        if not turn:
            raise BrainError("usage", "There is nothing to take back.", "It only keeps changes made in this folder.")
        for record in turn:
            self._expect(record)
        restored: list[Change] = []
        for record in turn:
            self._restore(record)
            restored.append(Change(str(record["path"]), record.get("old"), record.get("new")))
        self.journal.pop()
        return restored

    def _prepare(self, change: Change) -> tuple[Change, Path, str, int]:
        rel = self._relative(change.path, allow_missing=True)
        path = self._path(rel)
        if path.is_symlink():
            raise BrainError("refused", _LINK)
        exists = path.exists()
        if exists and path.is_dir():
            raise BrainError("usage", "That path is a folder, so it was left alone.")
        current = self._text_at(path, rel) if exists else None
        if current != change.old:
            raise BrainError("refused", f"{rel} changed since it was read.", "Read it again.")
        if exists:
            mode = stat.S_IMODE(path.stat().st_mode)
            if mode & 0o200 == 0:
                raise BrainError("refused", f"{rel} is read-only, so it was not changed.")
        else:
            if change.new is None:
                raise BrainError("usage", f"No file {rel}.")
            mode = 0o644
        if isinstance(change.new, str):
            try:
                change.new.encode("utf-8")
            except UnicodeError:
                raise BrainError("usage", "That text could not be written.") from None
        return change, path, rel, mode

    def _write_change(self, path: Path, rel: str, change: Change, mode: int) -> None:
        if change.new is None:
            self._unlink(path)
            return
        self._mkdirs(rel)
        parent = path.parent
        if parent.is_symlink():
            raise BrainError("refused", _LINK)
        if not os.access(parent, os.W_OK):
            raise BrainError("refused", f"That folder is read-only, so {rel} was not changed.")
        idents = self._idents(rel)
        data = change.new.encode("utf-8")
        self._atomic(parent, path.name, rel, data, mode, idents)

    def _restore(self, record: dict[str, object]) -> None:
        rel = str(record["path"])
        path = self._path(rel)
        old = record.get("old")
        mode = int(record.get("mode") or 0o644)
        self._force(path, old if isinstance(old, str) or old is None else None, mode)

    def _force(self, path: Path, old: str | None, mode: int) -> None:
        # Rollback and undo must not fire a test hook, and must not follow a link.
        hook, self.before_publish = self.before_publish, None
        try:
            if old is None:
                self._unlink(path)
                return
            rel = path.relative_to(self.root).as_posix()
            self._mkdirs(rel)
            self._atomic(path.parent, path.name, rel, old.encode("utf-8"), mode, self._idents(rel))
        finally:
            self.before_publish = hook

    def _expect(self, record: dict[str, object]) -> None:
        rel = str(record["path"])
        path = self._path(rel)
        new = record.get("new")
        if new is None:
            if path.exists():
                raise BrainError("refused", f"{rel} changed since that turn.", "Leave it, or put it back, then undo again.")
            return
        if not isinstance(new, str) or path.is_symlink() or not path.is_file():
            raise BrainError("refused", f"{rel} changed since that turn.", "Leave it, or put it back, then undo again.")
        if path.read_bytes() != new.encode("utf-8"):
            raise BrainError("refused", f"{rel} changed since that turn.", "Leave it, or put it back, then undo again.")

    def _unlink(self, path: Path) -> None:
        if path.is_symlink():
            raise BrainError("refused", _LINK)
        try:
            path.unlink()
        except FileNotFoundError:
            return
        except OSError as exc:
            raise BrainError("refused", f"{path.name} could not be removed, so it was left as it was.") from exc

    def _atomic(
        self,
        parent: Path,
        name: str,
        rel: str,
        data: bytes,
        mode: int,
        idents: list[tuple[str, int, int]],
    ) -> None:
        tmp = f".{name}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
        dir_fd = _open_dir(parent)
        published = False
        try:
            try:
                _write_tmp(dir_fd, parent, tmp, data, mode)
                if self.before_publish is not None:
                    self.before_publish()
                self._recheck(idents)
                _replace(dir_fd, parent, tmp, name)
                published = True
            except BrainError:
                raise
            except OSError as exc:
                raise _io_error(rel, exc) from None
        finally:
            if not published:
                _unlink_name(dir_fd, parent, tmp)
            if dir_fd is not None:
                os.close(dir_fd)
        _fsync_dir(parent)

    def _mkdirs(self, rel: str) -> None:
        current = self.root
        parts = rel.split("/")[:-1]
        for part in parts:
            nxt = current / part
            if nxt.is_symlink():
                raise BrainError("refused", _LINK)
            if nxt.is_dir():
                current = nxt
                continue
            if nxt.exists():
                raise BrainError("usage", "That path is not a folder.")
            try:
                nxt.mkdir(mode=0o755)
            except OSError as exc:
                raise _io_error(rel, exc) from None
            current = nxt

    def _idents(self, rel: str) -> list[tuple[str, int, int]]:
        found: list[tuple[str, int, int]] = []
        current = self.root
        for part in rel.split("/")[:-1]:
            path = current / part
            try:
                info = path.lstat()
            except OSError as exc:
                raise BrainError("refused", _LINK) from exc
            if stat.S_ISLNK(info.st_mode):
                raise BrainError("refused", _LINK)
            found.append((part, info.st_dev, info.st_ino))
            current = path
        return found

    def _recheck(self, idents: list[tuple[str, int, int]]) -> None:
        current = self.root
        for part, device, inode in idents:
            path = current / part
            try:
                info = path.lstat()
            except OSError as exc:
                raise BrainError("refused", _LINK) from exc
            if stat.S_ISLNK(info.st_mode) or (info.st_dev, info.st_ino) != (device, inode):
                raise BrainError("refused", _LINK)
            current = path

    def _relative(self, raw: str, *, allow_missing: bool) -> str:
        parts = self._syntax(raw)
        if not parts:
            return ""
        current = self.root
        built: list[str] = []
        missing = False
        for index, part in enumerate(parts):
            last = index == len(parts) - 1
            if missing:
                built.append(part)
                continue
            actual, found = self._lookup(current, part)
            if not found:
                if not allow_missing:
                    raise BrainError("usage", f"No file {self._display(raw)}.")
                missing = True
                built.append(part)
                continue
            path = current / actual
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode):
                raise BrainError("refused", _LINK)
            if self._under_home(path):
                raise BrainError("refused", "That path is in the app home.")
            if not last and not stat.S_ISDIR(info.st_mode):
                raise BrainError("usage", "That path is not a folder.")
            if last and not stat.S_ISDIR(info.st_mode) and not stat.S_ISREG(info.st_mode):
                raise BrainError("usage", "That is not a regular file, so it was left alone.")
            built.append(actual)
            current = path
        rel = "/".join(built)
        final = self._path(rel)
        if self._under_home(final):
            raise BrainError("refused", "That path is in the app home.")
        return rel

    def _lookup(self, directory: Path, part: str) -> tuple[str, bool]:
        candidate = directory / part
        try:
            candidate.lstat()
            found = True
        except FileNotFoundError:
            found = False
        except OSError as exc:
            raise BrainError("usage", "That path could not be read.") from exc
        if self.case_fold:
            actual = self._folded(directory, part)
            if actual is not None and actual != part:
                raise BrainError(
                    "refused",
                    f"{part} differs only by case from {actual}, so it was left alone.",
                    "Use the name as it is written.",
                )
            if actual is not None:
                return actual, True
        return (part, True) if found else (part, False)

    def _folded(self, directory: Path, part: str) -> str | None:
        folded = part.casefold()
        try:
            with os.scandir(directory) as scan:
                for entry in scan:
                    if entry.name.casefold() == folded:
                        return entry.name
        except OSError:
            return None
        return None

    def _syntax(self, raw: str) -> list[str]:
        if not isinstance(raw, str) or "\x00" in raw or any(ord(char) < 32 for char in raw):
            raise BrainError("refused", _OUTSIDE)
        if re.match(r"^[A-Za-z]:", raw) or raw.startswith("\\\\") or raw.startswith("//"):
            raise BrainError("refused", _OUTSIDE)
        text = raw.replace("\\", "/")
        if text.startswith("/"):
            raise BrainError("refused", _OUTSIDE)
        parts: list[str] = []
        for part in text.split("/"):
            if part in ("", "."):
                continue
            if part == "..":
                raise BrainError("refused", _OUTSIDE)
            if part.startswith("."):
                raise BrainError("refused", "That path is hidden.")
            if part.endswith(".") or part.endswith(" "):
                raise BrainError("refused", "That name is not safe on every system, so it was left alone.")
            if reserved_name(part):
                raise BrainError("refused", "That name is reserved, so it was left alone.")
            parts.append(part)
        return parts

    def _text_at(self, path: Path, rel: str) -> str:
        if path.is_symlink():
            raise BrainError("usage", _LINK)
        if path.is_dir():
            raise BrainError("usage", "That path is a folder.")
        if not path.is_file():
            raise BrainError("usage", "That is not a regular file, so it was left alone.")
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise BrainError("usage", f"{rel} could not be read.") from exc
        if b"\x00" in data:
            raise BrainError("usage", "That file is not text, so it was left alone.")
        try:
            return data.decode("utf-8")
        except UnicodeError:
            raise BrainError("usage", "That file is not text, so it was left alone.") from None

    def _collect(self, directory: Path, prefix: str, found: list[str]) -> None:
        if len(found) >= LIST_CAP:
            return
        # Stop once the cap is full so a huge tree does not have to be sorted.
        batch: list[os.DirEntry[str]] = []
        try:
            with os.scandir(directory) as scan:
                for entry in scan:
                    batch.append(entry)
                    if len(found) + len(batch) >= LIST_CAP:
                        break
        except OSError:
            return
        batch.sort(key=lambda entry: entry.name)
        for entry in batch:
            if len(found) >= LIST_CAP:
                return
            rel = self._skip_entry(entry, prefix)
            if rel is None:
                continue
            path = directory / entry.name
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
                is_file = entry.is_file(follow_symlinks=False)
            except OSError:
                continue
            if self.ignore.ignored(rel, is_dir):
                continue
            if is_dir:
                self._collect(path, rel, found)
            elif is_file:
                found.append(rel)

    def _rows(self, directory: Path, prefix: str) -> tuple[list[str], bool]:
        try:
            entries = list(os.scandir(directory))
        except OSError as exc:
            raise BrainError("usage", "That folder could not be read.") from exc
        entries.sort(key=lambda entry: entry.name)
        rows: list[str] = []
        capped = False
        for entry in entries:
            rel = self._skip_entry(entry, prefix)
            if rel is None:
                continue
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if self.ignore.ignored(rel, is_dir):
                continue
            if len(rows) >= LIST_CAP:
                capped = True
                break
            if is_dir:
                rows.append(f"{entry.name}/ {self._count(directory / entry.name, rel)}")
                continue
            try:
                size = entry.stat(follow_symlinks=False).st_size
            except OSError:
                continue
            rows.append(f"{entry.name} {_size(size)}")
        return rows, capped

    def _count(self, directory: Path, prefix: str) -> str:
        total = 0
        try:
            with os.scandir(directory) as scan:
                for entry in scan:
                    rel = self._skip_entry(entry, prefix)
                    if rel is None:
                        continue
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                    except OSError:
                        continue
                    if self.ignore.ignored(rel, is_dir):
                        continue
                    total += 1
                    if total >= 1000:
                        return "999+"
        except OSError:
            return "0"
        return str(total)

    def _search(self, directory: Path, prefix: str, needle: str, hits: list[str]) -> None:
        if len(hits) >= SEARCH_CAP:
            return
        try:
            entries = list(os.scandir(directory))
        except OSError:
            return
        entries.sort(key=lambda entry: entry.name)
        for entry in entries:
            if len(hits) >= SEARCH_CAP:
                return
            rel = self._skip_entry(entry, prefix)
            if rel is None:
                continue
            path = directory / entry.name
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
                is_file = entry.is_file(follow_symlinks=False)
            except OSError:
                continue
            if self.ignore.ignored(rel, is_dir):
                continue
            if is_dir:
                self._search(path, rel, needle, hits)
                continue
            if not is_file:
                continue
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if info.st_size > _SEARCH_BYTES or not stat.S_ISREG(info.st_mode):
                continue
            try:
                data = path.read_bytes()
            except OSError:
                continue
            if b"\x00" in data[:8192]:
                continue
            try:
                text = data.decode("utf-8")
            except UnicodeError:
                continue
            for number, line in enumerate(text.splitlines(), start=1):
                if needle in line.casefold():
                    hits.append(f"{rel}:{number}:{line.strip()[:200]}")
                    if len(hits) >= SEARCH_CAP:
                        return

    def _skip_entry(self, entry: os.DirEntry[str], prefix: str) -> str | None:
        name = entry.name
        if name.startswith(".") or name.endswith(".") or name.endswith(" ") or reserved_name(name):
            return None
        try:
            if entry.is_symlink():
                return None
        except OSError:
            return None
        rel = f"{prefix}/{name}" if prefix else name
        if self._under_home(self._path(rel)):
            return None
        return rel

    def _under_home(self, path: Path) -> bool:
        try:
            path.relative_to(self.home)
        except ValueError:
            return False
        return True

    def _path(self, rel: str) -> Path:
        if not rel:
            return self.root
        return self.root.joinpath(*rel.split("/"))

    @staticmethod
    def _display(raw: str) -> str:
        text = raw.strip() or "."
        return text if len(text) <= 120 else text[:120]


def _open_dir(parent: Path) -> int | None:
    flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY"):
        flags |= os.O_DIRECTORY
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    try:
        return os.open(parent, flags | nofollow)
    except OSError:
        return None


def _write_tmp(dir_fd: int | None, parent: Path, tmp: str, data: bytes, mode: int) -> None:
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow | _BINARY
    try:
        fd = os.open(tmp, flags, mode, dir_fd=dir_fd) if dir_fd is not None else os.open(parent / tmp, flags, mode)
    except (NotImplementedError, OSError):
        if dir_fd is None:
            raise
        fd = os.open(parent / tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _BINARY, mode)
    try:
        view = data
        while view:
            wrote = os.write(fd, view)
            if wrote <= 0:
                raise OSError(errno.ENOSPC, "short write")
            view = view[wrote:]
        try:
            os.fchmod(fd, mode)
        except (AttributeError, NotImplementedError, OSError):
            pass
        try:
            os.fsync(fd)
        except OSError:
            pass
    finally:
        os.close(fd)


def _replace(dir_fd: int | None, parent: Path, tmp: str, name: str) -> None:
    if _is_link(dir_fd, parent, name):
        raise BrainError("refused", _LINK)
    try:
        if dir_fd is not None:
            os.replace(tmp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
            return
    except NotImplementedError:
        pass
    os.replace(parent / tmp, parent / name)


def _is_link(dir_fd: int | None, parent: Path, name: str) -> bool:
    try:
        info = os.lstat(name, dir_fd=dir_fd) if dir_fd is not None else (parent / name).lstat()
    except FileNotFoundError:
        return False
    except NotImplementedError:
        try:
            info = (parent / name).lstat()
        except FileNotFoundError:
            return False
    return stat.S_ISLNK(info.st_mode)


def _unlink_name(dir_fd: int | None, parent: Path, name: str) -> None:
    try:
        if dir_fd is not None:
            os.unlink(name, dir_fd=dir_fd)
            return
    except NotImplementedError:
        pass
    except OSError:
        return
    try:
        (parent / name).unlink()
    except OSError:
        pass


def _fsync_dir(parent: Path) -> None:
    try:
        fd = os.open(parent, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _io_error(rel: str, exc: OSError) -> BrainError:
    if exc.errno in (errno.ENOSPC, errno.EDQUOT):
        return BrainError("storage", f"The disk is full. {rel} was not changed.", "Free some space and try again.")
    if exc.errno in (errno.EROFS, errno.EACCES, errno.EPERM):
        return BrainError("refused", f"{rel} could not be written, so it was left as it was.")
    return BrainError("refused", f"{rel} could not be written, so it was left as it was.")
