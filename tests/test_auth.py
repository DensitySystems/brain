"""Lane 07. No test talks to the real account site or the real hub."""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import webbrowser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest.mock import patch


class _Door(ThreadingHTTPServer):
    """Twenty sign-in checks connect at once. The default queue of 5 refuses the rest on Windows."""

    request_queue_size = 128

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain_cli.auth import REVOKE_TIMEOUT, DeviceAuth, open_auth  # noqa: E402
from brain_cli.commands.login import COMMAND as LOGIN  # noqa: E402
from brain_cli.commands.logout import COMMAND as LOGOUT  # noqa: E402
from brain_cli.commands.logout import words  # noqa: E402
from brain_cli.commands.status import COMMAND as STATUS  # noqa: E402
from brain_cli.contracts import BrainError, Cancel, SignOut  # noqa: E402
from brain_cli.keystore import Keystore  # noqa: E402
from brain_cli.testing import FakeConsole, fake_context  # noqa: E402

KEY = "dcli_" + "A" * 43
OTHER = "dcli_" + "B" * 43
API = "anv_" + "C" * 43


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0
        self.waits: list[float] = []
        self.on_wait: Any = None

    def now(self) -> float:
        return self.t

    def wait(self, seconds: float, cancel: Cancel) -> bool:
        self.waits.append(seconds)
        if self.on_wait is not None:
            self.on_wait(self, cancel)
        if cancel.cancelled:
            return False
        self.t += max(0.0, seconds)
        return True


class Script:
    def __init__(self, steps: list[Any]) -> None:
        self.steps = list(steps)
        self.calls: list[tuple[Any, ...]] = []

    def __call__(self, path: str, payload: Any, headers: dict[str, str], timeout: float, cancel: Cancel) -> tuple[int, dict[str, Any]]:
        self.calls.append((path, payload, dict(headers), timeout))
        step = self.steps.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step


class AuthCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name)

    def auth(self, steps: list[Any] | None = None, clock: FakeClock | None = None, **kwargs: Any) -> DeviceAuth:
        script = Script(steps or [])
        return DeviceAuth(
            self.home, "http://127.0.0.1:9", post=script, clock=clock or FakeClock(),
            hub_check=kwargs.pop("hub_check", lambda: True), **kwargs,
        )

    def test_codes_follow_the_server_clock(self) -> None:
        cases = {
            "approved": ([(200, {"userCode": "12345678"}), (200, {"status": "approved", "key": KEY})], [], True),
            "expired": ([(200, {"userCode": "12345678"}), (200, {"status": "expired"})], [], False),
            "used": ([(200, {"userCode": "12345678"}), (200, {"status": "used"})], [], False),
            "slow": (
                [
                    (200, {"userCode": "12345678"}),
                    (200, {"status": "pending"}),
                    (200, {"status": "slow_down"}),
                    (200, {"status": "approved", "key": KEY}),
                ],
                [5, 10],
                True,
            ),
            "told": (
                [(200, {"userCode": "12345678"}), (200, {"status": "pending", "interval": 9}), (200, {"status": "approved", "key": KEY})],
                [9],
                True,
            ),
            "told_fast": (
                [(200, {"userCode": "12345678"}), (200, {"status": "pending", "interval": 2}), (200, {"status": "approved", "key": KEY})],
                [2],
                True,
            ),
            "back": (
                [(200, {"userCode": "12345678"}), (0, {}), (200, {"status": "approved", "key": KEY})],
                [10],
                True,
            ),
        }
        for name, (steps, waits, saved) in cases.items():
            with self.subTest(name=name):
                home = self.home / name
                home.mkdir()
                clock = FakeClock()
                script = Script(steps)
                auth = DeviceAuth(home, "http://127.0.0.1:9", post=script, clock=clock, hub_check=lambda: True)
                shown: list[tuple[str, str]] = []
                started = time.monotonic()
                try:
                    auth.sign_in_code(lambda code, url: shown.append((code, url)), Cancel())
                except BrainError as exc:
                    self.assertFalse(saved, name)
                    self.assertNotIn(KEY, str(exc))
                else:
                    self.assertTrue(saved, name)
                self.assertLess(time.monotonic() - started, 1, name)
                self.assertEqual(clock.waits, waits, name)
                self.assertEqual((home / "cli-device.json").exists(), saved, name)
                if shown:
                    self.assertEqual(shown[0][0], "1234 5678")
                    self.assertTrue(shown[0][1].endswith("/account-centre?section=secrets"))

    def test_a_timeout_backs_off_and_a_lost_network_comes_back(self) -> None:
        clock = FakeClock()
        script = Script([(200, {"userCode": "12345678"}), TimeoutError("quiet"), (200, {"status": "approved", "key": KEY})])
        auth = DeviceAuth(self.home, "http://127.0.0.1:9", post=script, clock=clock, hub_check=lambda: True)
        auth.sign_in_code(lambda code, url: None, Cancel())
        self.assertEqual(clock.waits, [10])
        self.assertEqual(auth.key(), KEY)

    def test_ctrl_c_stops_before_a_key_is_saved(self) -> None:
        clock = FakeClock()

        def stop(_clock: FakeClock, cancel: Cancel) -> None:
            cancel.cancel()

        clock.on_wait = stop
        script = Script([(200, {"userCode": "12345678"}), (200, {"status": "pending"}), (200, {"status": "approved", "key": KEY})])
        auth = DeviceAuth(self.home, "http://127.0.0.1:9", post=script, clock=clock, hub_check=lambda: True)
        with self.assertRaises(BrainError) as caught:
            auth.sign_in_code(lambda code, url: None, Cancel())
        self.assertEqual(caught.exception.message, "Stopped.")
        self.assertFalse((self.home / "cli-device.json").exists())
        self.assertEqual(len(script.calls), 2)
        again = FakeClock()
        again.on_wait = stop
        auth = DeviceAuth(
            self.home, "http://127.0.0.1:9",
            post=Script([(200, {"userCode": "12345678"}), (200, {"status": "pending"})]),
            clock=again, hub_check=lambda: True,
        )
        ctx = fake_context(home=self.home)
        ctx.auth = auth
        ctx.console = FakeConsole()
        self.assertEqual(LOGIN.run(argparse.Namespace(), ctx), 130)
        self.assertNotIn("Traceback", ctx.console.stderr)
        self.assertFalse((self.home / "cli-device.json").exists())

    def test_login_says_how_long_is_left_and_can_open_a_browser(self) -> None:
        clock = FakeClock()
        script = Script([
            (200, {"userCode": "12345678", "expires_in": 600}),
            (200, {"status": "pending", "interval": 61}),
            (200, {"status": "approved", "key": KEY}),
        ])
        auth = DeviceAuth(self.home, "http://127.0.0.1:9", post=script, clock=clock, hub_check=lambda: True)
        ctx = fake_context(home=self.home)
        ctx.auth = auth
        ctx.home = self.home
        ctx.console = FakeConsole(tty=True, answers=[True])
        with patch.dict(os.environ, {"DISPLAY": ":1", "SSH_CONNECTION": "", "SSH_CLIENT": "", "SSH_TTY": ""}, clear=False):
            with patch.object(webbrowser, "open") as opened:
                code = LOGIN.run(argparse.Namespace(), ctx)
        self.assertEqual(code, 0)
        self.assertEqual(ctx.console.stdout.splitlines()[0], "1234 5678")
        self.assertIn("10 minutes left.", ctx.console.statuses)
        self.assertIn("9 minutes left.", ctx.console.statuses)
        self.assertTrue(opened.called)
        self.assertNotIn(KEY, ctx.console.stdout + ctx.console.stderr)

    def test_ssh_never_offers_a_browser(self) -> None:
        script = Script([(200, {"userCode": "12345678"}), (200, {"status": "approved", "key": KEY})])
        auth = DeviceAuth(self.home, "http://127.0.0.1:9", post=script, clock=FakeClock(), hub_check=lambda: True)
        ctx = fake_context(home=self.home)
        ctx.auth = auth
        ctx.console = FakeConsole(tty=True, answers=[True])
        with patch.dict(os.environ, {"DISPLAY": ":1", "SSH_CONNECTION": "1 2"}, clear=False):
            with patch.object(webbrowser, "open") as opened:
                self.assertEqual(LOGIN.run(argparse.Namespace(), ctx), 0)
        self.assertFalse(opened.called)
        self.assertEqual(ctx.console.answers, [True])

    def test_login_stops_when_already_signed_in(self) -> None:
        Keystore(self.home).save(KEY)
        script = Script([(200, {})])
        auth = DeviceAuth(self.home, "http://127.0.0.1:9", post=script, clock=FakeClock(), hub_check=lambda: True)
        ctx = fake_context(home=self.home)
        ctx.auth = auth
        ctx.console = FakeConsole()
        self.assertEqual(LOGIN.run(argparse.Namespace(), ctx), 0)
        self.assertEqual(ctx.console.stdout, "Already signed in.\n")
        self.assertEqual(script.calls[0][0], "/api/cli/device/use")

    def test_an_api_key_is_read_and_never_shown(self) -> None:
        script = Script([(200, {"key": KEY})])
        auth = DeviceAuth(self.home, "http://127.0.0.1:9", post=script, clock=FakeClock(), hub_check=lambda: True)
        ctx = fake_context(home=self.home)
        ctx.auth = auth
        ctx.console = FakeConsole()
        with patch("sys.stdin.readline", return_value=API + "\n"):
            code = LOGIN.run(argparse.Namespace(api_key=True), ctx)
        self.assertEqual(code, 0)
        self.assertEqual(script.calls[0][0], "/api/cli/device/key")
        self.assertEqual(script.calls[0][1]["apiKey"], API)
        self.assertNotIn(API, ctx.console.stdout + ctx.console.stderr)
        self.assertNotIn(KEY, ctx.console.stdout + ctx.console.stderr)
        self.assertEqual(ctx.console.stdout, "Signed in.\n")

    def test_a_crash_does_not_contain_the_key(self) -> None:
        def boom(*_args: Any) -> tuple[int, dict[str, Any]]:
            raise RuntimeError(f"Bearer {API} and {KEY}")

        auth = DeviceAuth(self.home, "http://127.0.0.1:9", post=boom, clock=FakeClock(), hub_check=lambda: True)
        ctx = fake_context(home=self.home)
        ctx.auth = auth
        ctx.console = FakeConsole()
        with patch("sys.stdin.readline", return_value=API + "\n"):
            code = LOGIN.run(argparse.Namespace(api_key=True, debug=True), ctx)
        self.assertEqual(code, 1)
        blob = ctx.console.stdout + ctx.console.stderr
        self.assertNotIn(API, blob)
        self.assertNotIn(KEY, blob)
        self.assertNotIn("Traceback", blob)
        for path in self.home.rglob("*"):
            if path.is_file():
                self.assertNotIn(API, path.read_text(errors="replace"))
                self.assertNotIn(KEY, path.read_text(errors="replace"))

    def test_five_revoke_answers(self) -> None:
        answers = [
            ((200, {"revoked": True}), "cancelled", "Signed out. The key is cancelled on the server."),
            ((401, {}), "cancelled", "Signed out. The key is cancelled on the server."),
            ((404, {"error": "missing"}), "not_supported", "Signed out here. This server cannot cancel the key yet."),
            ((500, {}), "not_cancelled", "Signed out here. The key could not be cancelled on the server."),
            ((0, {}), "not_cancelled", "Signed out here. The key could not be cancelled on the server."),
        ]
        for step, server, sentence in answers:
            with self.subTest(server=server, status=step[0]):
                home = self.home / str(step[0])
                home.mkdir()
                Keystore(home).save(KEY)
                script = Script([step])
                auth = DeviceAuth(home, "http://127.0.0.1:9", post=script, clock=FakeClock(), hub_check=lambda: True)
                ctx = fake_context(home=home)
                ctx.auth = auth
                ctx.console = FakeConsole()
                self.assertEqual(LOGOUT.run(argparse.Namespace(), ctx), 0)
                self.assertEqual(ctx.console.stdout.strip(), sentence)
                self.assertFalse((home / "cli-device.json").exists())
                self.assertNotIn(KEY, ctx.console.stdout + ctx.console.stderr)
                path, payload, headers, timeout = script.calls[0]
                self.assertEqual(path, "/api/cli/device/revoke")
                self.assertIsNone(payload)
                self.assertEqual(headers["Authorization"], "Bearer " + KEY)
                self.assertEqual(timeout, REVOKE_TIMEOUT)
                self.assertEqual(words(SignOut(True, server)), sentence)  # type: ignore[arg-type]

    def test_logout_with_no_key_does_not_call(self) -> None:
        def refuse(*_args: Any) -> tuple[int, dict[str, Any]]:
            raise AssertionError("called")

        auth = DeviceAuth(self.home, "http://127.0.0.1:9", post=refuse, hub_check=lambda: True)
        ctx = fake_context(home=self.home)
        ctx.auth = auth
        ctx.console = FakeConsole()
        self.assertEqual(LOGOUT.run(argparse.Namespace(), ctx), 0)
        self.assertEqual(ctx.console.stdout, "Not signed in.\n")

    def test_status_words(self) -> None:
        checks = [
            ("out", [], "Not signed in.", 3, False),
            ("in", [(200, {})], "Signed in.", 0, True),
            ("dead", [(401, {})], "This sign-in expired.", 3, False),
            ("down", [(503, {})], "Account Centre is down.", 1, True),
            ("net", [(0, {})], "No network.", 1, True),
            ("hub", [(200, {})], "The hub is down.", 1, True),
        ]
        for name, steps, sentence, code, keep in checks:
            with self.subTest(name=name):
                home = self.home / name
                home.mkdir()
                if name != "out":
                    Keystore(home).save(KEY)
                auth = DeviceAuth(
                    home, "http://127.0.0.1:9", post=Script(steps), clock=FakeClock(),
                    hub_check=lambda up=name: up not in ("hub", "net"),
                )
                ctx = fake_context(home=home)
                ctx.auth = auth
                ctx.home = home
                ctx.console = FakeConsole()
                self.assertEqual(STATUS.run(argparse.Namespace(), ctx), code)
                self.assertEqual(ctx.console.stdout.strip(), sentence)
                self.assertEqual((home / "cli-device.json").exists(), keep)
                self.assertNotIn(KEY, ctx.console.stdout)

    def test_status_json_has_no_key(self) -> None:
        Keystore(self.home).save(KEY)
        auth = DeviceAuth(self.home, "http://127.0.0.1:9", post=Script([(200, {})]), hub_check=lambda: True)
        ctx = fake_context(home=self.home)
        ctx.auth = auth
        ctx.home = self.home
        ctx.console = FakeConsole()
        self.assertEqual(STATUS.run(argparse.Namespace(json=True), ctx), 0)
        body = json.loads(ctx.console.stdout)
        self.assertEqual(body["sentence"], "Signed in.")
        self.assertEqual(body["state"], "signed_in")
        self.assertNotIn(KEY, ctx.console.stdout)

    def test_old_key_file_still_works_and_is_tightened(self) -> None:
        path = self.home / "cli-device.json"
        when = datetime.now(timezone.utc).isoformat()
        path.write_text(json.dumps({"key": KEY, "lastUsedAt": when}), encoding="utf-8")
        os.chmod(path, 0o644)
        store = Keystore(self.home)
        self.assertEqual(store.load().key, KEY)  # type: ignore[union-attr]
        if os.name == "nt":
            self.assertNotIn(KEY, path.read_text(encoding="utf-8"))
        else:
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertIn(KEY, path.read_text(encoding="utf-8"))
        self.assertEqual(store.load().key, KEY)  # type: ignore[union-attr]

    def test_a_sealed_file_hides_the_key(self) -> None:
        store = Keystore(self.home)
        store.seal = True
        store._protect = lambda data: b"\x01" + data[::-1]  # type: ignore[method-assign]
        store._unprotect = lambda data: data[1:][::-1]  # type: ignore[method-assign]
        store.save(KEY)
        self.assertNotIn(KEY, (self.home / "cli-device.json").read_text(encoding="utf-8"))
        self.assertEqual(store.load().key, KEY)  # type: ignore[union-attr]

    def test_seven_days_unused_needs_a_new_sign_in(self) -> None:
        start = datetime(2026, 6, 1, tzinfo=timezone.utc)
        store = Keystore(self.home, lambda: start)
        store.save(KEY, start)
        fresh = Keystore(self.home, lambda: start + timedelta(days=7) - timedelta(seconds=1))
        self.assertEqual(fresh.load().key, KEY)  # type: ignore[union-attr]
        stale = Keystore(self.home, lambda: start + timedelta(days=7))
        self.assertIsNone(stale.load())
        self.assertEqual(stale.why, "idle")
        self.assertFalse(stale.path.exists())

    def test_a_refused_read_is_not_a_sign_out(self) -> None:
        store = Keystore(self.home)
        store.save(KEY)
        real = Path.read_bytes
        calls = {"n": 0}

        def flaky(path: Path, *_args: Any, **_kwargs: Any) -> bytes:
            if path.name == "cli-device.json":
                calls["n"] += 1
                if calls["n"] < 3:
                    raise PermissionError("busy")
            return real(path)

        with patch.object(Path, "read_bytes", flaky):
            self.assertEqual(store.load().key, KEY)  # type: ignore[union-attr]
        self.assertGreaterEqual(calls["n"], 3)
        self.assertTrue(store.path.exists())

    def test_twenty_processes_stay_signed_in_while_the_key_is_renewed(self) -> None:
        Keystore(self.home).save(KEY)
        serve = _server(lambda _path, _body: (200, {}))
        self.addCleanup(serve.close)
        child = (
            "import sys\n"
            "from pathlib import Path\n"
            "from brain_cli.auth import DeviceAuth\n"
            "from brain_cli.keystore import Keystore\n"
            "home, origin, key = Path(sys.argv[1]), sys.argv[2], sys.argv[3]\n"
            "store, auth = Keystore(home), DeviceAuth(home, origin, hub_check=lambda: True)\n"
            "for _ in range(12):\n"
            "    got = store.load()\n"
            "    if got is None or got.key != key:\n"
            "        sys.exit(2)\n"
            "    try:\n"
            "        if auth.key() != key or auth.state(True) != 'signed_in':\n"
            "            sys.exit(3)\n"
            "    except Exception as exc:\n"
            "        sys.stderr.write(type(exc).__name__)\n"
            "        sys.exit(4)\n"
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent)
        env.pop("BRAIN_ACCOUNT_ORIGIN", None)
        stop = threading.Event()

        def renew() -> None:
            store = Keystore(self.home)
            while not stop.is_set():
                store.save(KEY)

        threading.Thread(target=renew, daemon=True).start()
        procs = [
            subprocess.Popen(
                [sys.executable, "-B", "-c", child, str(self.home), serve.url, KEY],
                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            for _ in range(20)
        ]
        codes = []
        for proc in procs:
            _out, err = proc.communicate(timeout=30)
            codes.append((proc.returncode, err))
        stop.set()
        self.assertEqual([item[0] for item in codes], [0] * 20, codes[:3])
        self.assertEqual(Keystore(self.home).load().key, KEY)  # type: ignore[union-attr]

    def test_revoke_404_on_the_wire_still_signs_out(self) -> None:
        Keystore(self.home).save(KEY)
        serve = _server(lambda _path, _body: (404, b"<html>no such call</html>"))
        self.addCleanup(serve.close)
        auth = DeviceAuth(self.home, serve.url, hub_check=lambda: True)
        result = auth.sign_out()
        self.assertEqual(result, SignOut(True, "not_supported"))
        self.assertFalse((self.home / "cli-device.json").exists())
        self.assertEqual(serve.seen[0][0], "/api/cli/device/revoke")
        self.assertEqual(serve.seen[0][1], "Bearer " + KEY)
        self.assertEqual(serve.seen[0][2], b"")
        self.assertEqual([row[0] for row in serve.seen], ["/api/cli/device/revoke"])

    def test_a_redirect_is_not_followed(self) -> None:
        Keystore(self.home).save(KEY)
        serve = _server(lambda _path, _body: (302, b""))
        self.addCleanup(serve.close)
        auth = DeviceAuth(self.home, serve.url, hub_check=lambda: True)
        self.assertEqual(auth.sign_out().server, "not_cancelled")
        self.assertEqual([row[0] for row in serve.seen], ["/api/cli/device/revoke"])
        self.assertFalse((self.home / "cli-device.json").exists())

    def test_logout_with_no_network_finishes_within_six_seconds(self) -> None:
        Keystore(self.home).save(KEY)
        sock = socket.socket()
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 0))
        sock.listen(8)
        self.addCleanup(sock.close)
        port = sock.getsockname()[1]
        held: list[socket.socket] = []

        def accept() -> None:
            while True:
                try:
                    conn, _addr = sock.accept()
                except OSError:
                    return
                held.append(conn)

        threading.Thread(target=accept, daemon=True).start()
        auth = DeviceAuth(self.home, f"http://127.0.0.1:{port}", hub_check=lambda: True)
        started = time.monotonic()
        result = auth.sign_out()
        elapsed = time.monotonic() - started
        for conn in held:
            conn.close()
        self.assertEqual(result, SignOut(True, "not_cancelled"))
        self.assertFalse((self.home / "cli-device.json").exists())
        self.assertLess(elapsed, 6, elapsed)
        self.assertGreaterEqual(elapsed, 4.5, elapsed)

    def test_account_url_stays_on_https_or_this_computer(self) -> None:
        from brain_cli.testing import FakeSettings

        public = open_auth(self.home, FakeSettings(account__url="http://evil.example"), {})
        self.assertEqual(public.origin, "https://densitysystems.tech")
        local = open_auth(self.home, FakeSettings(account__url="http://127.0.0.1:9/ignored"), {})
        self.assertEqual(local.origin, "http://127.0.0.1:9")
        named = open_auth(self.home, None, {"BRAIN_ACCOUNT_ORIGIN": "https://accounts.example"})
        self.assertEqual(named.origin, "https://accounts.example")

    def test_commands_are_named_for_the_loader(self) -> None:
        for command in (LOGIN, LOGOUT, STATUS):
            self.assertFalse(command.help.endswith("."))
            self.assertEqual(command.help, command.help.lower())
        parser = argparse.ArgumentParser()
        LOGIN.add_args(parser)
        STATUS.add_args(parser)
        self.assertEqual(LOGIN.name, "login")
        self.assertEqual(LOGOUT.name, "logout")
        self.assertEqual(STATUS.name, "status")


class EitherDoor(AuthCase):
    """The sign-in works when the hub answers, and when only Account Centre answers."""

    def _door(self, answers: list[tuple[int, dict[str, Any]]]) -> _Box:
        pending = list(answers)

        def handler(_path: str, _body: bytes) -> tuple[int, dict[str, Any]]:
            return pending.pop(0) if pending else (503, {"error": "unavailable"})

        door = _server(handler)
        self.addCleanup(door.close)
        return door

    def _sign(self, auth: DeviceAuth) -> list[str]:
        shown: list[str] = []
        auth.sign_in_code(lambda code, url: shown.append(code), Cancel())
        return shown

    def _ask(self, seen: list[tuple[str, str | None, bytes]]) -> dict[str, Any]:
        asks = [row for row in seen if row[0] == "/api/cli/device"]
        self.assertEqual(len(asks), 1)
        self.assertIsNone(asks[0][1])
        body = json.loads(asks[0][2].decode())
        self.assertEqual(set(body), {"deviceSecretHash"})
        self.assertIsNotNone(re.fullmatch(r"[0-9a-f]{64}", body["deviceSecretHash"]))
        self.assertNotIn(KEY.encode(), asks[0][2])
        return body

    def test_the_hub_answer_is_enough(self) -> None:
        hub = self._door([(200, {"userCode": "12345678", "expires_in": 600}), (200, {"status": "approved", "key": KEY})])
        account = self._door([(500, {"error": "should not be asked"})])
        auth = DeviceAuth(self.home, account.url, hub_url=hub.url + "/mcp", hub_check=lambda: True)
        shown = self._sign(auth)
        self.assertEqual(auth.key(), KEY)
        self.assertEqual(account.seen, [])
        self.assertEqual(len(shown), 1)
        self.assertIsNotNone(re.fullmatch(r"\d{4} \d{4}", shown[0]))
        self._ask(hub.seen)
        polls = [row for row in hub.seen if row[0] == "/api/cli/device/poll"]
        self.assertEqual(len(polls), 1)
        poll = json.loads(polls[0][2].decode())
        self.assertEqual(set(poll), {"deviceSecret"})
        self.assertNotIn("deviceSecretHash", poll)

    def test_account_centre_answers_when_the_hub_is_closed(self) -> None:
        account = self._door([(200, {"userCode": "12345678", "expires_in": 600}), (200, {"status": "approved", "key": KEY})])
        auth = DeviceAuth(self.home, account.url, hub_url="http://127.0.0.1:1/mcp", hub_check=lambda: True)
        self._sign(auth)
        self.assertEqual(auth.key(), KEY)
        self._ask(account.seen)
        self.assertEqual([row[0] for row in account.seen], ["/api/cli/device", "/api/cli/device/poll"])

    def test_a_missing_hub_path_uses_account_centre(self) -> None:
        hub = self._door([(404, {"error": "missing"})])
        account = self._door([(200, {"userCode": "12345678", "expires_in": 600}), (200, {"status": "approved", "key": KEY})])
        auth = DeviceAuth(self.home, account.url, hub_url=hub.url + "/mcp", hub_check=lambda: True)
        self._sign(auth)
        self.assertEqual(auth.key(), KEY)
        self._ask(hub.seen)
        self._ask(account.seen)
        self.assertEqual([row[0] for row in hub.seen], ["/api/cli/device"])
        self.assertEqual([row[0] for row in account.seen], ["/api/cli/device", "/api/cli/device/poll"])

    def test_both_closed_still_names_account_centre(self) -> None:
        closed = _refused_port()
        auth = DeviceAuth(
            self.home, f"http://127.0.0.1:{closed}", hub_url=f"http://127.0.0.1:{closed}/mcp", hub_check=lambda: True,
        )
        with self.assertRaises(BrainError) as caught:
            auth.sign_in_code(lambda code, url: None, Cancel())
        self.assertIn("Connection refused or blocked.", caught.exception.message)
        self.assertIn("Could not reach Account Centre.", caught.exception.message)
        self.assertNotIn(KEY, caught.exception.message)

    def test_a_hub_that_stops_answering_checks_account_centre(self) -> None:
        hub = self._door([(200, {"userCode": "12345678", "expires_in": 600}), (503, {"error": "unavailable"})])
        account = self._door([(200, {"status": "approved", "key": KEY})])
        auth = DeviceAuth(self.home, account.url, hub_url=hub.url + "/mcp", hub_check=lambda: True)
        self._sign(auth)
        self.assertEqual(auth.key(), KEY)
        self.assertEqual([row[0] for row in hub.seen], ["/api/cli/device", "/api/cli/device/poll"])
        self.assertEqual([row[0] for row in account.seen], ["/api/cli/device/poll"])
        poll = json.loads(account.seen[0][2].decode())
        self.assertEqual(set(poll), {"deviceSecret"})
        self.assertNotIn(KEY, poll["deviceSecret"])

    def test_legacy_program_uses_the_hub_when_it_answers(self) -> None:
        import runpy

        hub = self._door([(200, {"userCode": "12345678", "expires_in": 600}), (200, {"status": "approved", "key": KEY})])
        account = self._door([(500, {"error": "should not be asked"})])
        names = ("BRAIN_HOME", "BRAIN_HUB", "BRAIN_ACCOUNT_ORIGIN")
        saved = {name: os.environ.get(name) for name in names}
        os.environ["BRAIN_HOME"] = str(self.home)
        os.environ["BRAIN_HUB"] = hub.url + "/mcp"
        os.environ["BRAIN_ACCOUNT_ORIGIN"] = account.url
        try:
            program = runpy.run_path(str(Path(__file__).resolve().parent.parent / "brain"), run_name="brain_either")
            shown: list[str] = []
            text = program["code_sign_in"](shown.append)
        finally:
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
        self.assertEqual(text, "")
        self.assertEqual(account.seen, [])
        self.assertEqual(len(shown), 1)
        self._ask(hub.seen)
        record = json.loads((self.home / "cli-device.json").read_text(encoding="utf-8"))
        self.assertEqual(record.get("key"), KEY)

    def test_an_untrusted_hub_certificate_uses_account_centre(self) -> None:
        directory = Path(tempfile.mkdtemp())
        cert = directory / "hub.pem"
        key = directory / "hub.key"
        made = subprocess.run(
            [
                "openssl", "req", "-x509", "-newkey", "rsa:2048", "-keyout", str(key), "-out", str(cert),
                "-days", "1", "-nodes", "-subj", "/CN=127.0.0.1",
                "-addext", "subjectAltName=IP:127.0.0.1",
            ],
            capture_output=True,
        )
        if made.returncode != 0:
            self.skipTest("openssl could not make a certificate")
        account = self._door([(200, {"userCode": "12345678", "expires_in": 600}), (200, {"status": "approved", "key": KEY})])
        hub = _tls_door(str(cert), str(key))
        self.addCleanup(hub.close)
        auth = DeviceAuth(self.home, account.url, hub_url=hub.url + "/mcp", hub_check=lambda: True)
        self._sign(auth)
        self.assertEqual(auth.key(), KEY)
        self._ask(account.seen)
        self.assertEqual(hub.requests, 0)


def _refused_port() -> int:
    """An unbound 127.0.0.1 port. A bound socket that never listens times out on macOS."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


def _serve(server: ThreadingHTTPServer) -> None:
    try:
        server.serve_forever()
    except OSError:
        return


class _Box:
    def __init__(self, handler: Any) -> None:
        self.handler = handler
        self.seen: list[tuple[str, str | None, bytes]] = []
        box = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                return

            def do_GET(self) -> None:
                self.do_POST()

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                box.seen.append((self.path, self.headers.get("Authorization"), body))
                code, payload = box.handler(self.path, body)
                raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(code)
                if code == 302:
                    self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/stolen")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = _Door(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=_serve, args=(self.server,), daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def _server(handler: Any) -> _Box:
    return _Box(handler)


class _TlsDoor:
    def __init__(self, cert: str, key: str) -> None:
        self.requests = 0
        box = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                box.requests += 1
                if self.path.endswith("/poll"):
                    payload = {"status": "approved", "key": KEY}
                else:
                    payload = {"userCode": "12345678", "expires_in": 600}
                raw = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = _Door(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        self.url = f"https://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=_serve, args=(self.server,), daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def _tls_door(cert: str, key: str) -> _TlsDoor:
    return _TlsDoor(cert, key)


if __name__ == "__main__":
    unittest.main()
