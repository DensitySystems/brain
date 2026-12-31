"""Drives the real screen in a pseudo terminal. Needs pyte, and pywinpty on Windows."""

import json
import os
import random
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import pyte

from hub import KEY, Hub

BRAIN = Path(__file__).resolve().parent.parent / "brain"
WINDOWS = os.name == "nt"
EDIT = "TOOL edit index.html\n<<<FILE>>>\n<h1>New</h1>\n<<<END>>>"


class Terminal:
    def __init__(self, args: list[str], env: dict, cwd: Path, rows: int = 30, cols: int = 100) -> None:
        self.screen = pyte.Screen(cols, rows)
        self.stream = pyte.ByteStream(self.screen)
        self.raw = b""
        self.lock = threading.Lock()
        argv = [sys.executable, str(BRAIN), *args]
        if WINDOWS:
            import winpty

            self.child = winpty.PtyProcess.spawn(argv, cwd=str(cwd), env=env, dimensions=(rows, cols))
        else:
            import pty

            pid, self.fd = pty.fork()
            if pid == 0:
                os.chdir(cwd)
                os.execvpe(argv[0], argv, env)
            self.pid = pid
            self.code = None
            self.resize(rows, cols)
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        while True:
            try:
                data = self.child.read(4096).encode() if WINDOWS else os.read(self.fd, 65536)
            except (OSError, EOFError):
                return
            if not data and not WINDOWS:
                return
            with self.lock:
                self.raw += data
                self.stream.feed(data)

    def resize(self, rows: int, cols: int) -> None:
        if WINDOWS:
            self.child.setwinsize(rows, cols)
        else:
            import fcntl
            import signal
            import struct
            import termios

            fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
            os.kill(self.pid, signal.SIGWINCH)
        with self.lock:
            self.screen.resize(rows, cols)

    def send(self, keys: str) -> None:
        if WINDOWS:
            self.child.write(keys)
        else:
            os.write(self.fd, keys.encode())

    def text(self) -> str:
        with self.lock:
            return "\n".join(line.rstrip() for line in self.screen.display)

    def alive(self) -> bool:
        if WINDOWS:
            return self.child.isalive()
        if self.code is None:
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                self.code = os.waitstatus_to_exitcode(status)
        return self.code is None

    def close(self) -> None:
        if not self.alive():
            return
        if WINDOWS:
            self.child.terminate(force=True)
        else:
            os.kill(self.pid, 9)
            os.waitpid(self.pid, 0)


class Screen(unittest.TestCase):
    def setUp(self) -> None:
        self.hub = Hub()
        self.addCleanup(self.hub.close)
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home, self.work = self.root / "home", self.root / "work"
        self.home.mkdir()
        self.work.mkdir()
        (self.work / "index.html").write_text("<h1>Old</h1>\n")
        (self.home / "config.toml").write_text(f'[mcp]\nurl = "{self.hub.url}/mcp"\n')
        self.env = dict(os.environ, BRAIN_HOME=str(self.home), BRAIN_ACCOUNT_ORIGIN=self.hub.url,
                        TERM="xterm-256color", PYTHONUTF8="1")
        self.sign_in()

    def sign_in(self) -> None:
        now = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())
        (self.home / "cli-device.json").write_text(json.dumps({"key": KEY, "lastUsedAt": now}))

    def open(self, *args: str, **size: int) -> Terminal:
        term = Terminal(list(args), self.env, self.work, **size)
        self.addCleanup(term.close)
        self.see(term, "ask Brain something")
        return term

    def see(self, term: Terminal, text: str, gone: bool = False) -> None:
        stop = time.monotonic() + 15
        while time.monotonic() < stop:
            if (text in term.text()) != gone:
                return
            time.sleep(0.03)
        self.fail(f"{'still there' if gone else 'never saw'}: {text!r}\n{term.text()}")

    def ended(self, term: Terminal) -> bool:
        stop = time.monotonic() + 10
        while term.alive() and time.monotonic() < stop:
            time.sleep(0.05)
        return not term.alive()

    def test_sign_in_then_the_waiting_message_is_sent(self) -> None:
        (self.home / "cli-device.json").unlink()
        term = self.open("--no-art")
        term.send("keep this\r")
        self.see(term, "8-digit code")
        term.send("\r")
        self.see(term, "1234 5678")
        self.hub.approve = True
        self.see(term, "You said: keep this")

    def test_chat_editing_retry_and_stop(self) -> None:
        term = self.open("--no-art")
        term.send("hello wrld\x02\x02\x02o\x05!\r")
        self.see(term, "You said: hello world!")
        self.hub.status = 503
        term.send("why\r")
        self.see(term, "Brain is down")
        self.hub.status = 200
        term.send("\r")
        self.see(term, "You said: why")
        self.assertNotIn("Brain is down", self.hub.prompts[-1])
        self.hub.delay = 4
        term.send("slow\r")
        self.see(term, "thinking")
        term.send("\x1b")
        self.see(term, "Stopped.")
        self.hub.delay = 0
        term.send("/he\t")
        self.see(term, "/help")
        term.send("\r")
        self.see(term, "copy the last reply")
        term.send(" ")
        self.see(term, "enter try again")
        term.send("a\\\r")
        time.sleep(0.5)
        term.send("b\r")
        self.see(term, "You said: a")
        self.assertIn("a\nb", self.hub.prompts[-1])
        term.send("\x1b")
        self.see(term, "esc returns to the chat")
        term.send("\x03")
        self.see(term, "again to quit")
        term.send("\x03")
        self.assertTrue(self.ended(term))

    @unittest.skipIf(WINDOWS, "no bracketed paste in windows-curses")
    def test_paste_stays_one_message(self) -> None:
        term = self.open("--no-art")
        term.send("\x1b[200~one\ntwo\nthree\x1b[201~")
        self.see(term, "one two three")
        term.send("\r")
        self.see(term, "You said: one")
        self.assertIn("one\ntwo\nthree", self.hub.prompts[-1])

    def test_folder_change_needs_a_yes(self) -> None:
        page = self.work / "index.html"
        term = self.open("--no-art")
        term.send("\x10")
        self.see(term, "this folder")
        term.send("\r")
        self.see(term, "Brain can read this folder")
        for key, want in (("n", "Old"), ("y", "New")):
            self.hub.replies = [EDIT, "finished " + key]
            term.send("change it\r")
            self.see(term, "Brain wants to write index.html")
            term.send(key)
            self.see(term, "finished " + key)
            self.assertIn(want, page.read_text())

    def test_threads_open_and_delete(self) -> None:
        term = self.open("--no-art")
        term.send("first thing\r")
        self.see(term, "You said: first thing")
        term.send("\x12")
        self.see(term, "1 shown")
        term.send("\x18")
        self.see(term, "deletes this thread")
        term.send("\x18")
        self.see(term, "No threads yet")
        self.assertEqual(list((self.home / "logs").glob("*.jsonl")), [])

    @unittest.skipIf(WINDOWS, "resizing a pseudo console is not steady")
    def test_sizes(self) -> None:
        term = self.open(rows=40, cols=130)
        self.hub.replies = ["\n".join(f"line {n}" for n in range(90))]
        term.send("go\r")
        self.see(term, "line 89")
        for rows, cols in ((12, 40), (5, 15), (8, 20), (24, 80)):
            term.resize(rows, cols)
            time.sleep(0.3)
            self.assertTrue(term.alive())
        self.see(term, "line 89")

    @unittest.skipIf(WINDOWS, "slow there")
    def test_random_keys_do_not_break_it(self) -> None:
        pick = random.Random(7)
        keys = ["\r", "\n", "\t", "\x1b", "a", " ", "/", "/open .", "/copy", "\u65e5", "\x7f", "\x1b[A", "\x1b[B",
                "\x1b[C", "\x1b[D", "\x1bOH", "\x1bOF", "\x1b[5~", "\x1b[6~", "\x1b[3~", "\x1b[1;3A", "y", "n",
                *(chr(n) for n in (1, 2, 4, 5, 6, 11, 14, 16, 18, 21, 23, 24)), "\x1bOP", "\x1b[200~a\nb\x1b[201~"]
        term = self.open("--no-art")
        for _ in range(500):
            key = pick.choice(keys)
            if key == "\x04":
                key = "z" + key  # On an empty line ^D quits.
            term.send(key)
            time.sleep(0.004)
        time.sleep(1)
        self.assertTrue(term.alive(), term.raw[-2000:].decode(errors="replace"))


if __name__ == "__main__":
    unittest.main()
