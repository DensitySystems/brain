"""Each connection failure names its reason. Certificate checking stays on."""

import http.server
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import runpy

ROOT = Path(__file__).resolve().parent.parent
BRAIN = ROOT / "brain"
KEY = "dcli_" + "A" * 43
CODE = "1234 5678"


def load():
    return runpy.run_path(str(BRAIN), run_name="brain_reach")


def _cert(directory: Path, name: str, san: str) -> tuple[str, str]:
    cert = str(directory / f"{name}.pem")
    key = str(directory / f"{name}.key")
    made = subprocess.run(
        [
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-keyout", key, "-out", cert,
            "-days", "1", "-nodes", "-subj", f"/CN={name}",
            "-addext", f"subjectAltName={san}",
            "-addext", "basicConstraints=CA:TRUE",
        ],
        capture_output=True,
    )
    if made.returncode != 0:
        raise unittest.SkipTest("openssl could not make a certificate")
    return cert, key


def _refused_port() -> int:
    """An unbound 127.0.0.1 port.

    macOS and Windows drop a SYN to a socket that is bound and not listening,
    so that connect times out. Nothing bound there is a refusal.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


def _listen() -> tuple[socket.socket, int]:
    server = socket.socket()
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    return server, server.getsockname()[1]


class Reasons(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = os.environ.get("BRAIN_ACCOUNT_ORIGIN")
        self._hub = os.environ.get("BRAIN_HUB")
        self._cert_file = os.environ.get("SSL_CERT_FILE")

    def tearDown(self) -> None:
        if self._saved is None:
            os.environ.pop("BRAIN_ACCOUNT_ORIGIN", None)
        else:
            os.environ["BRAIN_ACCOUNT_ORIGIN"] = self._saved
        if self._hub is None:
            os.environ.pop("BRAIN_HUB", None)
        else:
            os.environ["BRAIN_HUB"] = self._hub
        if self._cert_file is None:
            os.environ.pop("SSL_CERT_FILE", None)
        else:
            os.environ["SSL_CERT_FILE"] = self._cert_file

    def test_checking_stays_on(self) -> None:
        from brain_cli.trust import ISRG_ROOT_X1, client_context

        context = client_context()
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        names = []
        for cert in context.get_ca_certs():
            subject = {pair[0]: pair[1] for item in cert.get("subject", ()) for pair in item}
            names.append(subject.get("commonName"))
        self.assertIn("ISRG Root X1", names)
        self.assertIn("ISRG Root X2", names)
        for path in (BRAIN, ROOT / "brain_cli" / "trust.py", ROOT / "brain_cli" / "auth.py", ROOT / "brain_cli" / "hub" / "client.py"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("CERT_NONE", text, path.name)
            self.assertNotIn("verify=False", text, path.name)
            self.assertNotIn("verify = False", text, path.name)
            self.assertNotIn("check_hostname = False", text, path.name)
            self.assertNotIn("check_hostname=False", text, path.name)
        self.assertIn("BEGIN CERTIFICATE", ISRG_ROOT_X1)

    def test_a_refusal_stays_a_refusal_when_a_timeout_wraps_it(self) -> None:
        import errno
        import urllib.error

        from brain_cli.trust import reach_reason

        wrapped = TimeoutError(errno.ECONNREFUSED, "Connection refused")
        self.assertEqual(reach_reason(urllib.error.URLError(wrapped)), "Connection refused or blocked.")
        win = TimeoutError("timed out")
        win.winerror = 10061
        self.assertEqual(reach_reason(win), "Connection refused or blocked.")
        self.assertEqual(reach_reason(TimeoutError("timed out")), "Timed out.")
        dropped = TimeoutError("the connected party did not properly respond after a period of time")
        dropped.winerror = 10060
        self.assertEqual(reach_reason(dropped), "Timed out.")
        self.assertEqual(reach_reason(OSError("Connection timed out")), "Timed out.")

    def test_account_request_names_each_reason(self) -> None:
        brain = load()
        os.environ["BRAIN_ACCOUNT_ORIGIN"] = f"http://127.0.0.1:{_refused_port()}"
        status, body = brain["account_request"]("/api/cli/device", {"deviceSecretHash": "abc"}, timeout=2)
        self.assertEqual(status, 0)
        self.assertEqual(body.get("error"), "Connection refused or blocked.")

        os.environ["BRAIN_ACCOUNT_ORIGIN"] = "https://brain-429-no-such.invalid"
        status, body = brain["account_request"]("/api/cli/device", {"deviceSecretHash": "abc"}, timeout=2)
        self.assertEqual(status, 0)
        self.assertEqual(body.get("error"), "Name not found.")

        server, port = _listen()
        self.addCleanup(server.close)
        threading.Thread(target=self._stall, args=(server,), daemon=True).start()
        os.environ["BRAIN_ACCOUNT_ORIGIN"] = f"http://127.0.0.1:{port}"
        status, body = brain["account_request"]("/api/cli/device", {"deviceSecretHash": "abc"}, timeout=0.4)
        self.assertEqual(status, 0)
        self.assertEqual(body.get("error"), "Timed out.")

        directory = Path(tempfile.mkdtemp())
        cert, key = _cert(directory, "127.0.0.1", "IP:127.0.0.1")
        tls, tls_port = _listen()
        self.addCleanup(tls.close)
        threading.Thread(target=self._serve_tls, args=(tls, cert, key), daemon=True).start()
        os.environ["BRAIN_ACCOUNT_ORIGIN"] = f"https://127.0.0.1:{tls_port}"
        status, body = brain["account_request"]("/api/cli/device", {"deviceSecretHash": "abc"}, timeout=2)
        self.assertEqual(status, 0)
        self.assertEqual(body.get("error"), "Certificate not trusted.")
        self.assertEqual(body.get("issuer"), "127.0.0.1")
        from brain_cli.trust import reach_sentence

        self.assertIn("Issued by 127.0.0.1.", reach_sentence("Account Centre", body))
        self.assertNotIn(KEY, str(body))

    def test_sign_in_screen_uses_the_reason(self) -> None:
        brain = load()
        shown: list[str] = []
        closed = _refused_port()
        os.environ["BRAIN_ACCOUNT_ORIGIN"] = f"http://127.0.0.1:{closed}"
        os.environ["BRAIN_HUB"] = f"http://127.0.0.1:{closed}/mcp"
        text = brain["code_sign_in"](shown.append)
        self.assertIn("Connection refused or blocked.", text)
        self.assertIn("Could not reach Account Centre.", text)
        self.assertEqual(shown, [])
        self.assertNotIn(CODE, text)
        self.assertNotIn(KEY, text)

    def test_mcp_chat_names_each_reason(self) -> None:
        brain = load()
        chat = brain["mcp_chat"]
        with self.assertRaises(brain["BrainError"]) as caught:
            chat(f"http://127.0.0.1:{_refused_port()}/mcp", KEY, "hi")
        self.assertIn("Connection refused or blocked.", str(caught.exception))
        self.assertNotIn(KEY, str(caught.exception))

        with self.assertRaises(brain["BrainError"]) as caught:
            chat("https://brain-429-no-such.invalid/mcp", KEY, "hi")
        self.assertIn("Name not found.", str(caught.exception))
        self.assertNotIn(KEY, str(caught.exception))

        server, port = _listen()
        self.addCleanup(server.close)
        threading.Thread(target=self._stall, args=(server,), daemon=True).start()
        with self.assertRaises(brain["BrainError"]) as caught:
            chat(f"http://127.0.0.1:{port}/mcp", KEY, "hi", timeout=0.4)
        self.assertIn("Timed out.", str(caught.exception))
        self.assertNotIn(KEY, str(caught.exception))

        directory = Path(tempfile.mkdtemp())
        cert, key = _cert(directory, "hub", "IP:127.0.0.1")
        tls, tls_port = _listen()
        self.addCleanup(tls.close)
        threading.Thread(target=self._serve_tls, args=(tls, cert, key), daemon=True).start()
        with self.assertRaises(brain["BrainError"]) as caught:
            chat(f"https://127.0.0.1:{tls_port}/mcp", KEY, "hi", timeout=2)
        self.assertIn("Certificate not trusted.", str(caught.exception))
        self.assertNotIn(KEY, str(caught.exception))

    def test_hostname_check_stays_on(self) -> None:
        brain = load()
        directory = Path(tempfile.mkdtemp())
        cert, key = _cert(directory, "example.com", "DNS:example.com")
        server, port = _listen()
        self.addCleanup(server.close)
        threading.Thread(target=self._serve_tls, args=(server, cert, key), daemon=True).start()
        os.environ["SSL_CERT_FILE"] = cert
        os.environ["BRAIN_ACCOUNT_ORIGIN"] = f"https://127.0.0.1:{port}"
        status, body = brain["account_request"]("/api/cli/device", None, timeout=2)
        self.assertEqual(status, 0)
        self.assertEqual(body.get("error"), "Certificate not trusted.")
        matched, matched_key = _cert(directory, "127.0.0.1", "IP:127.0.0.1")
        good, good_port = _listen()
        self.addCleanup(good.close)
        threading.Thread(target=self._serve_tls, args=(good, matched, matched_key), daemon=True).start()
        os.environ["SSL_CERT_FILE"] = matched
        os.environ["BRAIN_ACCOUNT_ORIGIN"] = f"https://127.0.0.1:{good_port}"
        status, body = brain["account_request"]("/api/cli/device", {"deviceSecretHash": "abc"}, timeout=2)
        self.assertNotEqual(body.get("error"), "Certificate not trusted.")

    def test_public_roots_verify_without_the_system_store(self) -> None:
        from brain_cli.roots import PUBLIC_ROOTS
        from brain_cli.trust import issuer_name

        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.verify_mode = ssl.CERT_REQUIRED
        context.check_hostname = True
        context.load_verify_locations(cadata=PUBLIC_ROOTS)
        self.assertGreaterEqual(PUBLIC_ROOTS.count("BEGIN CERTIFICATE"), 100)
        self.assertNotIn("PRIVATE KEY", PUBLIC_ROOTS)
        for host in ("densitysystems.tech", "mcp.densitylabs.tech"):
            with socket.create_connection((host, 443), 10) as sock:
                with context.wrap_socket(sock, server_hostname=host) as tls:
                    der = tls.getpeercert(True)
                    self.assertIn("Let's Encrypt", issuer_name(der))
                    self.assertIn("YE1", issuer_name(der))

    def test_no_code_is_not_a_prompt_to_type_one(self) -> None:
        brain = load()
        title, body, foot = brain["auth_panel"]("", "Certificate not trusted. Issued by Let's Encrypt, YE1.", False, "")
        text = "\n".join([title, *body, foot])
        self.assertIn("No code was made.", text)
        self.assertIn("Let's Encrypt, YE1", text)
        self.assertNotIn("---- ----", text)
        self.assertNotIn("Enter this code", text)
        self.assertNotIn("new code", text)
        titled, lines, again = brain["auth_panel"]("1234 5678", "Waiting.", False, "https://densitysystems.tech")
        shown = "\n".join([titled, *lines, again])
        self.assertIn("1234 5678", shown)
        self.assertIn("Enter this code", shown)

    def test_only_the_shipped_root_verifies_both_sites(self) -> None:
        from brain_cli.trust import ISRG_ROOT_X1

        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.verify_mode = ssl.CERT_REQUIRED
        context.check_hostname = True
        context.load_verify_locations(cadata=ISRG_ROOT_X1)
        for host in ("densitysystems.tech", "mcp.densitylabs.tech"):
            with socket.create_connection((host, 443), 10) as sock:
                with context.wrap_socket(sock, server_hostname=host) as tls:
                    self.assertTrue(tls.getpeercert())

    def test_check_prints_each_result_and_no_secret(self) -> None:
        home = Path(tempfile.mkdtemp())
        (home / "cli-device.json").write_text('{"key": "%s", "lastUsedAt": "2027-01-02T00:00:00+00:00"}' % KEY)
        closed = _refused_port()
        (home / "config.toml").write_text(f'[mcp]\nurl = "http://127.0.0.1:{closed}/mcp"\n')
        env = dict(os.environ, BRAIN_HOME=str(home), BRAIN_ACCOUNT_ORIGIN=f"http://127.0.0.1:{closed}", PYTHONUTF8="1")
        done = subprocess.run(
            [sys.executable, str(BRAIN), "check"],
            capture_output=True, text=True, env=env, timeout=20,
        )
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("Account Centre: Connection refused or blocked.", done.stdout)
        self.assertIn("hub: Connection refused or blocked.", done.stdout)
        self.assertNotIn(KEY, done.stdout + done.stderr)
        self.assertNotIn(CODE, done.stdout + done.stderr)
        self.assertNotIn("Traceback", done.stderr)

        account, account_port = _listen()
        hub, hub_port = _listen()
        self.addCleanup(account.close)
        self.addCleanup(hub.close)
        threading.Thread(target=self._accept, args=(account,), daemon=True).start()
        threading.Thread(target=self._accept, args=(hub,), daemon=True).start()
        (home / "config.toml").write_text(f'[mcp]\nurl = "http://127.0.0.1:{hub_port}/mcp"\n')
        env["BRAIN_ACCOUNT_ORIGIN"] = f"http://127.0.0.1:{account_port}"
        done = subprocess.run(
            [sys.executable, str(BRAIN), "check"],
            capture_output=True, text=True, env=env, timeout=20,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Account Centre: ok", done.stdout)
        self.assertIn("hub: ok", done.stdout)
        self.assertNotIn(KEY, done.stdout + done.stderr)

    @staticmethod
    def _stall(server: socket.socket) -> None:
        try:
            conn, _addr = server.accept()
        except OSError:
            return
        try:
            threading.Event().wait(3)
        finally:
            conn.close()

    @staticmethod
    def _accept(server: socket.socket) -> None:
        try:
            conn, _addr = server.accept()
        except OSError:
            return
        conn.close()

    @staticmethod
    def _serve_tls(server: socket.socket, cert: str, key: str) -> None:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        try:
            conn, _addr = server.accept()
        except OSError:
            return
        try:
            tls = context.wrap_socket(conn, server_side=True)
            tls.recv(32)
            tls.close()
        except OSError:
            conn.close()


def _quiet_serve(server: http.server.ThreadingHTTPServer) -> None:
    try:
        server.serve_forever()
    except OSError:
        return


class Hello(unittest.TestCase):
    """A fresh start asks the hub to say hello, and sends no key."""

    MARK = "Until you sign in, this hello is the only open reply."
    WAITING = "The hub is not answering hellos yet. Sign-in goes through densitysystems.tech."
    SAID = (
        "Hi. This is Density Labs, an assistant you can reach from an MCP client. "
        "To sign in, use an Account Centre key or the sign-in page your client opened. "
        "Until you sign in, this hello is the only open reply."
    )

    def setUp(self) -> None:
        self._hub = os.environ.get("BRAIN_HUB")
        self.seen: list[tuple[str, str | None]] = []

    def tearDown(self) -> None:
        if self._hub is None:
            os.environ.pop("BRAIN_HUB", None)
        else:
            os.environ["BRAIN_HUB"] = self._hub

    def _serve(self, pages: dict[str, tuple[int, str]]) -> int:
        seen = self.seen

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args: object) -> None:
                return

            def do_GET(self) -> None:  # noqa: N802
                path = self.path.split("?", 1)[0]
                seen.append((path, self.headers.get("Authorization")))
                code, text = pages.get(path, (404, ""))
                raw = text.encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        threading.Thread(target=_quiet_serve, args=(server,), daemon=True).start()
        return server.server_port

    def test_the_hub_hello_is_read_with_no_key(self) -> None:
        port = self._serve({"/mcp": (200, self.SAID + "\n"), "/hello": (500, "should not be read")})
        os.environ["BRAIN_HUB"] = f"http://127.0.0.1:{port}/mcp"
        brain = load()
        heard = brain["hub_hello"]()
        self.assertEqual(heard, self.SAID)
        self.assertEqual(brain["hello_notice"](), self.SAID)
        self.assertEqual(self.seen, [("/mcp", None), ("/mcp", None)])
        self.assertNotIn(KEY, heard)

    def test_a_hub_that_is_not_saying_hello_names_that(self) -> None:
        denied = '{"error":"unauthorized"}'
        port = self._serve({"/mcp": (401, denied), "/hello": (401, denied)})
        os.environ["BRAIN_HUB"] = f"http://127.0.0.1:{port}/mcp"
        brain = load()
        self.assertEqual(brain["hub_hello"](), "")
        notice = brain["hello_notice"]()
        self.assertEqual(notice, self.WAITING)
        self.assertEqual([row[0] for row in self.seen], ["/mcp", "/hello", "/mcp", "/hello"])
        self.assertTrue(all(row[1] is None for row in self.seen))
        self.assertNotIn(KEY, notice)
        self.assertNotIn("unauthorized", notice)

    def test_hello_on_the_second_path_is_enough(self) -> None:
        port = self._serve({"/mcp": (401, '{"error":"unauthorized"}'), "/hello": (200, self.SAID + "\n")})
        os.environ["BRAIN_HUB"] = f"http://127.0.0.1:{port}/mcp"
        brain = load()
        self.assertEqual(brain["hub_hello"](), self.SAID)
        self.assertEqual([row[0] for row in self.seen], ["/mcp", "/hello"])
        self.assertTrue(all(row[1] is None for row in self.seen))

    def test_a_silent_host_is_asked_once(self) -> None:
        os.environ["BRAIN_HUB"] = "http://127.0.0.1:1/mcp"
        brain = load()
        self.assertEqual(brain["hub_hello"](), "")
        self.assertEqual(brain["hello_notice"](), self.WAITING)


if __name__ == "__main__":
    unittest.main()
