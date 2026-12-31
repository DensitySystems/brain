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
        if not self.path.exists():
            return None
        raw = self._read_bytes(self.path)
        if raw is None:
            self.why = "bad"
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
        denied = 0
        for _ in range(50):
            try:
                return path.read_bytes()
            except PermissionError:
                denied += 1
                time.sleep(0.02)
            except FileNotFoundError:
                return None
            except OSError:
                return None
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
            fd = os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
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
            os.replace(fresh, self.path)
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
