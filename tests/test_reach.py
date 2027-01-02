"""Each connection failure names its reason. Certificate checking stays on."""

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
        for path in (BRAIN, ROOT / "brain_cli" / "trust.py", ROOT / "brain_cli" / "auth.py", ROOT / "brain_cli" / "hub" / "client.py"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("CERT_NONE", text, path.name)
            self.assertNotIn("verify=False", text, path.name)
            self.assertNotIn("verify = False", text, path.name)
            self.assertNotIn("check_hostname = False", text, path.name)
            self.assertNotIn("check_hostname=False", text, path.name)
        self.assertIn("BEGIN CERTIFICATE", ISRG_ROOT_X1)

    def test_account_request_names_each_reason(self) -> None:
        brain = load()
        os.environ["BRAIN_ACCOUNT_ORIGIN"] = "http://127.0.0.1:1"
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
        self.assertNotIn(KEY, str(body))

    def test_sign_in_screen_uses_the_reason(self) -> None:
        brain = load()
        shown: list[str] = []
        os.environ["BRAIN_ACCOUNT_ORIGIN"] = "http://127.0.0.1:1"
        os.environ["BRAIN_HUB"] = "http://127.0.0.1:1/mcp"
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
            chat("http://127.0.0.1:1/mcp", KEY, "hi")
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
        (home / "config.toml").write_text('[mcp]\nurl = "http://127.0.0.1:1/mcp"\n')
        env = dict(os.environ, BRAIN_HOME=str(home), BRAIN_ACCOUNT_ORIGIN="http://127.0.0.1:1", PYTHONUTF8="1")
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


if __name__ == "__main__":
    unittest.main()
