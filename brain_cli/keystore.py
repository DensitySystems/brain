"""The sign-in file. One key, swapped in whole, so a reader is never signed out by a half write."""

from __future__ import annotations

import base64
import json
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .contracts import BrainError

_PATH_READ_BYTES = Path.read_bytes
KEY_RE = re.compile(r"^dcli_[A-Za-z0-9_-]{43}$")
IDLE = timedelta(days=7)
NAME = "cli-device.json"


@dataclass(frozen=True)
class Record:
    key: str
    last_used: datetime
    sealed: bool = False


def _dpapi(encrypt: bool, data: bytes) -> bytes:
    """Tie the bytes to this Windows account. No prompt, so a script can still sign out."""
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def blob_of(raw: bytes) -> tuple[Blob, ctypes.Array[ctypes.c_char]]:
        holder = ctypes.create_string_buffer(raw, len(raw))
        blob = Blob(len(raw), ctypes.cast(holder, ctypes.POINTER(ctypes.c_char)))
        return blob, holder

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    incoming, holder = blob_of(data)
    outgoing = Blob()
    flag = 0x01  # CRYPTPROTECT_UI_FORBIDDEN
    if encrypt:
        call = crypt32.CryptProtectData
        call.argtypes = [
            ctypes.POINTER(Blob), wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob),
        ]
        call.restype = wintypes.BOOL
        ok = call(ctypes.byref(incoming), "brain", None, None, None, flag, ctypes.byref(outgoing))
        descr = None
    else:
        call = crypt32.CryptUnprotectData
        call.argtypes = [
            ctypes.POINTER(Blob), ctypes.POINTER(wintypes.LPWSTR), ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob),
        ]
        call.restype = wintypes.BOOL
        descr = wintypes.LPWSTR()
        ok = call(ctypes.byref(incoming), ctypes.byref(descr), None, None, None, flag, ctypes.byref(outgoing))
    del holder  # The buffer has to live until the call returns.
    if not ok:
        raise OSError(ctypes.get_last_error(), "could not protect the sign-in")
    try:
        return ctypes.string_at(outgoing.pbData, outgoing.cbData)
    finally:
        kernel32.LocalFree(outgoing.pbData)
        if descr:
            kernel32.LocalFree(descr)


def _replace_shared(src: Path, dst: Path) -> None:
    """Rename over a file another reader may still have open on Windows."""
    for attempt in range(40):
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            sharing = isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (5, 32)
            if not sharing or attempt == 39:
                raise
            time.sleep(0.02)


def _read_share_delete(path: Path) -> bytes:
    """Read while allowing another process to replace the file (Windows 3.11)."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = ctypes.c_void_p
    kernel.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
    ]
    kernel.ReadFile.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
    ]
    kernel.ReadFile.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel.CloseHandle.restype = wintypes.BOOL
    invalid = ctypes.c_void_p(-1).value
    handle = kernel.CreateFileW(
        str(path), 0x80000000, 0x1 | 0x2 | 0x4, None, 3, 0x80, None,
    )
    if handle is None or handle == invalid:
        err = ctypes.get_last_error()
        if err == 2:
            raise FileNotFoundError(err, "The system cannot find the file specified", str(path))
        if err in (5, 32):
            raise PermissionError(err, "Access is denied", str(path))
        raise OSError(err, "Could not read the sign-in file", str(path))
    try:
        chunks: list[bytes] = []
        size = 65536
        buf = ctypes.create_string_buffer(size)
        got = wintypes.DWORD()
        while True:
            ok = kernel.ReadFile(handle, buf, size, ctypes.byref(got), None)
            if not ok:
                raise OSError(ctypes.get_last_error(), "Could not read the sign-in file", str(path))
            if got.value == 0:
                break
            chunks.append(buf.raw[: got.value])
        return b"".join(chunks)
    finally:
        kernel.CloseHandle(handle)


class Keystore:
    """`cli-device.json` in the app home. A 0.3.1 file is the plain object with `key` and `lastUsedAt`."""

    def __init__(self, home: Path, now: object | None = None) -> None:
        self.home = home
        self.now = now if callable(now) else (lambda: datetime.now(timezone.utc))
        self.seal = os.name == "nt"
        self.why = ""  # "ok", "missing", "idle", or "bad" after the last read.

    @property
    def path(self) -> Path:
        return self.home / NAME

    def read(self) -> Record | None:
        """The stored key, even past the idle window. Nothing is deleted."""
        self.why = "missing"
        raw = self._read_bytes(self.path)
        if not raw:
            # A replace can hide the file for a moment. That is not a bad file.
            self.why = "bad" if self.path.exists() else "missing"
            return None
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            self.why = "bad"
            return None
        if not isinstance(data, dict):
            self.why = "bad"
            return None
        sealed = False
        if "protected" in data:
            sealed = True
            blob = data.get("protected")
            if not isinstance(blob, str):
                self.why = "bad"
                return None
            try:
                data = json.loads(self._unprotect(base64.b64decode(blob)))
            except (OSError, ValueError, json.JSONDecodeError, UnicodeError):
                raise BrainError("storage", "The sign-in file could not be read.", "brain login") from None
        record = self._record(data, sealed)
        self.why = "ok" if record else "bad"
        return record

    def load(self) -> Record | None:
        """A key this device may still use. An idle one is removed. A loose file is tightened."""
        record = self.read()
        if record is None:
            return None
        if self.idle(record.last_used):
            self.clear()
            self.why = "idle"
            return None
        if self.seal and not record.sealed:
            try:
                self.save(record.key, record.last_used)
            except BrainError:
                pass
        else:
            self._tighten()
        self.why = "ok"
        return record

    def save(self, key: str, when: datetime | None = None) -> None:
        if KEY_RE.fullmatch(key) is None:
            raise BrainError("usage", "That key is not a device key.", "brain login")
        moment = when or self._clock()
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        inner = json.dumps({"key": key, "lastUsedAt": moment.isoformat()}).encode()
        if self.seal:
            payload = json.dumps({"protected": base64.b64encode(self._protect(inner)).decode("ascii")}).encode()
        else:
            payload = inner
        self._replace(payload)

    def clear(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            return
        except OSError:
            raise BrainError("storage", "The sign-in could not be removed from this device.", "Try again.") from None

    def idle(self, when: datetime, *, at: datetime | None = None) -> bool:
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        clock = at or self._clock()
        if clock.tzinfo is None:
            clock = clock.replace(tzinfo=timezone.utc)
        return clock - when >= IDLE

    def _clock(self) -> datetime:
        moment = self.now()
        if not isinstance(moment, datetime):
            raise BrainError("internal", "The clock did not answer.", "")
        return moment

    def _record(self, data: object, sealed: bool) -> Record | None:
        if not isinstance(data, dict):
            return None
        key = data.get("key")
        last = data.get("lastUsedAt")
        if not isinstance(key, str) or KEY_RE.fullmatch(key) is None:
            return None
        if not isinstance(last, str):
            return None
        try:
            when = datetime.fromisoformat(last)
        except ValueError:
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return Record(key, when, sealed)

    def _read_bytes(self, path: Path) -> bytes | None:
        # Windows can refuse the read for a moment while another process swaps the file in.
        # A patched Path.read_bytes (the refused-read proof) stays the reader.
        opener = (lambda: _read_share_delete(path)) if os.name == "nt" and Path.read_bytes is _PATH_READ_BYTES else path.read_bytes
        denied = 0
        missing = 0
        empty = 0
        for _ in range(50):
            try:
                raw = opener()
            except PermissionError:
                denied += 1
                time.sleep(0.02)
                continue
            except FileNotFoundError:
                # os.replace on Windows can leave a gap. A file that stays gone is signed out.
                missing += 1
                if missing >= 5:
                    return None
                time.sleep(0.01)
                continue
            except OSError:
                denied += 1
                if denied >= 8:
                    return None
                time.sleep(0.02)
                continue
            if raw:
                return raw
            empty += 1
            if empty >= 5:
                return raw
            time.sleep(0.01)
        if denied:
            raise BrainError("storage", "The sign-in file could not be read.", "Try again in a moment.")
        return None

    def _replace(self, payload: bytes) -> None:
        try:
            self.home.mkdir(parents=True, mode=0o700, exist_ok=True)
            os.chmod(self.home, 0o700)
        except OSError:
            raise BrainError("storage", "The sign-in could not be saved on this device.", "Check the folder.") from None
        fresh = self.home / f".{NAME}.{os.getpid()}.{time.time_ns()}.tmp"
        try:
            fd = os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        except OSError:
            raise BrainError("storage", "The sign-in could not be saved on this device.", "Check the folder.") from None
        try:
            os.write(fd, payload)
            os.fsync(fd)
        except OSError:
            os.close(fd)
            fresh.unlink(missing_ok=True)
            raise BrainError("storage", "The sign-in could not be saved on this device.", "Check the folder.") from None
        os.close(fd)
        try:
            _replace_shared(fresh, self.path)
        except OSError:
            fresh.unlink(missing_ok=True)
            raise BrainError("storage", "The sign-in could not be saved on this device.", "Check the folder.") from None
        self._tighten()

    def _tighten(self) -> None:
        if os.name == "nt":
            return
        try:
            if self.path.stat().st_mode & 0o077:
                os.chmod(self.path, 0o600)
        except OSError:
            pass

    def _protect(self, data: bytes) -> bytes:
        return _dpapi(True, data)

    def _unprotect(self, data: bytes) -> bytes:
        return _dpapi(False, data)
