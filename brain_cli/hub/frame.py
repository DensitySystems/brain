"""Read one HTTP response off a socket, in whatever pieces it arrives.

http.client's reader gives up after a single timeout, so a quiet stream could
not be polled. This keeps the bytes and returns only whole body pieces.
"""

from __future__ import annotations

from brain_cli.contracts import BrainError


def _bad() -> BrainError:
    return BrainError(
        "protocol",
        "The hub sent an answer this version cannot read.",
        "brain update",
    )


class Response:
    """Feed socket bytes. `body` is the new piece of the payload, if any."""

    def __init__(self) -> None:
        self.status = 0
        self.headers: dict[str, str] = {}
        self.done = False
        self.will_close = False
        self._buf = b""
        self._head = False
        self._needed: int | None = None
        self._chunked = False
        self._left: int | None = None
        self._crlf = False
        self._trailers = False

    @property
    def pending(self) -> bytes:
        """Bytes past the end of a finished body. The connection cannot be reused."""
        return self._buf if self.done else b""

    def feed(self, data: bytes) -> list[bytes]:
        if data:
            self._buf += data
        out: list[bytes] = []
        if not self._head:
            if not self._take_head():
                return []
        out.extend(self._take_body())
        return out

    def eof(self) -> list[bytes]:
        """The socket closed. A short body is an error, not a short answer."""
        if not self._head:
            raise _bad()
        if self.done:
            return []
        if self._chunked or self._needed is not None:
            raise _bad()
        self.done = True
        rest = self._buf
        self._buf = b""
        return [rest] if rest else []

    def _take_head(self) -> bool:
        sep = self._buf.find(b"\r\n\r\n")
        mark = 4
        if sep < 0:
            sep = self._buf.find(b"\n\n")
            mark = 2
        if sep < 0:
            if len(self._buf) > 65536:
                raise _bad()
            return False
        raw = self._buf[:sep].decode("iso-8859-1", "replace")
        self._buf = self._buf[sep + mark :]
        lines = raw.splitlines()
        if not lines:
            raise _bad()
        parts = lines[0].split(" ", 2)
        if len(parts) < 2 or not parts[1].isdigit():
            raise _bad()
        self.status = int(parts[1])
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" not in line:
                continue
            name, value = line.split(":", 1)
            headers[name.strip().lower()] = value.strip()
        self.headers = headers
        connection = headers.get("connection", "").lower()
        if "chunked" in headers.get("transfer-encoding", "").lower():
            self._chunked = True
        elif "content-length" in headers:
            try:
                self._needed = int(headers["content-length"])
            except ValueError:
                raise _bad() from None
            if self._needed < 0:
                raise _bad()
            if self._needed == 0:
                self.done = True
        self.will_close = connection == "close" or (not self._chunked and self._needed is None)
        self._head = True
        return True

    def _take_body(self) -> list[bytes]:
        if self._chunked:
            return self._take_chunks()
        if self._needed is None:
            if not self._buf:
                return []
            out = [self._buf]
            self._buf = b""
            return out
        take = self._buf[: self._needed]
        self._buf = self._buf[len(take) :]
        self._needed -= len(take)
        if self._needed == 0:
            self.done = True
        return [take] if take else []

    def _take_chunks(self) -> list[bytes]:
        out: list[bytes] = []
        while True:
            if self._trailers:
                if not self._take_trailers():
                    return out
                return out
            if self._crlf:
                if self._buf.startswith(b"\r\n"):
                    self._buf = self._buf[2:]
                elif self._buf.startswith(b"\n"):
                    self._buf = self._buf[1:]
                elif self._buf[:1] not in (b"", b"\r"):
                    raise _bad()
                else:
                    return out
                self._crlf = False
                self._left = None
            if self._left is None:
                nl = self._buf.find(b"\n")
                if nl < 0:
                    if len(self._buf) > 4096:
                        raise _bad()
                    return out
                line = self._buf[:nl].strip()
                self._buf = self._buf[nl + 1 :]
                size_text = line.split(b";", 1)[0].strip()
                try:
                    size = int(size_text, 16)
                except ValueError:
                    raise _bad() from None
                if size == 0:
                    self._trailers = True
                    continue
                self._left = size
            assert self._left is not None
            have = min(len(self._buf), self._left)
            if have:
                out.append(self._buf[:have])
                self._buf = self._buf[have:]
                self._left -= have
            if self._left > 0:
                return out
            self._crlf = True

    def _take_trailers(self) -> bool:
        while True:
            nl = self._buf.find(b"\n")
            if nl < 0:
                return False
            line = self._buf[:nl]
            self._buf = self._buf[nl + 1 :]
            if line.strip() == b"":
                self.done = True
                self._trailers = False
                return True
