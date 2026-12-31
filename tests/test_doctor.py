"""Lane 26. Doctor, debug lines and crash reports, against the fakes."""

from __future__ import annotations

import io
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain_cli import crash, debug  # noqa: E402
from brain_cli.commands import doctor  # noqa: E402
from brain_cli.contracts import BrainError, TextEvent  # noqa: E402
from brain_cli.crash import MARKER, RESTORE  # noqa: E402
from brain_cli.testing import FakeAuth, FakeConsole, fake_context  # noqa: E402

KEY = "dcli_" + ("B" * 43)
PROMPT = "UNIQUEPROMPT9 please summarise the notes"
FILENAME = "planted-notes.md"
FIXED = datetime(2026, 12, 31, tzinfo=timezone.utc)


class QuietAuth(FakeAuth):
    """state() only. Reading the key is a failure."""

    def key(self) -> str:
        raise AssertionError("the key was read")

    def state(self, check: bool = False) -> str:
        if check:
            raise AssertionError("the key check used the network")
        return "signed_in" if self.signed_in else "signed_out"


def ok_probes() -> dict[str, doctor.Probe]:
    return {name: (lambda: True) for name in ("network", "account", "hub")}


class Doctor(unittest.TestCase):
    def setUp(self) -> None:
        crash.clear()
        self._probes = doctor.probes_for
        doctor.probes_for = lambda context: ok_probes()
        self._sys_hook = sys.excepthook
        self._thread_hook = threading.excepthook

    def tearDown(self) -> None:
        doctor.probes_for = self._probes
        sys.excepthook = self._sys_hook
        threading.excepthook = self._thread_hook
        crash.clear()

    def world(self, home: Path | None = None) -> tuple[Path, Path, object]:
        if home is None:
            home = Path(tempfile.mkdtemp())
            self.addCleanup(shutil.rmtree, home, True)
        home.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            home.chmod(0o700)
        program = home / "bin" / "brain"
        program.parent.mkdir(exist_ok=True)
        program.write_text("", encoding="utf-8")
        context = fake_context(home=home, tty=True)
        context.version = "0.3.1"
        context.auth = QuietAuth()
        context.console = FakeConsole(tty=True)
        holder = {
            "python": (3, 11, 9),
            "program": program,
            "path": [str(program.parent)],
            "clock": FIXED,
            "tty": True,
            "term": "xterm-256color",
            "no_color": False,
            "broken": {},
            "auth_state": "signed_in",
            "probes": ok_probes(),
            "timeout": 0.2,
        }
        context.holder = holder  # type: ignore[attr-defined]
        return home, program, context

    def lines(self, context: object) -> dict[str, str]:
        holder = context.holder  # type: ignore[attr-defined]
        checks = doctor.collect(
            context,  # type: ignore[arg-type]
            probes=holder["probes"],
            python=holder["python"],
            program=holder["program"],
            path=holder["path"],
            clock=holder["clock"],
            tty=holder["tty"],
            term=holder["term"],
            no_color=holder["no_color"],
            broken=holder["broken"],
            auth_state=holder["auth_state"],
            timeout=holder["timeout"],
        )
        return {check.name: check.line() for check in checks}

    def test_command_is_findable(self) -> None:
        self.assertEqual(doctor.COMMAND.name, "doctor")
        self.assertEqual(doctor.COMMAND.help, "what is wrong and how to fix it")
        self.assertIs(doctor.COMMAND.run, doctor.run)

    def test_each_check_breaks_one_line_and_the_fix_repairs_it(self) -> None:
        cases = self._cases()
        if os.name != "nt":
            cases.append(self._home_rights_case())
        seen = [name for name, *_rest in cases]
        self.assertIn("python", seen)
        self.assertIn("clock", seen)
        for name, break_, repair, fix in cases:
            _home, _program, context = self.world()
            before = self.lines(context)
            break_(context)
            broken = self.lines(context)
            changed = [key for key in before if before[key] != broken[key]]
            self.assertEqual(changed, [name], f"{name}: {changed} {broken.get(name)}")
            self.assertIn(fix, broken[name])
            self.assertNotIn(KEY, broken[name])
            repair(context)
            self.assertEqual(self.lines(context), before, name)

    def _cases(self) -> list:
        def fix_home(context: object) -> None:
            doctor.apply_fixes(context.home, context.console)  # type: ignore[attr-defined]

        return [
            ("python", lambda c: c.holder.update(python=(3, 10, 4)),
             lambda c: c.holder.update(python=(3, 11, 9)), "Install Python 3.11 or newer."),
            ("version", lambda c: setattr(c, "version", ""),
             lambda c: setattr(c, "version", "0.3.1"), "Reinstall brain."),
            ("program", lambda c: c.holder.update(program=c.home / "bin" / "gone"),
             lambda c: c.holder.update(program=c.home / "bin" / "brain"), "Reinstall brain."),
            ("path", lambda c: c.holder.update(path=["/no/such/bin"]),
             lambda c: c.holder.update(path=[str(c.home / "bin")]), "is not on PATH."),
            ("home", lambda c: setattr(c, "home", c.home / "absent"),
             fix_home, "brain doctor --fix"),
            ("settings", self._break_settings, self._repair_settings, "brain config"),
            ("plugins", lambda c: c.holder.update(broken={"commands.bad": KEY + PROMPT}),
             lambda c: c.holder.update(broken={}), "Reinstall brain."),
            ("terminal", self._break_terminal, fix_home, "brain doctor --fix"),
            ("colours", lambda c: c.holder.update(no_color=True),
             lambda c: c.holder.update(no_color=False), "Unset NO_COLOR."),
            ("network", lambda c: c.holder.update(probes=self._down("network")),
             lambda c: c.holder.update(probes=ok_probes()), "Check your connection."),
            ("account", lambda c: c.holder.update(probes=self._down("account")),
             lambda c: c.holder.update(probes=ok_probes()), "brain status"),
            ("hub", lambda c: c.holder.update(probes=self._down("hub")),
             lambda c: c.holder.update(probes=ok_probes()), "Could not reach the hub."),
            ("key", lambda c: c.holder.update(auth_state="signed_out"),
             lambda c: c.holder.update(auth_state="signed_in"), "brain login"),
            ("threads", self._break_thread, fix_home, "brain doctor --fix"),
            ("index", self._break_index, fix_home, "brain doctor --fix"),
            ("clock", lambda c: c.holder.update(clock=datetime(2019, 6, 1, tzinfo=timezone.utc)),
             lambda c: c.holder.update(clock=FIXED), "Set the clock."),
        ]

    def _home_rights_case(self) -> tuple:
        def break_(context: object) -> None:
            context.home.chmod(0o755)  # type: ignore[attr-defined]

        def repair(context: object) -> None:
            doctor.apply_fixes(context.home, context.console)  # type: ignore[attr-defined]

        return ("home", break_, repair, "brain doctor --fix")

    def _break_settings(self, context: object) -> None:
        (context.home / "config.toml").write_text("=\n", encoding="utf-8")  # type: ignore[attr-defined]

    def _repair_settings(self, context: object) -> None:
        (context.home / "config.toml").write_text('theme = "dark"\n', encoding="utf-8")  # type: ignore[attr-defined]

    def _break_terminal(self, context: object) -> None:
        (context.home / MARKER).write_text("on", encoding="utf-8")  # type: ignore[attr-defined]

    def _break_thread(self, context: object) -> None:
        logs = context.home / "logs"  # type: ignore[attr-defined]
        logs.mkdir()
        (logs / "t001.jsonl").write_text('{"role":"you","text":"hi"}\nnot json\n', encoding="utf-8")

    def _break_index(self, context: object) -> None:
        logs = context.home / "logs"  # type: ignore[attr-defined]
        logs.mkdir()
        (logs / "t001.jsonl").write_text('{"role":"you","text":"hi"}\n', encoding="utf-8")
        (context.home / "index").write_text("missing\n", encoding="utf-8")  # type: ignore[attr-defined]

    def _down(self, name: str) -> dict[str, doctor.Probe]:
        probes = ok_probes()
        probes[name] = lambda: False
        return probes

    def test_warnings_do_not_fail_and_json_lists_every_check(self) -> None:
        _home, _program, context = self.world()
        context.holder["no_color"] = True  # type: ignore[attr-defined]
        checks = doctor.collect(
            context, probes=ok_probes(), python=(3, 11, 9), program=context.holder["program"],  # type: ignore[attr-defined]
            path=context.holder["path"], clock=FIXED, tty=True, term="xterm-256color",  # type: ignore[attr-defined]
            no_color=True, broken={}, auth_state="signed_in", timeout=0.2,
        )
        self.assertEqual(doctor.exit_code(checks), 0)
        context.holder["auth_state"] = "signed_out"  # type: ignore[attr-defined]
        failed = doctor.collect(
            context, probes=ok_probes(), python=(3, 11, 9), program=context.holder["program"],  # type: ignore[attr-defined]
            path=context.holder["path"], clock=FIXED, tty=True, term="xterm-256color",  # type: ignore[attr-defined]
            no_color=False, broken={}, auth_state="signed_out", timeout=0.2,
        )
        self.assertEqual(doctor.exit_code(failed), 1)
        payload = doctor._json(failed)
        self.assertFalse(payload["ok"])
        self.assertEqual(
            [item["name"] for item in payload["checks"]],
            [check.name for check in failed],
        )

    def test_fix_never_removes_a_thread_or_a_good_index(self) -> None:
        home, _program, context = self.world()
        logs = home / "logs"
        logs.mkdir()
        thread = logs / "t001.jsonl"
        thread.write_text("not json at all\n", encoding="utf-8")
        (home / "index").write_text("missing\n", encoding="utf-8")
        doctor.apply_fixes(home, context.console)  # type: ignore[attr-defined]
        self.assertTrue(thread.is_file())
        self.assertEqual(thread.read_text(encoding="utf-8"), "")
        self.assertFalse((home / "index").exists())
        thread.write_text('{"role":"you","text":"hi"}\n', encoding="utf-8")
        (home / "index").write_text("t001\n", encoding="utf-8")
        doctor.apply_fixes(home, context.console)  # type: ignore[attr-defined]
        self.assertEqual((home / "index").read_text(encoding="utf-8"), "t001\n")
        self.assertIn("hi", thread.read_text(encoding="utf-8"))

    def test_fix_repairs_key_rights(self) -> None:
        if os.name == "nt":
            self.skipTest("file modes are not meaningful on Windows")
        home, _program, context = self.world()
        key = home / "cli-device.json"
        key.write_text("{}\n", encoding="utf-8")
        key.chmod(0o600)
        before = self.lines(context)
        key.chmod(0o644)
        broken = self.lines(context)
        changed = [name for name in before if before[name] != broken[name]]
        self.assertEqual(changed, ["key"])
        self.assertIn("readable by others", broken["key"])
        doctor.apply_fixes(home, context.console)  # type: ignore[attr-defined]
        self.assertEqual(key.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.lines(context), before)

    def test_run_json_and_debug_hide_the_key(self) -> None:
        _home, _program, context = self.world()
        context.settings.set("hub.url", f"https://{KEY}@hub.example/mcp")  # type: ignore[attr-defined]
        context.settings.set("account.url", "http://127.0.0.1:9")  # type: ignore[attr-defined]
        code = doctor.run(SimpleNamespace(fix=False, json=True, debug=True), context)  # type: ignore[arg-type]
        payload = json.loads(context.console.stdout)  # type: ignore[attr-defined]
        self.assertIn("checks", payload)
        self.assertEqual(code, 0 if payload["ok"] else 1)
        blob = context.console.stdout + context.console.stderr  # type: ignore[attr-defined]
        self.assertNotIn(KEY, blob)
        self.assertNotIn("dcli_", blob)
        self.assertIn("sent doctor", context.console.stderr)  # type: ignore[attr-defined]

    def test_a_closed_port_is_not_reachable(self) -> None:
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        self.assertFalse(doctor.tcp_probe(f"http://127.0.0.1:{port}", timeout=1)())

    def test_no_network_finishes_within_ten_seconds(self) -> None:
        _home, _program, context = self.world()
        gate = threading.Event()

        def hang() -> bool:
            gate.wait(30)
            return True

        probes = {name: hang for name in ("network", "account", "hub")}
        started = __import__("time").monotonic()
        try:
            checks = doctor.collect(
                context, probes=probes, python=(3, 11, 9), program=context.holder["program"],  # type: ignore[attr-defined]
                path=context.holder["path"], clock=FIXED, tty=True, term="xterm-256color",  # type: ignore[attr-defined]
                no_color=False, broken={}, auth_state="signed_in", timeout=doctor.PROBE_TIMEOUT,
            )
        finally:
            gate.set()
        elapsed = __import__("time").monotonic() - started
        self.assertLess(elapsed, 10, elapsed)
        self.assertLessEqual(doctor.PROBE_TIMEOUT, 3)
        by_name = {check.name: check for check in checks}
        for name in ("network", "account", "hub"):
            self.assertEqual(by_name[name].state, "fail", name)
            self.assertIn("Fix:", by_name[name].line())

    def test_secrets_never_reach_debug_or_a_report(self) -> None:
        home, _program, context = self.world()
        url = f"https://{KEY}:{KEY}@hub.example/mcp/{FILENAME}?q={PROMPT}&key={KEY}#{FILENAME}"
        sink: list[str] = []
        line = debug.log(
            url, PROMPT, 0.25, FILENAME, write=sink.append, prompt=PROMPT, answer=PROMPT, key=KEY,
            path=FILENAME, file=FILENAME, text=PROMPT,
        )
        self.assertIn("sent https://hub.example", line)
        self.assertIn("size=0", line)
        self.assertIn("time=0.250s", line)
        self.assertNotIn("code=", line)
        self._absent(line)
        self._absent("".join(sink))
        useful = debug.log(url, len(PROMPT), 1.5, 204)
        self.assertIn("code=204", useful)
        self.assertIn("size=", useful)
        self._absent(useful)

        crash.event(TextEvent(PROMPT))
        crash.event(PROMPT)
        crash.event(FILENAME)
        crash.event(KEY)
        (home / MARKER).write_text(KEY, encoding="utf-8")
        caught = self._raise()
        report = crash.handle(
            caught, home=home, version=f"0.3.1 {KEY} {PROMPT} {FILENAME}", console=context.console,  # type: ignore[attr-defined]
            where=FILENAME, terminal={"TERM": FILENAME, "COLUMNS": PROMPT, "LINES": KEY}, write=sink.append,
        )
        body = report.read_text(encoding="utf-8")
        self._absent(body)
        self._absent(context.console.stderr)  # type: ignore[attr-defined]
        self.assertIn("error: RuntimeError", body)
        self.assertIn("version: unknown", body)
        self.assertIn("terminal: unknown", body)
        self.assertIn("\ntext\n", body)
        self.assertNotIn("Traceback", body)
        self.assertNotIn("test_doctor.py", body)
        self.assertIn("Something went wrong", context.console.stderr)  # type: ignore[attr-defined]
        self.assertIn(RESTORE, "".join(sink))
        self.assertFalse((home / MARKER).exists())
        if os.name != "nt":
            self.assertEqual(report.stat().st_mode & 0o777, 0o600)

    def test_crash_in_command_screen_turn_and_plugin(self) -> None:
        self._crash_command()
        self._crash_screen()
        self._crash_turn()
        self._crash_plugin()

    def _crash_command(self) -> None:
        home, _program, context = self.world()
        sink: list[str] = []
        (home / MARKER).write_text("on", encoding="utf-8")
        crash.install(home, "0.3.1", context.console, write=sink.append)  # type: ignore[attr-defined]
        buf = io.StringIO()
        with redirect_stderr(buf):
            try:
                raise RuntimeError(f"{KEY} {PROMPT} {FILENAME}")
            except RuntimeError:
                kind, value, tb = sys.exc_info()
                sys.excepthook(kind, value, tb)  # type: ignore[arg-type]
        self._one_report(home, context.console, sink, buf.getvalue(), "command")  # type: ignore[arg-type]

    def _crash_screen(self) -> None:
        home, _program, context = self.world()
        sink: list[str] = []
        (home / MARKER).write_text("on", encoding="utf-8")

        def draw() -> None:
            raise RuntimeError(PROMPT)

        crash.wrap(draw, home=home, version="0.3.1", console=context.console, where="screen", write=sink.append)()  # type: ignore[attr-defined]
        self._one_report(home, context.console, sink, "", "screen")  # type: ignore[arg-type]

    def _crash_turn(self) -> None:
        home, _program, context = self.world()
        sink: list[str] = []
        (home / MARKER).write_text("on", encoding="utf-8")
        crash.install(home, "0.3.1", context.console, write=sink.append)  # type: ignore[attr-defined]
        buf = io.StringIO()

        def turn() -> None:
            raise RuntimeError(f"{FILENAME} {KEY}")

        with redirect_stderr(buf):
            thread = threading.Thread(target=turn)
            thread.start()
            thread.join(5)
        self.assertFalse(thread.is_alive())
        self._one_report(home, context.console, sink, buf.getvalue(), "turn")  # type: ignore[arg-type]

    def _crash_plugin(self) -> None:
        home, _program, context = self.world()
        sink: list[str] = []
        (home / MARKER).write_text("on", encoding="utf-8")

        def load() -> None:
            raise ImportError(f"{KEY} {FILENAME}")

        found = crash.load("commands.bad", load, home=home, version="0.3.1", console=context.console, write=sink.append)  # type: ignore[attr-defined]
        self.assertIsNone(found)
        self.assertEqual(crash.failures(), {"commands.bad": "ImportError"})
        self._one_report(home, context.console, sink, "", "plugin")  # type: ignore[arg-type]
        listed = doctor.collect(
            context, probes=ok_probes(), python=(3, 11, 9), program=context.holder["program"],  # type: ignore[attr-defined]
            path=context.holder["path"], clock=FIXED, tty=True, term="xterm-256color", no_color=False,
            broken=None, auth_state="signed_in", timeout=0.2,
        )
        plugins = next(check for check in listed if check.name == "plugins")
        self.assertIn("commands.bad", plugins.line())
        self.assertNotIn(KEY, plugins.line())

    def test_a_brain_error_is_not_a_crash(self) -> None:
        home, _program, context = self.world()
        sink: list[str] = []

        def bad() -> None:
            raise BrainError("usage", "No such thread.", "brain threads")

        with self.assertRaises(BrainError):
            crash.wrap(bad, home=home, version="0.3.1", console=context.console, write=sink.append)()  # type: ignore[attr-defined]
        self.assertEqual(list((home / "reports").glob("*.txt")), [])
        self.assertEqual(sink, [])
        crash.install(home, "0.3.1", context.console, write=sink.append)  # type: ignore[attr-defined]
        try:
            raise BrainError("usage", "No such thread.", "brain threads")
        except BrainError:
            kind, value, tb = sys.exc_info()
            sys.excepthook(kind, value, tb)  # type: ignore[arg-type]
        self.assertEqual(list((home / "reports").glob("*.txt")), [])
        self.assertIn("No such thread.", context.console.stderr)  # type: ignore[attr-defined]
        self.assertNotIn("Traceback", context.console.stderr)  # type: ignore[attr-defined]
        sys.excepthook(KeyboardInterrupt, KeyboardInterrupt(), None)
        self.assertNotIn("Traceback", context.console.stderr)  # type: ignore[attr-defined]

    def test_report_keeps_the_last_50_events_and_10_files(self) -> None:
        home, _program, _context = self.world()
        for count in range(60):
            crash.event("text" if count < 40 else "step")
        first = crash.write_report(RuntimeError("x"), home=home, version="0.3.1")
        events = first.read_text(encoding="utf-8").split("events:\n", 1)[1].strip().splitlines()
        self.assertEqual(events.count("text"), 30)
        self.assertEqual(events.count("step"), 20)
        for _ in range(12):
            crash.write_report(RuntimeError("x"), home=home, version="0.3.1")
        kept = list((home / "reports").glob("*.txt"))
        self.assertEqual(len(kept), 10)
        self.assertNotIn(first, kept)

    def test_loader_failures_are_named_when_the_loader_exists(self) -> None:
        home, program, context = self.world()
        del home, program
        import types

        loader = types.ModuleType("brain_cli.loader")
        loader.broken = lambda: {"commands.fake": f"{KEY} {FILENAME}"}  # type: ignore[attr-defined]
        old = sys.modules.get("brain_cli.loader")
        sys.modules["brain_cli.loader"] = loader
        try:
            checks = doctor.collect(
                context, probes=ok_probes(), python=(3, 11, 9), program=context.holder["program"],  # type: ignore[attr-defined]
                path=context.holder["path"], clock=FIXED, tty=True, term="xterm-256color", no_color=False,
                broken=None, auth_state="signed_in", timeout=0.2,
            )
        finally:
            if old is None:
                sys.modules.pop("brain_cli.loader", None)
            else:
                sys.modules["brain_cli.loader"] = old
        plugins = next(check for check in checks if check.name == "plugins")
        self.assertIn("commands.fake", plugins.line())
        self.assertNotIn(KEY, plugins.line())
        self.assertNotIn(FILENAME, plugins.line())

    def test_dumb_terminal_and_no_tty(self) -> None:
        _home, _program, context = self.world()
        context.holder["term"] = "dumb"  # type: ignore[attr-defined]
        self.assertIn("brain chat", self.lines(context)["terminal"])
        context.holder["term"] = "xterm-256color"  # type: ignore[attr-defined]
        context.holder["tty"] = False  # type: ignore[attr-defined]
        line = self.lines(context)["terminal"]
        self.assertTrue(line.startswith("warn terminal"), line)
        self.assertIn("brain chat", line)

    def _raise(self) -> RuntimeError:
        try:
            raise RuntimeError(f"{KEY} {PROMPT} {FILENAME}")
        except RuntimeError as exc:
            return exc

    def _absent(self, text: str) -> None:
        self.assertNotIn(KEY, text)
        self.assertNotIn("dcli_", text)
        self.assertNotIn(PROMPT, text)
        self.assertNotIn(FILENAME, text)

    def _one_report(self, home: Path, console: FakeConsole, sink: list[str], err: str, where: str) -> None:
        reports = list((home / "reports").glob("*.txt"))
        self.assertEqual(len(reports), 1, where)
        body = reports[0].read_text(encoding="utf-8")
        self.assertIn(f"where: {where}", body)
        self.assertNotIn("Traceback", body)
        self.assertNotIn("Traceback", console.stderr)
        self.assertNotIn("Traceback", err)
        self.assertEqual(console.stderr.count("Something went wrong"), 1)
        self.assertIn(str(reports[0]), console.stderr)
        self.assertIn(RESTORE, "".join(sink))
        self.assertFalse((home / MARKER).exists())
        self._absent(body)
        self._absent(console.stderr)
        self.assertIn("python:", body)
        self.assertIn("system:", body)


if __name__ == "__main__":
    unittest.main()
