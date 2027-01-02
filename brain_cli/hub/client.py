"""Talk to the hub. One connection can serve a whole turn.

Today's hub sends one JSON body. That keeps working. A hub that streams sends
the same body at the end, after progress events. The key is never put in an
error.
"""

from __future__ import annotations

import http.client
import json
import select
import socket
import ssl
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any, NoReturn

from brain_cli.contracts import BrainError, Cancel, Reply, Setting, clean
from brain_cli.images import ImageView, image_from_payload
from brain_cli.trust import (
    CheckingHTTPSConnection,
    client_context,
    connection_refused,
    create_connection,
    peer_issuer,
    reach_reason,
    reach_sentence,
)

from .frame import Response
from .sse import Parser

PUBLIC_HUB = "https://mcp.densitylabs.tech/mcp"
USER_AGENT = "Density-Brain-CLI/0.3.7"
STREAM_IDLE = 30.0
POLL = 0.05
IMAGE_CALL_S = 20.0  # Under the public door. The picture itself is a later poll.
_LOCAL = {"localhost", "127.0.0.1", "::1"}

SETTINGS = [
    Setting("hub.url", PUBLIC_HUB, "where chats are sent", env="BRAIN_HUB"),
    Setting("hub.stream", True, "show an answer as it arrives", kind="bool"),
    Setting("hub.timeout", 150, "seconds to wait for an answer", kind="int"),
]


def _endpoint(url: str) -> urllib.parse.SplitResult:
    parsed = urllib.parse.urlsplit(url.strip())
    host = (parsed.hostname or "").lower()
    local = host in _LOCAL
    if parsed.scheme != "https" and not (parsed.scheme == "http" and local and host):
        raise BrainError("config", "The hub address must be https.", "Use an https address.")
    path = parsed.path or ""
    if not path.rstrip("/").endswith("/mcp"):
        path = path.rstrip("/") + "/mcp"
    else:
        path = path.rstrip("/")
    return parsed._replace(path=path, fragment="")


def _proxy(parsed: urllib.parse.SplitResult) -> tuple[str, int] | None:
    host = parsed.hostname or ""
    if urllib.request.proxy_bypass(host):
        return None
    proxies = urllib.request.getproxies()
    raw = proxies.get(parsed.scheme) or proxies.get("all")
    if not raw:
        return None
    proxy = urllib.parse.urlsplit(raw if "://" in raw else "http://" + raw)
    if not proxy.hostname:
        return None
    port = proxy.port or (443 if proxy.scheme == "https" else 80)
    return proxy.hostname, port


def _host_header(parsed: urllib.parse.SplitResult) -> str:
    host = parsed.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    default = 443 if parsed.scheme == "https" else 80
    if parsed.port and parsed.port != default:
        return f"{host}:{parsed.port}"
    return host


def _timeout_error(seconds: float) -> BrainError:
    shown = int(seconds) if seconds == int(seconds) else seconds
    return BrainError(
        "timeout",
        f"Brain took longer than {shown} seconds.",
        "Try again, or ask for less at once.",
        retry=True,
    )


def _protocol(message: str | None = None) -> BrainError:
    return BrainError(
        "protocol",
        message or "The hub sent an answer this version cannot read.",
        "brain update",
    )


def _offline(exc: BaseException | None = None) -> BrainError:
    reason = reach_reason(exc) if exc is not None else "Connection refused or blocked."
    body: dict[str, str] = {"error": reason}
    if exc is not None:
        issuer = peer_issuer(exc)
        if issuer:
            body["issuer"] = issuer
    return BrainError("offline", reach_sentence("the hub", body), "Check your connection.", retry=True)


def _from_status(code: int) -> BrainError:
    if code in (401, 403):
        return BrainError("signed_out", "Not signed in.", "brain login")
    if code == 429:
        return BrainError("busy", "Brain is busy.", "Try again in a moment.", retry=True)
    if code in (500, 502, 503, 504):
        return BrainError("down", "Brain is down right now.", "brain status", retry=True)
    return _protocol()


def _image_messages(messages: list[dict[str, str]]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        content = message.get("content")
        if role in ("user", "assistant") and isinstance(content, str):
            rows.append({"role": role, "content": content})
    return rows


def _image_view(message: Any) -> tuple[str, ImageView]:
    fault = message.get("error") if isinstance(message, dict) else None
    if isinstance(fault, dict):
        raise BrainError("protocol", "The image failed.", "Try again.")
    result = message.get("result") if isinstance(message, dict) else None
    if not isinstance(result, dict):
        raise BrainError("protocol", "The image failed.", "Try again.")
    if result.get("isError"):
        raise BrainError("protocol", "The image failed.", "Try again.")
    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        return image_from_payload(structured)
    content = result.get("content") or []
    raw = ""
    if content and isinstance(content[0], dict):
        raw = str(content[0].get("text") or "")
    try:
        payload = json.loads(raw) if raw else None
    except json.JSONDecodeError:
        payload = None
    return image_from_payload(payload)


def parse_result(message: Any) -> tuple[str, str]:
    """The answer text and output id from one JSON-RPC chat result.

    The same shapes 0.3.1 accepted: a text item that is JSON, a raw string,
    or structuredContent. Raises BrainError. Does not know the key.
    """
    fault = message.get("error") if isinstance(message, dict) else None
    if isinstance(fault, dict):
        reason = str(fault.get("message") or "no reason given")[:200]
        return _refuse_parse(reason)
    result = message.get("result") if isinstance(message, dict) else None
    if not isinstance(result, dict):
        raise _protocol()
    content = result.get("content") or []
    raw = ""
    if content and isinstance(content[0], dict):
        raw = str(content[0].get("text") or "")
    if result.get("isError"):
        said = clean(raw)[:200] or "it could not answer."
        raise _protocol("Brain said: " + said)
    structured = result.get("structuredContent")
    if isinstance(structured, dict) and isinstance(structured.get("text"), str):
        output = structured.get("output_id")
        return structured["text"], output if isinstance(output, str) else ""
    try:
        payload = json.loads(raw) if raw else None
    except json.JSONDecodeError:
        return raw, ""
    if isinstance(payload, dict) and isinstance(payload.get("text"), str):
        output = payload.get("output_id")
        return payload["text"], output if isinstance(output, str) else ""
    return raw, ""


def _refuse_parse(reason: str) -> NoReturn:
    raise _protocol("The hub refused that: " + clean(reason)[:200])


class Client:
    """One signed-in hub. Safe for one turn at a time; cancel from any thread."""

    def __init__(
        self,
        url: str,
        key: str,
        *,
        stream: bool = True,
        timeout: float = 150,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._parsed = _endpoint(url)
        self.url = urllib.parse.urlunsplit(self._parsed)
        self._key = key
        self.stream = stream
        self.timeout = float(timeout)
        self._clock = clock or time.monotonic
        self._conn: http.client.HTTPConnection | None = None
        self._lock = threading.Lock()
        self._id = 0
        self._limit: tuple[float, int] | None = None
        self._cancel: Cancel | None = None
        self._via_proxy = False
        self._saw = False

    def __repr__(self) -> str:
        return f"Client({self.url!r})"

    def __enter__(self) -> Client:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            self._drop()

    def prompt_limit(self) -> int:
        """Characters one prompt may hold. Asked once and kept for a day.

        8000 when the hub says nothing useful. That answer is kept for a day
        too, so a quiet hub is not asked again on every message.
        """
        with self._lock:
            now = self._clock()
            if self._limit is not None and now - self._limit[0] < 86400:
                return self._limit[1]
            limit = self._fetch_limit()
            self._limit = (self._clock(), limit)
            return limit

    def chat(
        self,
        prompt: str,
        cancel: Cancel,
        on_text: Callable[[str], None],
        on_status: Callable[[str], None] | None = None,
    ) -> Reply:
        """One answer. on_text gets each new piece when the hub streams.

        Joined pieces equal Reply.text when streamed is true. A plain JSON
        body calls on_text not at all. On cancel the socket is closed and
        BrainError("refused", "Stopped.") is raised. A stream that dies after
        some text raises, and that text is not returned as the answer.
        """
        with self._lock:
            self._id += 1
            token = str(self._id)
            params: dict[str, Any] = {"name": "chat", "arguments": {"prompt": prompt}}
            if self.stream:
                params["_meta"] = {"progressToken": token}
            payload = {"jsonrpc": "2.0", "id": self._id, "method": "tools/call", "params": params}
            start = self._clock()
            pieces: list[str] = []
            final: dict[str, Any] | None = None
            parser: Parser | None = None
            saw_stream = False
            grown = [-1.0]

            def take(event: dict[str, Any]) -> None:
                nonlocal final
                got = _apply(event, token, pieces, on_text, on_status, grown)
                if got is not None:
                    final = got

            def on_body(chunk: bytes, headers: dict[str, str]) -> None:
                nonlocal parser, saw_stream
                if "text/event-stream" not in headers.get("content-type", ""):
                    return
                saw_stream = True
                if parser is None:
                    parser = Parser()
                # The arrival time was noted before this runs, so a clock that
                # jumps inside on_text still counts as silence afterwards.
                for event in parser.feed(chunk):
                    take(event)

            raw, headers = self._exchange(payload, cancel, on_body, start)
            if saw_stream:
                if parser is None:
                    parser = Parser()
                try:
                    for event in parser.finish():
                        take(event)
                except BrainError as error:
                    self._fail(error)
                if final is None:
                    self._fail(_protocol())
                message: Any = final
            else:
                message = _json_body(raw, headers)
            try:
                text, output_id = parse_result(message)
            except BrainError as error:
                self._fail(error)
            joined = "".join(pieces)
            if pieces and text.startswith(joined) and len(text) > len(joined):
                rest = text[len(joined) :]
                pieces.append(rest)
                on_text(rest)
                joined = text
            streamed = bool(pieces) and joined == text
            seconds = max(0.0, self._clock() - start)
            return Reply(text, output_id, seconds, streamed)

    def start_image(self, prompt: str, messages: list[dict[str, str]], cancel: Cancel) -> str:
        """Ask for a picture. The job id comes back at once. The file does not."""
        message = self._tool(
            "image.start",
            {"prompt": prompt, "messages": _image_messages(messages)},
            cancel,
            IMAGE_CALL_S,
        )
        job_id, view = _image_view(message)
        if view.state == "failed":
            raise BrainError("protocol", "The image failed.", "Try again.")
        if view.state == "slow":
            raise BrainError("timeout", "The image is taking too long.", "The chat can go on.", retry=True)
        if not job_id:
            raise BrainError("protocol", "The image failed.", "Try again.")
        return job_id

    def poll_image(self, job_id: str, cancel: Cancel) -> ImageView:
        """One short look. generating means the chat should keep waiting."""
        message = self._tool("image.poll", {"job_id": job_id}, cancel, IMAGE_CALL_S)
        _job, view = _image_view(message)
        return view

    def _tool(self, name: str, arguments: dict[str, Any], cancel: Cancel, timeout: float) -> Any:
        with self._lock:
            saved_timeout, saved_stream = self.timeout, self.stream
            self.timeout = timeout
            self.stream = False
            try:
                self._id += 1
                payload = {
                    "jsonrpc": "2.0",
                    "id": self._id,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": arguments},
                }
                raw, headers = self._exchange(
                    payload, cancel, lambda _chunk, _headers: None, self._clock(),
                )
                return _json_body(raw, headers)
            finally:
                self.timeout = saved_timeout
                self.stream = saved_stream

    def _fetch_limit(self) -> int:
        self._id += 1
        payload = {"jsonrpc": "2.0", "id": self._id, "method": "tools/list", "params": {}}
        try:
            raw, headers = self._exchange(payload, Cancel(), lambda _chunk, _headers: None, self._clock())
            message = _json_body(raw, headers)
        except BrainError:
            return 8000
        return _limit_of(message)

    def _exchange(
        self,
        payload: dict[str, Any],
        cancel: Cancel,
        on_body: Callable[[bytes, dict[str, str]], None],
        start: float,
    ) -> tuple[bytes, dict[str, str]]:
        reused = self._conn is not None
        self._saw = False
        try:
            return self._once(payload, cancel, on_body, start)
        except BrainError as error:
            # An idle connection the hub already closed is worth one more try.
            # Anything we already started to read is not: that would send the
            # prompt twice, or pass a cut answer off as the whole one.
            if reused and not self._saw and error.code in ("offline", "protocol"):
                self._drop()
                try:
                    return self._once(payload, cancel, on_body, start)
                except BrainError as again:
                    self._fail(again)
            self._fail(error)

    def _once(
        self,
        payload: dict[str, Any],
        cancel: Cancel,
        on_body: Callable[[bytes, dict[str, str]], None],
        start: float,
    ) -> tuple[bytes, dict[str, str]]:
        conn = self._connection()
        sock = conn.sock
        if sock is None:
            self._drop()
            raise _offline()
        self._arm(cancel, sock)
        if cancel.cancelled:
            raise BrainError("refused", "Stopped.")
        if "\n" in self._key or "\r" in self._key:
            raise BrainError("signed_out", "Not signed in.", "brain login")
        body = json.dumps(payload).encode()
        header = _host_header(self._parsed)
        path = self._parsed.path or "/mcp"
        if self._parsed.query:
            path += "?" + self._parsed.query
        if self._via_proxy and self._parsed.scheme == "http":
            path = f"http://{header}{path}"
        accept = "application/json, text/event-stream" if self.stream else "application/json"
        request = (
            f"POST {path} HTTP/1.1\r\n"
            f"Host: {header}\r\n"
            f"Authorization: Bearer {self._key}\r\n"
            "Content-Type: application/json\r\n"
            f"Accept: {accept}\r\n"
            f"User-Agent: {USER_AGENT}\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Connection: keep-alive\r\n"
            "\r\n"
        ).encode("ascii", "strict") + body
        try:
            sock.settimeout(None)
            sock.sendall(request)
        except OSError as exc:
            raise self._io(exc) from None
        reader = Response()
        raw = bytearray()
        streaming = False
        last: float | None = None
        headers: dict[str, str] = {}
        while not reader.done:
            self._check(cancel, start, last if streaming else None, streaming)
            try:
                data = self._recv(sock)
            except OSError as exc:
                raise self._io(exc) from None
            if cancel.cancelled:
                raise BrainError("refused", "Stopped.")
            if data is None:
                continue
            if data == b"":
                try:
                    chunks = reader.eof()
                except BrainError as error:
                    raise error
                self._emit(chunks, headers, streaming, on_body, raw)
                break
            self._saw = True
            arrived = self._clock()
            try:
                chunks = reader.feed(data)
            except BrainError as error:
                raise error
            if reader.status:
                self._saw = True
            if reader.status and reader.status != 200:
                self._drop()
                raise _from_status(reader.status)
            if reader.headers:
                headers = reader.headers
                streaming = "text/event-stream" in headers.get("content-type", "")
                if streaming:
                    last = arrived
            self._emit(chunks, headers, streaming, on_body, raw)
        if reader.will_close or reader.pending:
            self._drop()
        if not reader.done or (not streaming and not raw and reader.status == 0):
            raise _protocol()
        return bytes(raw), headers

    def _emit(
        self,
        chunks: list[bytes],
        headers: dict[str, str],
        streaming: bool,
        on_body: Callable[[bytes, dict[str, str]], None],
        raw: bytearray,
    ) -> None:
        for chunk in chunks:
            if not chunk:
                continue
            if streaming:
                on_body(chunk, headers)
            else:
                raw.extend(chunk)

    def _connection(self) -> http.client.HTTPConnection:
        if self._conn is not None and self._conn.sock is not None:
            return self._conn
        self._drop()
        parsed = self._parsed
        proxy = _proxy(parsed)
        self._via_proxy = proxy is not None and parsed.scheme == "http"
        timeout = self.timeout
        try:
            if parsed.scheme == "https":
                context = client_context()
                if proxy:
                    conn: http.client.HTTPConnection = CheckingHTTPSConnection(
                        proxy[0], proxy[1], timeout=timeout, context=context,
                    )
                    conn.set_tunnel(parsed.hostname, parsed.port or 443)
                else:
                    conn = CheckingHTTPSConnection(
                        parsed.hostname, parsed.port or 443, timeout=timeout, context=context,
                    )
            elif proxy:
                conn = http.client.HTTPConnection(proxy[0], proxy[1], timeout=timeout)
            else:
                conn = http.client.HTTPConnection(parsed.hostname, parsed.port or 80, timeout=timeout)
            conn._create_connection = create_connection
            conn.connect()
        except ssl.SSLError as exc:
            raise _offline(exc) from None
        except OSError as exc:
            raise self._io(exc) from None
        sock = conn.sock
        if sock is not None:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
        self._conn = conn
        return conn

    def _arm(self, cancel: Cancel, sock: socket.socket) -> None:
        self._cancel = cancel

        def close() -> None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

        cancel.on_cancel(close)

    def _check(self, cancel: Cancel, start: float, last: float | None, streaming: bool) -> None:
        if cancel.cancelled:
            raise BrainError("refused", "Stopped.")
        now = self._clock()
        if now - start >= self.timeout:
            raise _timeout_error(self.timeout)
        if streaming and last is not None and now - last >= STREAM_IDLE:
            raise _timeout_error(STREAM_IDLE)

    def _recv(self, sock: socket.socket) -> bytes | None:
        """The next bytes, None while the hub is quiet, b'' when it hangs up."""
        try:
            if isinstance(sock, ssl.SSLSocket) and sock.pending():
                return sock.recv(65536)
            ready, _, _ = select.select([sock], [], [], POLL)
            if not ready:
                return None
            return sock.recv(65536)
        except ssl.SSLWantReadError:
            return None

    def _io(self, exc: OSError) -> BrainError:
        if self._cancel is not None and self._cancel.cancelled:
            return BrainError("refused", "Stopped.")
        # A refusal wins over a timeout wrapper. A blackhole has no refusal errno.
        if connection_refused(exc):
            return _offline(exc)
        if isinstance(exc, (TimeoutError, socket.timeout)):
            return BrainError("timeout", "Timed out. Could not reach the hub.", "Try again.", retry=True)
        return _offline(exc)

    def _drop(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass

    def _fail(self, error: BrainError) -> NoReturn:
        message, hint = error.message, error.hint
        if self._key:
            message = message.replace(self._key, "…")
            hint = hint.replace(self._key, "…")
        self._drop()
        raise BrainError(error.code, message, hint, retry=error.retry) from None


def _apply(
    event: dict[str, Any],
    token: str,
    pieces: list[str],
    on_text: Callable[[str], None],
    on_status: Callable[[str], None] | None,
    grown: list[float],
) -> dict[str, Any] | None:
    if event.get("method") == "notifications/progress":
        params = event.get("params")
        if not isinstance(params, dict):
            return None
        sent = params.get("progressToken")
        if sent is not None and str(sent) != token:
            return None
        progress = params.get("progress")
        message = params.get("message") if isinstance(params.get("message"), str) else ""
        if progress == 0:
            if message and on_status is not None:
                on_status(clean(message))
            return None
        if not message:
            return None
        number = progress if isinstance(progress, (int, float)) and not isinstance(progress, bool) else None
        # progress is how many characters have been sent, and it only grows.
        if number is not None and number <= grown[0]:
            return None
        if number is not None:
            grown[0] = float(number)
        pieces.append(message)
        on_text(message)
        return None
    if "result" in event or "error" in event:
        return event
    return None


def _json_body(raw: bytes, headers: dict[str, str]) -> Any:
    ctype = headers.get("content-type", "")
    if "html" in ctype or raw.lstrip()[:1] == b"<":
        raise _protocol()
    try:
        message = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise _protocol() from None
    return message


def _limit_of(message: Any) -> int:
    result = message.get("result") if isinstance(message, dict) else None
    tools = result.get("tools") if isinstance(result, dict) else None
    if not isinstance(tools, list):
        return 8000
    for tool in tools:
        if not isinstance(tool, dict) or tool.get("name") != "chat":
            continue
        schema = tool.get("inputSchema")
        if not isinstance(schema, dict):
            return 8000
        props = schema.get("properties")
        if not isinstance(props, dict):
            return 8000
        prompt = props.get("prompt")
        if not isinstance(prompt, dict):
            return 8000
        limit = prompt.get("maxLength")
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            return 8000
        return limit
    return 8000
