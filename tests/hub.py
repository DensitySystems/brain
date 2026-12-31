"""A stand-in for Account Centre and the hub, on this computer only."""

import http.server
import json
import threading
import time

KEY = "dcli_" + "A" * 43


class Hub:
    """Set approve, revoked, delay, status or replies to shape what it does."""

    def __init__(self) -> None:
        self.approve = False
        self.revoked = False
        self.delay = 0.0
        self.status = 200
        self.raw = b""
        self.result = None
        self.replies: list[str] = []
        self.prompts: list[str] = []
        hub = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                pass

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                code, out = hub.answer(self.path, self.headers.get("Authorization") == "Bearer " + KEY, body)
                data = out if isinstance(out, bytes) else json.dumps(out).encode()
                try:
                    self.send_response(code)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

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
