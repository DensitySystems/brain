"""A stand-in for Account Centre and the hub, on this computer only."""

from __future__ import annotations

import http.server
import json
import socket
import ssl
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

KEY = "dcli_" + "A" * 43

# (path, known, body, headers) -> (status, payload) or (status, payload, headers) or a Stream.
Route = Callable[[str, bool, bytes, Any], Any]


class Stream:
    """A response written in pieces. Records when the client closes.

    length is the Content-Length. None with close ends the body by hanging up,
    which is how a cut stream looks. pace is the most bytes written at once.
    hold waits before the first byte. hold_after waits after the payload, so a
    stream can go quiet without the body being finished.
    """

    def __init__(
        self,
        payload: bytes = b"",
        *,
        status: int = 200,
        headers: dict[str, str] | None = None,
        pace: int = 0,
        hold: float = 0.0,
        hold_after: float = 0.0,
        length: int | None = None,
        close: bool = False,
    ) -> None:
        self.payload = payload
        self.status = status
        self.headers = dict(headers or {})
        self.pace = pace
        self.hold = hold
        self.hold_after = hold_after
        self.close = close
        self.length = len(payload) if length is None and not close else length
        self.closed = threading.Event()
        self.ready = threading.Event()
        self.sent = 0


class _Server(http.server.ThreadingHTTPServer):
    accepts = 0

    def get_request(self):  # type: ignore[no-untyped-def]
        conn, addr = super().get_request()
        self.accepts += 1
        return conn, addr

    def serve_forever(self, poll_interval: float = 0.5) -> None:  # type: ignore[override]
        try:
            super().serve_forever(poll_interval)
        except OSError:
            return

    def handle_error(self, request, client_address) -> None:  # type: ignore[no-untyped-def]
        # The client closes to cancel. That is not a fault in the stand-in.
        exc = sys.exception()
        if isinstance(exc, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError)):
            return
        super().handle_error(request, client_address)


class Hub:
    """Set approve, revoked, delay, status or replies to shape what it does.

    routes maps a path to a function (path, known, body, headers). A route
    replaces the built-in for that path, so another lane can add one in its
    own test without editing this file.
    """

    def __init__(self, tls_cert: str | None = None, tls_key: str | None = None) -> None:
        self.approve = False
        self.revoked = False
        self.delay = 0.0
        self.status = 200
        self.raw = b""
        self.result = None
        self.replies: list[str] = []
        self.prompts: list[str] = []
        self.routes: dict[str, Route] = {}
        hub = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args: object) -> None:
                pass

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                known = self.headers.get("Authorization") == "Bearer " + KEY
                route = hub.routes.get(self.path)
                if route is None and "?" in self.path:
                    route = hub.routes.get(self.path.split("?", 1)[0])
                if route is not None:
                    out = route(self.path, known, body, self.headers)
                else:
                    out = hub.answer(self.path, known, body)
                if isinstance(out, Stream):
                    self._stream(out)
                    return
                self._send(out)

            def _send(self, out: Any) -> None:
                headers = {}
                if len(out) == 3:
                    code, payload, headers = out
                else:
                    code, payload = out
                data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                try:
                    self.send_response(code)
                    for name, value in headers.items():
                        self.send_header(name, value)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    pass

            def _stream(self, stream: Stream) -> None:
                stream.ready.set()
                try:
                    self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                except OSError:
                    pass
                if stream.hold and self._watch(stream, stream.hold):
                    return
                try:
                    self.send_response(stream.status)
                    headers = dict(stream.headers)
                    if not any(name.lower() == "content-type" for name in headers):
                        headers["Content-Type"] = "text/event-stream"
                    if stream.length is not None:
                        headers["Content-Length"] = str(stream.length)
                    if stream.close:
                        self.close_connection = True
                        headers["Connection"] = "close"
                    for name, value in headers.items():
                        self.send_header(name, value)
                    self.end_headers()
                    view = stream.payload
                    pace = stream.pace if stream.pace > 0 else (len(view) or 1)
                    while view:
                        part = view[:pace]
                        view = view[pace:]
                        self.wfile.write(part)
                        self.wfile.flush()
                        stream.sent += len(part)
                    if stream.hold_after:
                        self._watch(stream, stream.hold_after)
                except OSError:
                    stream.closed.set()

            def _watch(self, stream: Stream, seconds: float) -> bool:
                """True when the client has gone. Stops the handler blocking on shutdown."""
                sock = self.connection
                try:
                    sock.settimeout(0.05)
                except OSError:
                    stream.closed.set()
                    return True
                deadline = time.monotonic() + seconds
                try:
                    while time.monotonic() < deadline:
                        try:
                            data = sock.recv(1, socket.MSG_PEEK)
                        except socket.timeout:
                            continue
                        except OSError:
                            stream.closed.set()
                            return True
                        if data == b"":
                            stream.closed.set()
                            return True
                        return False
                finally:
                    try:
                        sock.settimeout(None)
                    except OSError:
                        pass
                return False

        self.server = _Server(("127.0.0.1", 0), Handler)
        if tls_cert:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(tls_cert, tls_key or tls_cert)
            self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        scheme = "https" if tls_cert else "http"
        self.url = f"{scheme}://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def accepts(self) -> int:
        return self.server.accepts

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def answer(self, path: str, known: bool, body: bytes):
        if path == "/api/cli/device":
            return 200, {"userCode": "12345678"}
        if path == "/api/cli/device/poll":
            return 200, {"status": "approved", "key": KEY} if self.approve else {"status": "pending", "interval": 1}
        if path == "/api/cli/device/key":
            return 401, {"error": "That key is not valid."}
        if path == "/api/cli/device/use":
            return (200 if known and not self.revoked else 401), {}
        if path != "/mcp":
            return 404, {}
        time.sleep(self.delay)
        if not known or self.status != 200:
            return (self.status if known else 401), {}
        if self.raw:
            return 200, self.raw
        if self.result is not None:
            return 200, self.result
        prompt = json.loads(body)["params"]["arguments"]["prompt"]
        self.prompts.append(prompt)
        text = self.replies.pop(0) if self.replies else "You said: " + prompt.split("user: ")[-1].split("\n")[0]
        return 200, {"result": {"content": [{"type": "text", "text": json.dumps({"text": text})}]}}
