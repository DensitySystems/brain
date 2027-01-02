"""The hub client. Plain JSON stays valid, and a stream arrives in pieces."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain_cli.contracts import BrainError, Cancel  # noqa: E402
from brain_cli.hub.client import Client  # noqa: E402
from brain_cli.hub.frame import Response  # noqa: E402
from brain_cli.hub.sse import Parser  # noqa: E402
from hub import KEY, Hub, Stream  # noqa: E402


def _refused_socket() -> tuple[socket.socket, int]:
    """A bound socket that never listens. A closed port times out on Windows."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    return sock, int(sock.getsockname()[1])


def _serve(server: object) -> None:
    try:
        server.serve_forever()  # type: ignore[attr-defined]
    except OSError:
        return


def _sse(events: list[dict], crlf: bool = False) -> bytes:
    nl = "\r\n" if crlf else "\n"
    parts = []
    for event in events:
        parts.append(f"event: message{nl}data: {json.dumps(event, ensure_ascii=False)}{nl}{nl}")
    return "".join(parts).encode()


def _progress(token: str, progress: int, message: str) -> dict:
    return {
        "jsonrpc": "2.0",
        "method": "notifications/progress",
        "params": {"progressToken": token, "progress": progress, "message": message},
    }


def _result(text: str, output_id: str = "") -> dict:
    body = {"text": text}
    if output_id:
        body["output_id"] = output_id
    return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(body)}]}}


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class HubCase(unittest.TestCase):
    def setUp(self) -> None:
        self._env = {key: os.environ.get(key) for key in list(os.environ) if "proxy" in key.lower() or key in ("SSL_CERT_FILE", "SSL_CERT_DIR")}
        for key in list(self._env):
            os.environ.pop(key, None)
        self.hub = Hub()
        self.addCleanup(self.hub.close)
        self.addCleanup(self._restore)

    def _restore(self) -> None:
        for key in list(os.environ):
            if "proxy" in key.lower() or key in ("SSL_CERT_FILE", "SSL_CERT_DIR"):
                os.environ.pop(key, None)
        for key, value in self._env.items():
            if value is not None:
                os.environ[key] = value

    def client(self, **kwargs: object) -> Client:
        values = {"stream": True, "timeout": 150}
        values.update(kwargs)
        made = Client(self.hub.url + "/mcp", KEY, **values)  # type: ignore[arg-type]
        self.addCleanup(made.close)
        return made


class Framing(unittest.TestCase):
    def test_bytes_split_anywhere_including_a_wide_character(self) -> None:
        blob = _sse([
            _progress("1", 1, "日"),
            _progress("1", 6, " next"),
            _result("日 next", "out_1"),
        ])
        self.assertIn("日".encode(), blob)
        whole = self._events(blob)
        for cut in range(len(blob) + 1):
            self.assertEqual(self._events(blob, cut), whole, cut)
        parser = Parser()
        stepped: list[dict] = []
        for byte in blob:
            stepped.extend(parser.feed(bytes([byte])))
        stepped.extend(parser.finish())
        self.assertEqual(stepped, whole)

    def test_crlf_and_keepalive_and_lf(self) -> None:
        events = [_progress("1", 2, "Hi"), _result("Hi")]
        self.assertEqual(self._events(_sse(events)), self._events(_sse(events, crlf=True)))
        wrapped = b": keep-alive\n\n" + _sse(events) + b":\n\n"
        self.assertEqual(self._events(wrapped), self._events(_sse(events)))

    def test_http_body_split_anywhere(self) -> None:
        body = "日".encode() * 3
        raw = b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body
        for cut in range(len(raw) + 1):
            reader = Response()
            got = b"".join(reader.feed(raw[:cut]) + reader.feed(raw[cut:]))
            self.assertTrue(reader.done)
            self.assertEqual(got, body)
        chunked = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n0\r\n\r\n"
        for cut in range(len(chunked) + 1):
            reader = Response()
            got = b"".join(reader.feed(chunked[:cut]) + reader.feed(chunked[cut:]))
            self.assertTrue(reader.done, cut)
            self.assertEqual(got, b"hello")

    def _events(self, blob: bytes, cut: int | None = None) -> list[dict]:
        parser = Parser()
        if cut is None:
            found = parser.feed(blob)
        else:
            found = parser.feed(blob[:cut]) + parser.feed(blob[cut:])
        return found + parser.finish()


class PlainJson(HubCase):
    def test_todays_json_body_is_the_answer(self) -> None:
        seen: dict[str, object] = {}

        def route(path: str, known: bool, body: bytes, headers: object) -> object:
            seen["accept"] = headers.get("Accept")  # type: ignore[attr-defined]
            seen["meta"] = "_meta" in json.loads(body)["params"]
            return self.hub.answer(path, known, body)

        self.hub.routes["/mcp"] = route
        pieces: list[str] = []
        reply = self.client().chat("hello", Cancel(), pieces.append)
        self.assertEqual(reply.text, "You said: hello")
        self.assertFalse(reply.streamed)
        self.assertEqual(pieces, [])
        self.assertEqual(reply.output_id, "")
        self.assertIn("application/json", str(seen["accept"]))
        self.assertIn("text/event-stream", str(seen["accept"]))
        self.assertTrue(seen["meta"])

    def test_json_split_across_packets_and_the_old_shapes(self) -> None:
        payload = json.dumps(_result("line 4", "out_9")).encode()
        self.hub.routes["/mcp"] = lambda *_args: Stream(
            payload, headers={"Content-Type": "application/json"}, pace=1,
        )
        reply = self.client().chat("q", Cancel(), lambda _text: None)
        self.assertEqual((reply.text, reply.output_id, reply.streamed), ("line 4", "out_9", False))

        self.hub.routes["/mcp"] = lambda *_args: (
            200,
            {"result": {"structuredContent": {"text": "from structured", "output_id": "out_2"}, "content": []}},
        )
        reply = self.client().chat("q", Cancel(), lambda _text: None)
        self.assertEqual((reply.text, reply.output_id), ("from structured", "out_2"))

        self.hub.routes["/mcp"] = lambda *_args: (
            200,
            {"result": {"content": [{"type": "text", "text": "not json"}]}},
        )
        self.assertEqual(self.client().chat("q", Cancel(), lambda _text: None).text, "not json")

    def test_stream_off_sends_the_old_request(self) -> None:
        seen: dict[str, object] = {}

        def route(path: str, known: bool, body: bytes, headers: object) -> object:
            message = json.loads(body)
            seen["accept"] = headers.get("Accept")  # type: ignore[attr-defined]
            seen["meta"] = message["params"].get("_meta")
            return self.hub.answer(path, known, body)

        self.hub.routes["/mcp"] = route
        reply = self.client(stream=False).chat("hello", Cancel(), lambda _text: None)
        self.assertEqual(reply.text, "You said: hello")
        self.assertEqual(seen["accept"], "application/json")
        self.assertIsNone(seen["meta"])


class Streaming(HubCase):
    def _serve(self, build) -> None:  # type: ignore[no-untyped-def]
        def route(_path: str, _known: bool, body: bytes, _headers: object) -> Stream:
            token = json.loads(body)["params"]["_meta"]["progressToken"]
            return build(token)

        self.hub.routes["/mcp"] = route

    def test_pieces_arrive_in_order_and_join(self) -> None:
        def build(token: str) -> Stream:
            text = "日 next"
            blob = b": keep-alive\n\n" + _sse([
                _progress(token, 0, "queued, 2 ahead"),
                _progress(token, 1, "日"),
                _progress(token, len(text), " next"),
                _result(text, "out_1"),
            ])
            return Stream(blob, pace=1)

        self._serve(build)
        pieces: list[str] = []
        status: list[str] = []
        reply = self.client().chat("q", Cancel(), pieces.append, status.append)
        self.assertEqual(pieces, ["日", " next"])
        self.assertEqual("".join(pieces), reply.text)
        self.assertTrue(reply.streamed)
        self.assertEqual(reply.output_id, "out_1")
        self.assertEqual(status, ["queued, 2 ahead"])

    def test_crlf_framing(self) -> None:
        def build(token: str) -> Stream:
            return Stream(_sse([_progress(token, 2, "Hi"), _result("Hi")], crlf=True))

        self._serve(build)
        pieces: list[str] = []
        reply = self.client().chat("q", Cancel(), pieces.append)
        self.assertEqual("".join(pieces), reply.text)
        self.assertEqual(reply.text, "Hi")

    def test_final_text_wins_when_it_is_longer_or_different(self) -> None:
        def longer(token: str) -> Stream:
            return Stream(_sse([_progress(token, 2, "Hi"), _result("Hi there")]))

        self._serve(longer)
        pieces: list[str] = []
        reply = self.client().chat("q", Cancel(), pieces.append)
        self.assertEqual(pieces, ["Hi", " there"])
        self.assertEqual(reply.text, "Hi there")
        self.assertTrue(reply.streamed)

        def different(token: str) -> Stream:
            return Stream(_sse([_progress(token, 5, "Hello"), _result("Goodbye")]))

        self._serve(different)
        pieces = []
        reply = self.client().chat("q", Cancel(), pieces.append)
        self.assertEqual(pieces, ["Hello"])
        self.assertEqual(reply.text, "Goodbye")
        self.assertFalse(reply.streamed)

    def test_a_progress_that_does_not_grow_is_ignored(self) -> None:
        def build(token: str) -> Stream:
            return Stream(_sse([
                _progress(token, 5, "Hello"),
                _progress(token, 5, "XXXX"),
                _result("Hello"),
            ]))

        self._serve(build)
        pieces: list[str] = []
        reply = self.client().chat("q", Cancel(), pieces.append)
        self.assertEqual(pieces, ["Hello"])
        self.assertTrue(reply.streamed)

    def test_a_cut_stream_is_not_the_answer(self) -> None:
        def build(token: str) -> Stream:
            return Stream(_sse([_progress(token, 4, "half")]), close=True)

        self._serve(build)
        with self.assertRaises(BrainError) as caught:
            self.client().chat("q", Cancel(), lambda _text: None)
        self.assertEqual(caught.exception.code, "protocol")
        self.assertNotIn(KEY, str(caught.exception))


class Failures(HubCase):
    def test_each_cause(self) -> None:
        client = self.client()
        for status, code in (
            (401, "signed_out"), (403, "signed_out"), (429, "busy"),
            (500, "down"), (502, "down"), (503, "down"), (504, "down"),
        ):
            self.hub.status = status
            with self.assertRaises(BrainError) as caught:
                client.chat("q", Cancel(), lambda _text: None)
            self.assertEqual(caught.exception.code, code, status)
            self.assertNotIn(KEY, caught.exception.message)
            self.assertNotIn(KEY, str(caught.exception))
        self.hub.status = 200
        self.hub.raw = b"<html>nope</html>"
        with self.assertRaises(BrainError) as caught:
            client.chat("q", Cancel(), lambda _text: None)
        self.assertEqual(caught.exception.code, "protocol")
        self.hub.raw = b'{"result":'
        with self.assertRaises(BrainError) as caught:
            client.chat("q", Cancel(), lambda _text: None)
        self.assertEqual(caught.exception.code, "protocol")
        self.hub.raw = b""
        self.hub.result = {"error": {"message": "prompt is too long"}}
        with self.assertRaises(BrainError) as caught:
            client.chat("q", Cancel(), lambda _text: None)
        self.assertEqual(caught.exception.code, "protocol")
        self.assertIn("prompt is too long", caught.exception.message)
        self.hub.result = {"result": {"isError": True, "content": [{"type": "text", "text": "slot is taken"}]}}
        with self.assertRaises(BrainError) as caught:
            client.chat("q", Cancel(), lambda _text: None)
        self.assertIn("slot is taken", caught.exception.message)
        self.hub.result = None

        self.hub.routes["/mcp"] = lambda *_args: (302, b"", {"Location": "http://evil.example/mcp"})
        before = self.hub.accepts
        with self.assertRaises(BrainError) as caught:
            client.chat("q", Cancel(), lambda _text: None)
        self.assertEqual(caught.exception.code, "protocol")
        self.assertEqual(self.hub.accepts, before + 1)

    def test_half_a_body(self) -> None:
        self.hub.routes["/mcp"] = lambda *_args: Stream(b'{"result":', length=40, close=True)
        with self.assertRaises(BrainError) as caught:
            self.client().chat("q", Cancel(), lambda _text: None)
        self.assertEqual(caught.exception.code, "protocol")

    def test_refused_unknown_and_bad_certificate(self) -> None:
        held, port = _refused_socket()
        self.addCleanup(held.close)
        refused = Client(f"http://127.0.0.1:{port}/mcp", KEY, timeout=2)
        self.addCleanup(refused.close)
        with self.assertRaises(BrainError) as caught:
            refused.chat("q", Cancel(), lambda _text: None)
        self.assertEqual(caught.exception.code, "offline")
        self.assertIn("Connection refused or blocked.", caught.exception.message)
        self.assertNotIn(KEY, caught.exception.message)
        missing = Client("https://no-such-brain-hub.invalid/mcp", KEY, timeout=2)
        self.addCleanup(missing.close)
        with self.assertRaises(BrainError) as caught:
            missing.chat("q", Cancel(), lambda _text: None)
        self.assertEqual(caught.exception.code, "offline")
        self.assertIn("Name not found.", caught.exception.message)
        directory = tempfile.mkdtemp()
        cert = str(Path(directory) / "cert.pem")
        key = str(Path(directory) / "key.pem")
        made = subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-keyout", key, "-out", cert,
             "-days", "1", "-nodes", "-subj", "/CN=127.0.0.1",
             "-addext", "subjectAltName=IP:127.0.0.1", "-addext", "basicConstraints=CA:TRUE"],
            capture_output=True,
        )
        if made.returncode != 0:
            self.skipTest("openssl could not make a certificate")
        tls = Hub(tls_cert=cert, tls_key=key)
        self.addCleanup(tls.close)
        bare = Client(tls.url + "/mcp", KEY, timeout=2)
        self.addCleanup(bare.close)
        with self.assertRaises(BrainError) as caught:
            bare.chat("q", Cancel(), lambda _text: None)
        self.assertEqual(caught.exception.code, "offline")
        self.assertIn("Certificate not trusted.", caught.exception.message)
        self.assertNotIn(KEY, str(caught.exception))
        previous = os.environ.get("SSL_CERT_FILE")
        os.environ["SSL_CERT_FILE"] = cert

        def restore_cert() -> None:
            if previous is None:
                os.environ.pop("SSL_CERT_FILE", None)
            else:
                os.environ["SSL_CERT_FILE"] = previous

        self.addCleanup(restore_cert)
        pieces: list[str] = []
        trusted = Client(tls.url + "/mcp", KEY, timeout=2)
        self.addCleanup(trusted.close)
        reply = trusted.chat("q", Cancel(), pieces.append)
        self.assertEqual(reply.text, "You said: q")
        self.assertEqual(pieces, [])

    def test_the_key_is_scrubbed_from_a_reply_error(self) -> None:
        secret = "dcli_" + "B" * 43

        def route(_path: str, _known: bool, _body: bytes, _headers: object) -> tuple:
            return 200, {"error": {"message": "no " + secret}}

        self.hub.routes["/mcp"] = route
        named = Client(self.hub.url + "/mcp", secret)
        self.addCleanup(named.close)
        with self.assertRaises(BrainError) as caught:
            named.chat("q", Cancel(), lambda _text: None)
        self.assertNotIn(secret, caught.exception.message)
        self.assertNotIn(secret, str(caught.exception))
        self.assertIn("…", caught.exception.message)

    def test_only_https_leaves_this_computer(self) -> None:
        with self.assertRaises(BrainError) as caught:
            Client("http://example.com/mcp", KEY)
        self.assertEqual(caught.exception.code, "config")


class CancelAndTime(HubCase):
    def test_cancel_closes_while_the_server_is_silent(self) -> None:
        stream = Stream(b"", hold=3, length=32)
        self.hub.routes["/mcp"] = lambda *_args: stream
        box: list[object] = []

        def run() -> None:
            try:
                box.append(self.client().chat("q", cancel, lambda _text: None))
            except BrainError as error:
                box.append(error)

        cancel = Cancel()
        threading.Thread(target=run, daemon=True).start()
        self.assertTrue(stream.ready.wait(2))
        import time
        started = time.monotonic()
        cancel.cancel()
        self.assertTrue(stream.closed.wait(0.2))
        self.assertLess(time.monotonic() - started, 0.2)
        for _ in range(50):
            if box:
                break
            time.sleep(0.01)
        self.assertIsInstance(box[0], BrainError)
        self.assertEqual((box[0].code, box[0].message), ("refused", "Stopped."))  # type: ignore[attr-defined]

    def test_a_quiet_stream_times_out_on_a_fake_clock(self) -> None:
        clock = Clock()
        token_box: list[str] = []

        def route(_path: str, _known: bool, body: bytes, _headers: object) -> Stream:
            token = json.loads(body)["params"]["_meta"]["progressToken"]
            token_box.append(token)
            blob = _sse([_progress(token, 4, "half")])
            return Stream(blob, length=len(blob) + 400, hold_after=3)

        self.hub.routes["/mcp"] = route
        box: list[BrainError] = []
        seen = threading.Event()

        def run() -> None:
            try:
                self.client(clock=clock).chat("q", Cancel(), lambda _text: seen.set())
            except BrainError as error:
                box.append(error)

        threading.Thread(target=run, daemon=True).start()
        self.assertTrue(seen.wait(2))
        clock.advance(30)
        for _ in range(50):
            if box:
                break
            threading.Event().wait(0.02)
        self.assertEqual(box[0].code, "timeout")
        self.assertIn("30", box[0].message)

    def test_silence_before_any_byte_uses_the_whole_limit(self) -> None:
        clock = Clock()
        stream = Stream(b"", hold=3, length=16)
        self.hub.routes["/mcp"] = lambda *_args: stream
        box: list[BrainError] = []

        def run() -> None:
            try:
                self.client(clock=clock).chat("q", Cancel(), lambda _text: None)
            except BrainError as error:
                box.append(error)

        threading.Thread(target=run, daemon=True).start()
        self.assertTrue(stream.ready.wait(2))
        clock.advance(30)
        threading.Event().wait(0.1)
        self.assertEqual(box, [])
        clock.advance(120)
        for _ in range(50):
            if box:
                break
            threading.Event().wait(0.02)
        self.assertEqual(box[0].code, "timeout")
        self.assertIn("150", box[0].message)
        self.assertIn("Brain took longer than 150 seconds.", box[0].message)


class LimitAndProxy(HubCase):
    def test_prompt_limit_is_read_once_and_kept_a_day(self) -> None:
        clock = Clock()
        calls = {"n": 0}

        def route(_path: str, _known: bool, body: bytes, _headers: object) -> tuple:
            message = json.loads(body)
            if message["method"] == "tools/list":
                calls["n"] += 1
                return 200, {"result": {"tools": [{"name": "chat", "inputSchema": {"properties": {"prompt": {"maxLength": 7800}}}}]}}
            return self.hub.answer(_path, _known, body)

        self.hub.routes["/mcp"] = route
        client = self.client(clock=clock)
        self.assertEqual(client.prompt_limit(), 7800)
        self.assertEqual(client.prompt_limit(), 7800)
        self.assertEqual(calls["n"], 1)
        clock.advance(86400)
        self.assertEqual(client.prompt_limit(), 7800)
        self.assertEqual(calls["n"], 2)
        self.assertEqual(client.chat("hi", Cancel(), lambda _text: None).text, "You said: hi")
        self.assertEqual(self.hub.accepts, 1)

    def test_eight_thousand_when_the_hub_says_nothing(self) -> None:
        calls = {"n": 0}

        def route(_path: str, _known: bool, body: bytes, _headers: object) -> tuple:
            if json.loads(body)["method"] == "tools/list":
                calls["n"] += 1
                return 200, {}
            return 200, {"result": {"content": [{"type": "text", "text": json.dumps({"text": "ok"})}]}}

        self.hub.routes["/mcp"] = route
        client = self.client()
        self.assertEqual(client.prompt_limit(), 8000)
        self.assertEqual(client.prompt_limit(), 8000)
        self.assertEqual(calls["n"], 1)
        self.hub.routes["/mcp"] = lambda *_args: (500, {})
        other = self.client()
        self.assertEqual(other.prompt_limit(), 8000)

    def test_proxy_is_used_and_can_be_bypassed(self) -> None:
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        seen: list[str] = []

        class Proxy(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args: object) -> None:
                pass

            def do_POST(self) -> None:
                seen.append(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
                data = json.dumps({"result": {"content": [{"type": "text", "text": json.dumps({"text": "via proxy"})}]}}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
        threading.Thread(target=_serve, args=(server,), daemon=True).start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        os.environ["http_proxy"] = f"http://127.0.0.1:{server.server_port}"
        os.environ["NO_PROXY"] = ""
        # The address is on this computer, so plain http is allowed, and the
        # proxy environment is what steers it off the direct connection.
        proxied = Client(self.hub.url + "/mcp", KEY, timeout=2)
        self.addCleanup(proxied.close)
        reply = proxied.chat("q", Cancel(), lambda _text: None)
        self.assertEqual(reply.text, "via proxy")
        self.assertTrue(seen)
        self.assertIn(str(self.hub.server.server_port), seen[0])

        os.environ["NO_PROXY"] = "127.0.0.1,localhost"
        os.environ["http_proxy"] = "http://127.0.0.1:1"
        direct = self.client().chat("hello", Cancel(), lambda _text: None)
        self.assertEqual(direct.text, "You said: hello")


class Routes(HubCase):
    def test_a_route_replaces_one_path(self) -> None:
        self.hub.routes["/api/cli/device/revoke"] = lambda *_args: (200, {"revoked": True})
        import urllib.request
        request = urllib.request.Request(self.hub.url + "/api/cli/device/revoke", data=b"", method="POST")
        with urllib.request.urlopen(request, timeout=2) as response:
            self.assertEqual(json.loads(response.read()), {"revoked": True})
        request = urllib.request.Request(
            self.hub.url + "/mcp",
            data=json.dumps({"params": {"arguments": {"prompt": "hi"}}}).encode(),
            method="POST",
            headers={"Authorization": "Bearer " + KEY},
        )
        with urllib.request.urlopen(request, timeout=2) as response:
            body = json.loads(response.read())
        self.assertIn("You said: hi", body["result"]["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
