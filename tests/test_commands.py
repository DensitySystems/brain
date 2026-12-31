import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from hub import KEY, Hub

BRAIN = Path(__file__).resolve().parent.parent / "brain"
EDIT = "TOOL edit keep.txt\n<<<FILE>>>\nnew\n<<<END>>>"


class Commands(unittest.TestCase):
    def setUp(self) -> None:
        self.hub = Hub()
        self.addCleanup(self.hub.close)
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.home, self.work = root / "home", root / "work"
        self.home.mkdir()
        self.work.mkdir()
        self.config(self.hub.url + "/mcp")
        self.env = dict(os.environ, BRAIN_HOME=str(self.home), BRAIN_ACCOUNT_ORIGIN=self.hub.url, PYTHONUTF8="1")
        now = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())
        (self.home / "cli-device.json").write_text(json.dumps({"key": KEY, "lastUsedAt": now}))
        (self.work / "keep.txt").write_text("old\n")

    def config(self, url: str) -> None:
        (self.home / "config.toml").write_text(f'[mcp]\nurl = "{url}"\n')

    def brain(self, *args: str, pipe: str | None = None) -> tuple[int, str, str]:
        stdin = {"stdin": subprocess.DEVNULL} if pipe is None else {"input": pipe}
        done = subprocess.run(
            [sys.executable, str(BRAIN), *args], capture_output=True, text=True, encoding="utf-8",
            env=self.env, cwd=self.work, timeout=60, **stdin)
        self.assertNotIn("Traceback", done.stderr)
        self.assertNotIn(KEY, done.stdout + done.stderr)
        return done.returncode, done.stdout, done.stderr

    def test_help_version_and_bad_usage(self) -> None:
        self.assertRegex(self.brain("--version")[1], r"^brain \d+\.\d+\.\d+\n$")
        self.assertIn("exit codes", self.brain("--help")[1])
        for args in (["bogus"], [], ["ask"], ["show", "nope"], ["-C", "nope", "ask", "q"]):
            code, out, err = self.brain(*args)
            self.assertEqual((code, out), (2, ""), args)
            self.assertTrue(err, args)

    def test_sign_in_and_out(self) -> None:
        key = self.home / "cli-device.json"
        self.assertEqual(self.brain("login")[1], "Already signed in.\n")
        self.assertEqual(self.brain("logout")[0], 0)
        self.assertFalse(key.exists())
        self.assertEqual(self.brain("ask", "hi")[0], 3)
        self.assertEqual(self.brain("status")[0], 3)
        code, _out, err = self.brain("login", "--api-key", pipe="wrong\n")
        self.assertEqual((code, err), (1, "brain: That key is not valid.\n"))
        self.hub.approve = True
        code, out, _err = self.brain("login")
        self.assertEqual(code, 0)
        self.assertIn("1234 5678", out)
        if os.name != "nt":
            self.assertEqual(key.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(self.brain("status", "--json")[1])["state"], "signed in")
        self.hub.revoked = True
        self.assertEqual(self.brain("ask", "hi")[0], 3)
        self.assertFalse(key.exists())

    def test_many_at_once_stay_signed_in(self) -> None:
        run = [sys.executable, str(BRAIN), "ask", "--no-save", "hi"]
        many = [subprocess.Popen(run, env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
                for _ in range(8)]
        self.assertEqual([p.communicate(timeout=60)[0] for p in many], ["You said: hi\n"] * 8)

    def test_ask(self) -> None:
        self.assertEqual(self.brain("ask", "hello", "there"), (0, "You said: hello there\n", ""))
        self.assertEqual(self.brain("ask", pipe="piped\n")[1], "You said: piped\n")
        self.brain("ask", "review", pipe="the diff\n")
        self.assertIn("review\n\nthe diff", self.hub.prompts[-1])
        self.assertNotIn("Files:", self.hub.prompts[-1])
        self.brain("ask", "-c", "again")
        self.assertIn("the diff", self.hub.prompts[-1])
        long = "A" * 3000 + "MIDDLE" + "z" * 3000
        self.brain("ask", pipe=long)
        self.assertIn(long, self.hub.prompts[-1])
        self.assertLessEqual(len(self.hub.prompts[-1]), 8000)
        self.assertEqual(self.brain("ask", pipe="x" * 9000)[0], 2)

    def test_ask_with_a_silent_pipe_does_not_hang(self) -> None:
        read, write = os.pipe()
        self.addCleanup(os.close, write)
        self.addCleanup(os.close, read)
        done = subprocess.run([sys.executable, str(BRAIN), "ask", "hi"], stdin=read, capture_output=True,
                              text=True, env=self.env, timeout=30)
        self.assertEqual(done.stdout, "You said: hi\n")

    def test_ask_code_and_control_characters(self) -> None:
        reply = "Here:\n\n```python\nprint(1)\n```\n\nDone."
        self.hub.replies = [reply, reply, "no code", "a\x1b]0;x\x07b"]
        self.assertEqual(self.brain("ask", "q")[1], reply + "\n")
        self.assertEqual(self.brain("ask", "--code", "q")[1], "print(1)\n")
        self.assertEqual(self.brain("ask", "--code", "q")[0], 1)
        self.assertEqual(self.brain("ask", "q")[1], "a]0;xb\n")

    def test_failures_say_what_happened(self) -> None:
        for status, words in ((429, "busy"), (503, "down"), (500, "(500)")):
            self.hub.status = status
            code, out, err = self.brain("ask", "q")
            self.assertEqual((code, out), (1, ""))
            self.assertIn(words, err)
        self.hub.status = 200
        self.hub.raw = b"<html>"
        self.assertIn("cannot read", self.brain("ask", "q")[2])
        self.hub.raw = b""
        self.hub.result = {"error": {"message": "prompt is too long"}}
        self.assertIn("prompt is too long", self.brain("ask", "q")[2])
        self.hub.result = {"result": {"isError": True, "content": [{"text": "slot is taken"}]}}
        self.assertIn("slot is taken", self.brain("ask", "q")[2])
        self.config("http://127.0.0.1:1/mcp")
        self.assertIn("Could not reach", self.brain("ask", "q")[2])
        self.config("http://example.com/mcp")
        self.assertIn("config.toml", self.brain("ask", "q")[2])

    def test_threads(self) -> None:
        self.assertEqual(self.brain("threads")[1], "")
        name = json.loads(self.brain("ask", "--json", "first")[1])["thread"]
        self.brain("ask", "--no-save", "hidden")
        self.assertEqual(self.brain("threads", "--ids")[1], name + "\n")
        self.assertEqual(self.brain("show", name)[1], "you: first\n\nbrain: You said: first\n")
        code, _out, err = self.brain("rm", name)
        self.assertEqual(code, 2)
        self.assertIn("--yes", err)
        self.assertEqual(self.brain("rm", "--yes", name, "nope")[0], 2)
        self.assertEqual(self.brain("threads", "--ids")[1], name + "\n")
        self.assertEqual(self.brain("rm", "--yes", "last")[0], 0)
        self.assertEqual(self.brain("threads", "--ids")[1].strip(), "")

    def test_folder(self) -> None:
        (self.work / "a b.txt").write_text("needle here\n")
        (self.work / ".env").write_text("SECRET=1\n")
        for step, want in (
            ("TOOL read a b.txt", "needle here"),
            ("TOOL search Needle", "a b.txt:1:"),
            ("Let me look.\n\nTOOL list", "keep.txt"),
            ("TOOL read .env", "outside the folder or hidden"),
            ("TOOL read ../home/config.toml", "outside the folder or hidden"),
            ("TOOL read " + str(self.home / "config.toml"), "outside the folder or hidden"),
            ("TOOL run_terminal_command ls", "denied"),
            (EDIT, "not allowed"),
        ):
            self.hub.replies = [step, "fin"]
            self.assertEqual(self.brain("ask", "-C", ".", "go")[1], "fin\n", step)
            self.assertIn(want, self.hub.prompts[-1], step)
        self.assertEqual((self.work / "keep.txt").read_text(), "old\n")
        self.assertNotIn("SECRET", "".join(self.hub.prompts))
        self.hub.replies = [EDIT, EDIT]
        self.assertEqual(self.brain("ask", "-C", ".", "go")[0], 1)
        self.hub.replies = ["On it.\n\n" + EDIT, "fin"]
        self.assertEqual(self.brain("ask", "-C", ".", "--write", "go")[1], "fin\n")
        self.assertEqual((self.work / "keep.txt").read_text(), "new\n")
        (self.work / "keep.txt").write_text("long line\n" * 500)
        self.hub.replies = [EDIT, "fin"]
        self.brain("ask", "-C", ".", "--write", "go")
        self.assertIn("too long to replace", self.hub.prompts[-1])
        self.assertEqual((self.work / "keep.txt").read_text(), "long line\n" * 500)
        (self.work / "keep.txt").write_bytes(b"old\r\n")
        self.hub.replies = [EDIT, "fin"]
        self.brain("ask", "-C", ".", "--write", "go")
        self.assertEqual((self.work / "keep.txt").read_bytes(), b"new\r\n")
        self.brain("ask", "-c", "more")
        self.assertIn("keep.txt", self.hub.prompts[-1])  # The thread remembers its folder.
        self.hub.replies = ["TOOL list ."] * 9
        code, out, err = self.brain("ask", "-C", ".", "go")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("steps", err)

    def test_without_a_folder_there_are_no_tools(self) -> None:
        before = BRAIN.read_bytes()
        self.hub.replies = ["TOOL edit brain\n<<<FILE>>>\ngone\n<<<END>>>"]
        self.brain("ask", "--write", "go")
        self.assertEqual(BRAIN.read_bytes(), before)

    def test_completion(self) -> None:
        for shell in ("bash", "zsh", "fish"):
            code, out, _err = self.brain("completion", shell)
            self.assertEqual(code, 0)
            self.assertIn("threads", out)

    def test_works_without_the_window_library(self) -> None:
        run = ("import sys, runpy; sys.modules['curses'] = None; sys.argv = ['brain', 'threads'];"
               f"runpy.run_path({str(BRAIN)!r}, run_name='__main__')")
        done = subprocess.run([sys.executable, "-c", run], capture_output=True, text=True, env=self.env, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)


if __name__ == "__main__":
    unittest.main()
