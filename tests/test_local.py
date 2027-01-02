"""Proofs for lane 16: clipboard, editor, bell, browser and the person's own command."""

from __future__ import annotations

import ast
import base64
import os
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain_cli.contracts import BrainError, Cancel, Key  # noqa: E402
from brain_cli.local import _place, browser, clipboard, editor, notify, shell  # noqa: E402
from brain_cli.testing import FakeTerminal  # noqa: E402

EXACT = "hello"
WIDE = "hello 日\n"
MILLION = "日" + ("m" * 999_999)


def plant(directory: Path, name: str, body: str) -> Path:
    """A fake tool. On Windows it is a .cmd that runs the same Python."""
    directory.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        helper = directory / f"_{name}.py"
        helper.write_text(body, encoding="utf-8")
        command = directory / f"{name}.cmd"
        command.write_text(
            f'@echo off\r\n"{sys.executable}" "{helper}" %*\r\nexit /b %ERRORLEVEL%\r\n',
            encoding="utf-8",
        )
        return command
    command = directory / name
    command.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    command.chmod(0o755)
    return command


def environment(directory: Path, **extra: str) -> dict[str, str]:
    """A small environment. The real one is not copied, so a test cannot open a real browser."""
    env = {
        "PATH": str(directory),
        "HOME": str(directory),
        "TMPDIR": str(directory),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    if os.name == "nt":
        env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", r"C:\Windows")
        env["COMSPEC"] = os.environ.get("COMSPEC", "cmd.exe")
        env["PATHEXT"] = os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD")
    env.update(extra)
    return env


def osc_text(raw: str) -> str:
    start = raw.index("]52;c;") + len("]52;c;")
    end = raw.index("\x07", start)
    return base64.b64decode(raw[start:end]).decode("utf-8")


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    if not Path("/proc").is_dir():
        # macOS has no procfs. kill(pid, 0) already succeeded. A zombie still
        # accepts that signal; ps state Z means it has exited.
        return _ps_not_zombie(pid)
    stat = Path(f"/proc/{pid}/stat")
    try:
        text = stat.read_text(encoding="utf-8")
    except FileNotFoundError:
        # Reaped between the signal check and this read.
        return False
    except ProcessLookupError:
        return False
    fields = text.rsplit(")", 1)[-1].split()
    if fields and fields[0] == "Z":
        return False
    return True


def _ps_not_zombie(pid: int) -> bool:
    try:
        done = subprocess.run(
            ["ps", "-p", str(pid), "-o", "state="],
            capture_output=True, text=True, timeout=2, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return True
    state = done.stdout.strip()
    if not state:
        return False
    return not state.startswith("Z")


STDIN_TOOL = """import os, sys
from pathlib import Path
Path(os.environ["RECORD"]).write_bytes(sys.stdin.buffer.read())
"""

URL_TOOL = """import os, sys
from pathlib import Path
name = os.environ.get("BRAIN_URL_FILE") or ""
text = Path(name).read_text(encoding="utf-8") if name else sys.argv[-1]
Path(os.environ["RECORD"]).write_text(text, encoding="utf-8")
"""

EDITOR_KEEP = """import os, sys
from pathlib import Path
path = Path(sys.argv[-1])
text = path.read_text(encoding="utf-8")
stay = "--stay" if "--stay" in sys.argv else ""
Path(os.environ["RECORD"]).write_text(
    f"{oct(path.stat().st_mode & 0o777)}\\n{path}\\n{stay}\\n{text}", encoding="utf-8")
path.write_text(text, encoding="utf-8")
"""

EDITOR_FAIL = """import sys
from pathlib import Path
Path(sys.argv[-1]).write_text("CHANGED", encoding="utf-8")
sys.exit(1)
"""

SHELL_RECORD = """import os, sys
from pathlib import Path
if len(sys.argv) > 2 and sys.argv[1] in ("-c", "/c"):
    command = sys.argv[2]
elif len(sys.argv) > 1:
    command = Path(sys.argv[1]).read_text(encoding="utf-8")
else:
    command = ""
Path(os.environ["RECORD"]).write_text(command, encoding="utf-8")
sys.stdout.write("ok")
"""

IGNORE = """import os, signal, sys, time
from pathlib import Path
for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
    signal.signal(number, signal.SIG_IGN)
parent, child = Path(sys.argv[1]), Path(sys.argv[2])
pid = os.fork()
if pid == 0:
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, signal.SIG_IGN)
    child.write_text(str(os.getpid()))
    time.sleep(120)
    os._exit(0)
parent.write_text(str(os.getpid()))
time.sleep(120)
"""


class LocalTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.record = self.tmp / "record"
        self.env = environment(self.bin, RECORD=str(self.record), TMPDIR=str(self.tmp))

    def tearDown(self) -> None:
        if os.name != "posix":
            return
        for path in self.tmp.glob("*.pid"):
            try:
                os.kill(int(path.read_text(encoding="utf-8")), signal.SIGKILL)
            except (OSError, ValueError):
                pass


class Clipboard(LocalTest):
    def copy(self, text: str, **extra: str) -> tuple[str, FakeTerminal]:
        term = FakeTerminal()
        used = clipboard.copy(text, term, env=environment(self.bin, RECORD=str(self.record), **extra))
        return used, term

    def plant(self, name: str, body: str = STDIN_TOOL) -> None:
        plant(self.bin, name, body)

    def test_each_tool_gets_the_exact_text(self) -> None:
        cases = {
            "pbcopy": {},
            "wl-copy": {"WAYLAND_DISPLAY": "wayland-0"},
            "xclip": {"DISPLAY": ":1"},
            "clip.exe": {},
        }
        for name, extra in cases.items():
            with self.subTest(name=name):
                for child in self.bin.iterdir():
                    child.unlink()
                self.record.unlink(missing_ok=True)
                self.plant(name)
                used, term = self.copy(EXACT, PATH=str(self.bin), **extra)
                self.assertEqual(used, name)
                self.assertEqual(term.raw, [])
                raw = self.record.read_bytes()
                if name == "clip.exe":
                    self.assertEqual(raw[:2], b"\xff\xfe")
                    self.assertEqual(raw[2:].decode("utf-16le"), EXACT)
                else:
                    self.assertEqual(raw.decode("utf-8"), EXACT)

    def test_wide_text_and_a_megabyte(self) -> None:
        self.plant("wl-copy")
        for text in (WIDE, MILLION):
            self.record.unlink(missing_ok=True)
            used, _term = self.copy(text, WAYLAND_DISPLAY="wayland-0")
            self.assertEqual(used, "wl-copy")
            self.assertEqual(self.record.read_bytes().decode("utf-8"), text)

    def test_wayland_beats_xclip_and_wsl_uses_clip(self) -> None:
        self.plant("wl-copy")
        self.plant("xclip")
        used, _term = self.copy(EXACT, WAYLAND_DISPLAY="wayland-0", DISPLAY=":1")
        self.assertEqual(used, "wl-copy")
        self.record.unlink()
        self.plant("clip.exe")
        used, _term = self.copy(EXACT, WSL_DISTRO_NAME="Debian", WAYLAND_DISPLAY="wayland-0")
        self.assertEqual(used, "clip.exe")
        self.assertTrue(self.record.read_bytes().startswith(b"\xff\xfe"))

    def test_no_tool_over_ssh_and_inside_tmux_or_screen(self) -> None:
        empty = self.tmp / "nowhere"
        empty.mkdir()
        used, term = self.copy(WIDE, PATH=str(empty))
        self.assertEqual(used, "osc52")
        self.assertEqual(osc_text(term.raw[0]), WIDE)
        self.assertFalse(term.raw[0].startswith("\x1bP"))

        self.plant("wl-copy")
        used, term = self.copy(EXACT, SSH_CONNECTION="1 2 3 4", WAYLAND_DISPLAY="wayland-0")
        self.assertEqual(used, "osc52")
        self.assertFalse(self.record.exists())
        self.assertEqual(osc_text(term.raw[0]), EXACT)

        used, term = self.copy(MILLION, TMUX="1,1,1", PATH=str(empty))
        self.assertEqual(used, "osc52")
        self.assertTrue(term.raw[0].startswith("\x1bPtmux;\x1b\x1b]52;c;"))
        self.assertTrue(term.raw[0].endswith("\x07\x1b\\"))
        self.assertEqual(osc_text(term.raw[0]), MILLION)

        used, term = self.copy(EXACT, STY="123.pts", TERM="screen", PATH=str(empty))
        self.assertEqual(used, "osc52")
        self.assertTrue(term.raw[0].startswith("\x1bP\x1b]52;c;"))
        self.assertEqual(osc_text(term.raw[0]), EXACT)

    def test_a_failing_tool_is_not_what_we_claim(self) -> None:
        self.plant("wl-copy", "import sys\nsys.exit(1)\n")
        used, term = self.copy(EXACT, WAYLAND_DISPLAY="wayland-0")
        self.assertEqual(used, "osc52")
        self.assertEqual(osc_text(term.raw[0]), EXACT)

    def test_tmux_with_a_local_tool_uses_the_tool(self) -> None:
        self.plant("wl-copy")
        used, term = self.copy(EXACT, TMUX="1", WAYLAND_DISPLAY="wayland-0")
        self.assertEqual(used, "wl-copy")
        self.assertEqual(term.raw, [])


class Editor(LocalTest):
    def test_exact_wide_and_a_megabyte_round_trip(self) -> None:
        plant(self.bin, "ed", EDITOR_KEEP)
        for text in (EXACT, WIDE, MILLION):
            self.record.unlink(missing_ok=True)
            edited = editor.edit(text, env=dict(self.env, VISUAL=str(self.bin / ("ed.cmd" if os.name == "nt" else "ed"))))
            self.assertEqual(edited, text)
            mode, path, stay, body = self.record.read_text(encoding="utf-8").split("\n", 3)
            self.assertTrue(path.endswith(".md"), path)
            self.assertFalse(Path(path).exists())
            self.assertEqual(body, text)
            if os.name == "posix":
                self.assertEqual(mode, "0o600")
            self.assertEqual(stay, "")

    def test_failure_and_a_missing_editor_keep_the_old_text(self) -> None:
        plant(self.bin, "ed", EDITOR_FAIL)
        name = "ed.cmd" if os.name == "nt" else "ed"
        self.assertEqual(editor.edit("original", env=dict(self.env, EDITOR=str(self.bin / name))), "original")
        missing = dict(self.env, EDITOR=str(self.tmp / "no-such-editor"), PATH="")
        self.assertEqual(editor.edit("original", env=missing), "original")

    def test_arguments_and_a_path_with_spaces(self) -> None:
        folder = self.tmp / "My Editor"
        folder.mkdir()
        script = plant(folder, "ed", EDITOR_KEEP)
        visual = f'"{script}" --stay'
        edited = editor.edit("draft", env=dict(self.env, VISUAL=visual, PATH=""))
        self.assertEqual(edited, "draft")
        _mode, path, stay, body = self.record.read_text(encoding="utf-8").split("\n", 3)
        self.assertEqual(stay, "--stay")
        self.assertTrue(path.endswith(".md"))
        self.assertEqual(body, "draft")

    def test_visual_wins_over_editor(self) -> None:
        plant(self.bin, "ed", EDITOR_KEEP)
        name = str(self.bin / ("ed.cmd" if os.name == "nt" else "ed"))
        env = dict(self.env, VISUAL=name, EDITOR=str(self.tmp / "missing"))
        self.assertEqual(editor.edit("kept", env=env), "kept")
        self.assertTrue(self.record.exists())

    def test_windows_quoting_keeps_backslashes(self) -> None:
        self.assertEqual(
            _place.split_windows('"C:\\Program Files\\ed.exe" --stay'),
            ["C:\\Program Files\\ed.exe", "--stay"],
        )

    def test_default_program(self) -> None:
        if os.name == "nt":
            self.assertEqual(editor.program({"PATH": ""}), ["notepad"])
        else:
            self.assertEqual(editor.program({"PATH": ""}), ["vi"])


class Notify(LocalTest):
    def ring(self, title: str, seconds: float = 21, **extra: str) -> tuple[str, FakeTerminal]:
        term = FakeTerminal()
        kind = notify.done(title, term, seconds, limit=20, focused=False, env=environment(self.bin, **extra))
        return kind, term

    def test_setting(self) -> None:
        setting = notify.SETTINGS[0]
        self.assertEqual((setting.key, setting.default, setting.kind), ("chat.notify", 20, "int"))
        self.assertFalse(setting.project)

    def test_osc9_osc777_and_a_bell(self) -> None:
        kind, term = self.ring("hello 日", TERM_PROGRAM="iTerm.app")
        self.assertEqual(kind, "osc9")
        self.assertEqual(term.raw, ["\x1b]9;hello 日\x07"])
        kind, term = self.ring("hello", VTE_VERSION="7600", TERM="xterm-256color")
        self.assertEqual(kind, "osc777")
        self.assertEqual(term.raw, ["\x1b]777;notify;hello;hello\x07"])
        kind, term = self.ring("hello", TERM="xterm-256color")
        self.assertEqual(kind, "bell")
        self.assertEqual(term.raw, ["\a"])

    def test_tmux_wraps_the_sequence(self) -> None:
        _kind, term = self.ring("hi", TMUX="1", TERM_PROGRAM="iTerm.app", TERM="tmux-256color")
        self.assertEqual(term.raw, ["\x1bPtmux;\x1b\x1b]9;hi\x07\x1b\\"])

    def test_quiet_when_it_was_fast_or_the_window_is_in_front(self) -> None:
        term = FakeTerminal()
        env = environment(self.bin, TERM_PROGRAM="iTerm.app")
        self.assertEqual(notify.done("hi", term, 20, limit=20, focused=False, env=env), "")
        self.assertEqual(notify.done("hi", term, 30, limit=0, focused=False, env=env), "")
        self.assertEqual(notify.done("hi", term, 30, limit=20, focused=True, env=env), "")
        self.assertEqual(term.raw, [])
        self.assertEqual(notify.done("hi", term, 30, limit=20, focused=None, env=env), "osc9")

    def test_a_title_cannot_send_its_own_codes(self) -> None:
        _kind, term = self.ring("hello\x1b]0;x\x07", TERM_PROGRAM="WezTerm")
        self.assertEqual(term.raw, ["\x1b]9;hello]0;x\x07"])

    def test_a_long_title(self) -> None:
        title = "n" * 1_000_000
        _kind, term = self.ring(title, WT_SESSION="1")
        self.assertEqual(term.raw[0], "\x1b]9;" + title + "\x07")


class Shell(LocalTest):
    def command(self, script: Path) -> str:
        if os.name == "nt":
            return f'"{sys.executable}" -u "{script}"'
        return f"{shlex.quote(sys.executable)} -u {shlex.quote(str(script))}"

    def start(self, typed: str, on_output, cancel: Cancel, **extra: str) -> threading.Thread:
        holder: dict[str, object] = {}

        def work() -> None:
            try:
                holder["code"] = shell.from_key(
                    Key("enter"), typed, self.tmp, on_output, cancel,
                    env=environment(self.bin, RECORD=str(self.record), **extra),
                )
            except BaseException as error:  # noqa: BLE001 - the thread must not hide a failure
                holder["error"] = error

        self.holder = holder
        thread = threading.Thread(target=work)
        thread.start()
        return thread

    def test_fake_shell_gets_exact_wide_and_a_megabyte(self) -> None:
        if os.name == "nt":
            self.skipTest("Windows limits a command line, so a 1 MB command cannot be passed exactly")
        fake = plant(self.bin, "sh", SHELL_RECORD)
        for text in (EXACT, WIDE, MILLION):
            self.record.unlink(missing_ok=True)
            code = shell.from_key(
                Key("enter"), "!" + text, self.tmp, lambda _chunk: None, Cancel(),
                env=environment(self.bin, RECORD=str(self.record), SHELL=str(fake)),
            )
            self.assertEqual(code, 0)
            self.assertEqual(self.record.read_text(encoding="utf-8"), text)

    def test_output_arrives_as_it_comes_and_the_ends_are_kept(self) -> None:
        pid_path = self.tmp / "live.pid"
        ready = self.tmp / "ready.py"
        ready.write_text(
            "import os, sys, time\n"
            "from pathlib import Path\n"
            f"Path({str(pid_path)!r}).write_text(str(os.getpid()))\n"
            "sys.stdout.write('ready\\n')\n"
            "sys.stdout.flush()\n"
            "time.sleep(30)\n",
            encoding="utf-8",
        )
        body = "H" + ("a" * (shell.HEAD + shell.TAIL + 10)) + "Z"
        huge = self.tmp / "huge.py"
        huge.write_text(f"import sys\nsys.stdout.write({body!r})\n", encoding="utf-8")
        self.assertEqual((shell.HEAD, shell.TAIL), (30_000, 30_000))

        parts: list[str] = []
        seen = threading.Event()

        def on_output(text: str) -> None:
            parts.append(text)
            if "ready" in "".join(parts):
                seen.set()

        cancel = Cancel()
        self.addCleanup(cancel.cancel)
        thread = self.start("!" + self.command(ready), on_output, cancel, SHELL="/bin/sh" if os.name != "nt" else "")
        self.assertTrue(seen.wait(5), "nothing arrived while the command was still running")
        self.assertTrue((self.tmp / "live.pid").exists())
        cancel.cancel()
        thread.join(5)
        self.assertFalse(thread.is_alive())

        parts.clear()
        code = shell.from_key(
            Key("enter"), "!" + self.command(huge), self.tmp, parts.append, Cancel(),
            env=environment(self.bin, SHELL="/bin/sh" if os.name != "nt" else os.environ.get("COMSPEC", "cmd.exe")),
        )
        self.assertEqual(code, 0)
        self.assertEqual("".join(parts), body[:shell.HEAD] + shell.CUT + body[-shell.TAIL:])

    def test_wide_and_binary_output(self) -> None:
        script = self.tmp / "out.py"
        script.write_text(
            "import sys\nsys.stdout.buffer.write('日'.encode() + b'\\xff')\n",
            encoding="utf-8",
        )
        parts: list[str] = []
        shell.from_key(
            Key("enter"), "!" + self.command(script), self.tmp, parts.append, Cancel(),
            env=environment(self.bin, SHELL="/bin/sh" if os.name != "nt" else os.environ.get("COMSPEC", "cmd.exe")),
        )
        self.assertEqual("".join(parts).encode("utf-8", "surrogateescape"), "日".encode() + b"\xff")

    def test_cancel_kills_children_that_ignore_ctrl_c(self) -> None:
        if os.name != "posix":
            self.skipTest("process groups and fork are POSIX")
        script = self.tmp / "ignore.py"
        script.write_text(IGNORE, encoding="utf-8")
        parent, child = self.tmp / "parent.pid", self.tmp / "child.pid"
        command = (
            f"{shlex.quote(sys.executable)} {shlex.quote(str(script))} "
            f"{shlex.quote(str(parent))} {shlex.quote(str(child))}"
        )
        cancel = Cancel()
        self.addCleanup(cancel.cancel)
        thread = self.start("!" + command, lambda _chunk: None, cancel, SHELL="/bin/sh")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not (parent.exists() and child.exists()):
            time.sleep(0.02)
        self.assertTrue(parent.exists() and child.exists(), "the command did not start")
        pids = [int(parent.read_text(encoding="utf-8")), int(child.read_text(encoding="utf-8"))]
        self.assertTrue(all(alive(pid) for pid in pids))
        started = time.monotonic()
        cancel.cancel()
        while time.monotonic() - started < 2 and any(alive(pid) for pid in pids):
            time.sleep(0.02)
        self.assertFalse(any(alive(pid) for pid in pids), "a child was still alive 2 seconds after cancel")
        thread.join(3)
        self.assertFalse(thread.is_alive())

    def test_only_enter_on_a_bang_line_starts_a_command(self) -> None:
        if os.name == "nt":
            self.skipTest("the fake shell is a POSIX program")
        fake = plant(self.bin, "sh", SHELL_RECORD)
        env = environment(self.bin, RECORD=str(self.record), SHELL=str(fake))
        for key, typed in (
            (Key("a"), "!echo hi"),
            (Key("enter", ctrl=True), "!echo hi"),
            (Key("enter"), "echo hi"),
            (Key("enter"), "!"),
            (Key("enter"), "!   "),
        ):
            self.assertIsNone(shell.from_key(key, typed, self.tmp, lambda _chunk: None, Cancel(), env=env))
            self.assertFalse(self.record.exists())
        code = shell.from_key(Key("enter"), "!echo hi", self.tmp, lambda _chunk: None, Cancel(), env=env)
        self.assertEqual(code, 0)
        self.assertEqual(self.record.read_text(encoding="utf-8"), "echo hi")

    def test_run_refuses_text_that_did_not_come_from_a_key(self) -> None:
        if os.name == "nt":
            self.skipTest("the fake shell is a POSIX program")
        fake = plant(self.bin, "sh", SHELL_RECORD)
        env = environment(self.bin, RECORD=str(self.record), SHELL=str(fake))
        with self.assertRaises(BrainError) as caught:
            shell.run("echo hi", self.tmp, lambda _chunk: None, Cancel(), env=env)
        self.assertEqual(caught.exception.code, "refused")
        self.assertFalse(self.record.exists())
        cancel = Cancel()
        cancel.cancel()
        self.assertEqual(
            shell.from_key(Key("enter"), "!echo hi", self.tmp, lambda _chunk: None, cancel, env=env),
            130,
        )
        self.assertFalse(self.record.exists())

    def test_no_other_module_can_call_the_shell(self) -> None:
        root = Path(__file__).resolve().parents[1] / "brain_cli"
        setters = []
        for path in root.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            if "_from_key.set" in text:
                setters.append(path.name)
            tree = ast.parse(text)
            run_calls = from_key_calls = shell_run = 0
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                if isinstance(func, ast.Name) and func.id == "run":
                    run_calls += 1
                if isinstance(func, ast.Name) and func.id == "from_key":
                    from_key_calls += 1
                if (
                    isinstance(func, ast.Attribute) and func.attr == "run"
                    and isinstance(func.value, ast.Name) and func.value.id == "shell"
                ):
                    shell_run += 1
            # suspend's parameter is also called run. Only shell.run and from_key are the command.
            if path.name == "shell.py":
                self.assertEqual(run_calls, 1)
            else:
                self.assertEqual(from_key_calls, 0, path)
            self.assertEqual(shell_run, 0, path)
        self.assertEqual(setters, ["shell.py"])


class Browser(LocalTest):
    def test_exact_wide_and_a_megabyte(self) -> None:
        plant(self.bin, "xdg-open", URL_TOOL)
        for url in ("https://example.test/a", "https://example.test/日", "https://example.test/" + ("a" * 80_000)):
            self.record.unlink(missing_ok=True)
            used = browser.open(url, env=self.env)
            self.assertEqual(used, "xdg-open")
            self.assertEqual(self.record.read_text(encoding="utf-8"), url)
        # Linux refuses one argument over 128 KB, so a 1 MB link cannot be what the browser receives.
        huge = "https://example.test/" + ("a" * 1_000_000)
        self.record.unlink(missing_ok=True)
        try:
            used = browser.open(huge, env=self.env)
        except BrainError as error:
            self.assertEqual(error.code, "usage")
            self.assertIn("too long", error.message)
            self.assertFalse(self.record.exists())
        else:
            self.assertEqual(used, "xdg-open")
            self.assertEqual(self.record.read_text(encoding="utf-8"), huge)

    def test_only_https(self) -> None:
        plant(self.bin, "xdg-open", URL_TOOL)
        for url in ("http://example.test", "javascript:alert(1)", "file:///etc/passwd", "https://", "https://example.test/\nhttps://evil.test"):
            with self.subTest(url=url):
                with self.assertRaises(BrainError) as caught:
                    browser.open(url, env=self.env)
                self.assertEqual(caught.exception.code, "usage")
                self.assertFalse(self.record.exists())

    def test_never_over_ssh_and_never_a_text_browser(self) -> None:
        plant(self.bin, "xdg-open", URL_TOOL)
        plant(self.bin, "lynx", URL_TOOL)
        with self.assertRaises(BrainError) as caught:
            browser.open("https://example.test", env=dict(self.env, SSH_TTY="/dev/pts/1"))
        self.assertEqual(caught.exception.code, "refused")
        self.assertFalse(self.record.exists())
        with self.assertRaises(BrainError) as caught:
            browser.open("https://example.test", env=dict(self.env, BROWSER="lynx"))
        self.assertEqual(caught.exception.code, "refused")
        self.assertFalse(self.record.exists())
        lynx_only = environment(self.tmp / "empty")
        plant(self.tmp / "empty", "lynx", URL_TOOL)
        with self.assertRaises(BrainError) as caught:
            browser.open("https://example.test", env=lynx_only)
        self.assertEqual(caught.exception.code, "config")
        self.assertFalse(self.record.exists())


if __name__ == "__main__":
    unittest.main()
