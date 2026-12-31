"""Thread commands against the fakes.

Lane 24's five proofs are not in PLAN.md yet (section 10 still says wave 2 is
being written). These tests stand in for them: the 0.3.1 command lines from
section 7.1, search that returns the line, export that will not replace a file
on its own, rename and fork, and resume that does not invent a screen.
"""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain_cli.commands.export import COMMAND as EXPORT  # noqa: E402
from brain_cli.commands.fork import COMMAND as FORK  # noqa: E402
from brain_cli.commands.rename import COMMAND as RENAME  # noqa: E402
from brain_cli.commands.resume import COMMAND as RESUME  # noqa: E402
from brain_cli.commands.rm import COMMAND as RM  # noqa: E402
from brain_cli.commands.search import COMMAND as SEARCH  # noqa: E402
from brain_cli.commands.show import COMMAND as SHOW  # noqa: E402
from brain_cli.commands.threads import COMMAND as THREADS  # noqa: E402
from brain_cli.contracts import REFUSED, USAGE, Message  # noqa: E402
from brain_cli.testing import fake_context  # noqa: E402

COMMANDS = (THREADS, SHOW, RESUME, RM, SEARCH, EXPORT, RENAME, FORK)


def _parser(command: object) -> argparse.ArgumentParser:
    """The same shared flags cli.py adds, then the command's own. A clash fails here."""
    parser = argparse.ArgumentParser(prog="brain test")
    parser.add_argument("-q", "--quiet", action="store_true")
    parser.add_argument("--no-color", action="store_true")
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--no-input", action="store_true")
    parser.add_argument("-C", "--folder")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("-y", "--yes", action="store_true")
    parser.add_argument("-n", "--limit", type=int)
    parser.add_argument("-o", "--output")
    parser.add_argument("-t", "--thread")
    parser.add_argument("-c", "--continue", dest="resume", action="store_true")
    command.add_args(parser)  # type: ignore[attr-defined]
    return parser


class ThreadCommands(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self.cwd = Path(self.tmp.name) / "work"
        self.cwd.mkdir()
        self.context = fake_context(home=self.home)
        self.context.cwd = self.cwd
        self.store = self.context.store
        self.console = self.context.console

    def say(self, *pairs: tuple[str, str], title: str = "") -> str:
        thread = self.store.new()
        for role, text in pairs:
            at = "2026-12-31T00:00:00Z" if role == "you" else ""
            self.store.append(thread, Message(role, text, at))  # type: ignore[arg-type]
        if title:
            self.store.rename(thread, title)
        return thread.id

    def invoke(self, command: object, args: Namespace) -> tuple[int, str, str]:
        code = command.run(args, self.context)  # type: ignore[attr-defined]
        console = self.context.console
        out, err = console.stdout, console.stderr
        console.stdout = console.stderr = ""
        self.assertEqual(self.context.backend.prompts, [])
        return code, out, err

    def parse(self, command: object, argv: list[str]) -> Namespace:
        return _parser(command).parse_args(argv)

    def test_plugins_use_the_shared_flags(self) -> None:
        self.assertEqual([command.name for command in COMMANDS],
                         ["threads", "show", "resume", "rm", "search", "export", "rename", "fork"])
        for command in COMMANDS:
            self.assertEqual(command.help, command.help.lower())
            self.assertFalse(command.help.endswith("."))
            self.assertTrue(command.examples)
            _parser(command)
        self.parse(THREADS, ["--ids", "--json", "-n", "1"])
        self.parse(SHOW, ["last", "--json", "-x"])
        self.parse(SHOW, ["-t", "last", "-c"])
        self.parse(RM, ["last", "other", "-y"])
        self.parse(RM, ["-t", "last", "-y"])
        self.parse(SEARCH, ["-n", "3", "-t", "last", "needle"])
        self.parse(EXPORT, ["-o", "out.md", "--format", "jsonl", "-x", "-y"])
        self.parse(RENAME, ["-t", "last", "A", "better", "title"])
        self.parse(FORK, ["last", "--upto", "2"])
        self.parse(RESUME, ["last", "-C", str(self.cwd)])

    def test_old_thread_commands_still_list_show_and_delete(self) -> None:
        self.assertEqual(self.invoke(THREADS, self.parse(THREADS, [])), (0, "", "brain: No threads yet.\n"))
        self.assertEqual(self.invoke(THREADS, self.parse(THREADS, ["--ids"]))[1], "")

        first = self.say(("you", "first\x07"), ("brain", "You said: first"))
        second = self.say(("you", "café"), ("brain", "ok"))
        code, out, err = self.invoke(THREADS, self.parse(THREADS, []))
        self.assertEqual((code, err), (0, ""))
        self.assertRegex(out, rf"^{second:<18}  \d{{4}}-\d{{2}}-\d{{2}} \d{{2}}:\d{{2}}  café\n{first:<18}  ")
        self.assertNotIn("\x07", out)

        self.assertEqual(self.invoke(THREADS, self.parse(THREADS, ["--ids", "-n", "1"]))[1], f"{second}\n{first}\n")
        self.assertEqual(self.invoke(THREADS, self.parse(THREADS, ["-n", "1"]))[1].splitlines(), [out.splitlines()[0]])
        listed = json.loads(self.invoke(THREADS, self.parse(THREADS, ["--json"]))[1])
        self.assertEqual([row["id"] for row in listed], [second, first])
        self.assertEqual(set(listed[0]), {"id", "when", "title"})

        code, out, err = self.invoke(SHOW, self.parse(SHOW, [first]))
        self.assertEqual((code, err, out), (0, "", "you: first\n\nbrain: You said: first\n"))
        shown = json.loads(self.invoke(SHOW, self.parse(SHOW, ["--json", "-t", first]))[1])
        self.assertEqual(shown["messages"][0]["text"], "first\x07")
        self.assertEqual(set(shown), {"id", "title", "messages"})

        code, out, err = self.invoke(RM, self.parse(RM, [first]))
        self.assertEqual(code, USAGE)
        self.assertIn("--yes", err)
        self.assertEqual(out, "")
        self.assertEqual(self.invoke(THREADS, self.parse(THREADS, ["--ids"]))[1], f"{second}\n{first}\n")

        self.assertEqual(self.invoke(RM, self.parse(RM, ["missing", first, "-y"]))[0], USAGE)
        self.assertEqual(self.invoke(THREADS, self.parse(THREADS, ["--ids"]))[1], f"{second}\n{first}\n")
        self.assertEqual(self.invoke(RM, self.parse(RM, ["-y", second, first]))[0], 0)
        self.assertEqual(self.invoke(THREADS, self.parse(THREADS, ["--ids"]))[1], "")
        self.assertEqual(self.invoke(SHOW, self.parse(SHOW, ["last"]))[0], USAGE)

    def test_search_finds_the_line_that_was_said(self) -> None:
        older = self.say(("you", "hello"), ("brain", "one\nuse a Needle here\nthree"), ("step", "hidden-step"))
        newer = self.say(("you", "other"), ("brain", "nothing"), title="copper pot")
        code, out, err = self.invoke(SEARCH, self.parse(SEARCH, ["needle"]))
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, f"{older}  2  brain: use a Needle here\n")
        self.assertNotIn("hidden-step", out)
        self.assertNotIn(newer, out)

        title_hit = self.invoke(SEARCH, self.parse(SEARCH, ["copper"]))[1]
        self.assertEqual(title_hit, f"{newer}  title: copper pot\n")

        found = json.loads(self.invoke(SEARCH, self.parse(SEARCH, ["--json", "-t", older, "needle"]))[1])
        self.assertEqual(found, [{
            "id": older, "title": "hello", "role": "brain", "line": 2, "text": "use a Needle here",
        }])
        wide = "w" * 200
        self.say(("you", "pad"), ("brain", wide))
        clipped = self.invoke(SEARCH, self.parse(SEARCH, ["www", "-n", "1"]))[1]
        self.assertIn("...", clipped)
        self.assertLess(len(clipped), 220)
        self.assertEqual(self.invoke(SEARCH, self.parse(SEARCH, ["not-in-any-thread"]))[0:2], (0, ""))

        self.console.err_tty = True
        code, out, err = self.invoke(SEARCH, self.parse(SEARCH, ["still-missing"]))
        self.assertEqual((code, out, err), (0, "", "brain: Nothing matched.\n"))

    def test_export_writes_a_thread_without_replacing_a_file(self) -> None:
        thread = self.say(
            ("you", "```python\nsecret()\n```"),
            ("brain", "Here:\n\n```python\nprint(1)\n```\n\nDone."),
        )
        self.store.set_folder(self.store.load(thread), str(self.cwd))
        text = self.invoke(EXPORT, self.parse(EXPORT, [thread]))[1]
        self.assertTrue(text.startswith("# hello\n") or text.startswith("# "))
        self.assertIn("## You", text)
        self.assertIn("## Brain", text)
        self.assertIn(f"Folder: {self.cwd}", text)
        self.assertIn("print(1)", text)
        self.assertNotIn("secret()", text.split("## Brain", 1)[-1])

        self.assertEqual(self.invoke(SHOW, self.parse(SHOW, ["-x", thread]))[1], "print(1)\n")
        self.assertEqual(json.loads(self.invoke(EXPORT, self.parse(EXPORT, ["-x", "--json", thread]))[1]), ["print(1)"])
        empty = self.say(("you", "no code"), ("brain", "words"))
        self.assertEqual(self.invoke(EXPORT, self.parse(EXPORT, ["-x", empty]))[0], 1)

        plain = self.invoke(EXPORT, self.parse(EXPORT, ["--format", "text", "-t", thread]))[1]
        self.assertEqual(plain, self.invoke(SHOW, self.parse(SHOW, [thread]))[1])
        archive = self.invoke(EXPORT, self.parse(EXPORT, ["--format", "jsonl", thread]))[1]
        rows = [json.loads(line) for line in archive.splitlines()]
        self.assertEqual(rows[0]["role"], "title")
        self.assertEqual(rows[1]["role"], "folder")
        self.assertEqual(rows[2]["at"], "2026-12-31T00:00:00Z")
        self.assertIn("secret()", rows[2]["text"])

        path = self.cwd / "kept.md"
        code, out, err = self.invoke(EXPORT, self.parse(EXPORT, ["-o", str(path), thread]))
        self.assertEqual((code, out, err), (0, "", ""))
        self.assertIn("print(1)", path.read_text(encoding="utf-8"))
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        before = path.read_text(encoding="utf-8")
        code, _out, err = self.invoke(EXPORT, self.parse(EXPORT, ["-o", str(path), "--format", "text", thread]))
        self.assertEqual(code, USAGE)
        self.assertIn("--yes", err)
        self.assertEqual(path.read_text(encoding="utf-8"), before)
        self.assertEqual(self.invoke(EXPORT, self.parse(EXPORT, ["-y", "-o", str(path), "--format", "text", thread]))[0], 0)
        self.assertNotEqual(path.read_text(encoding="utf-8"), before)
        self.assertEqual(self.invoke(EXPORT, self.parse(EXPORT, ["--json", "--format", "md", thread]))[0], USAGE)
        missing = self.cwd / "nope" / "out.md"
        self.assertEqual(self.invoke(EXPORT, self.parse(EXPORT, ["-o", str(missing), thread]))[0], USAGE)

    def test_rename_and_fork_stay_in_the_store(self) -> None:
        thread = self.say(("you", "one"), ("brain", "two"), ("you", "three"))
        code, out, _err = self.invoke(RENAME, self.parse(RENAME, ["-t", thread, "A", "better", "title"]))
        self.assertEqual(code, 0)
        self.assertIn(thread, out)
        self.assertEqual(self.store.load(thread).title, "A better title")
        self.assertEqual(self.invoke(RENAME, self.parse(RENAME, ["   "]))[0], USAGE)
        self.assertEqual(self.store.load(thread).title, "A better title")

        code, out, _err = self.invoke(FORK, self.parse(FORK, [thread, "--upto", "2"]))
        self.assertEqual(code, 0)
        copy = out.split()[0]
        self.assertNotEqual(copy, thread)
        self.assertEqual([message.text for message in self.store.load(copy).messages], ["one", "two"])
        self.assertEqual([message.text for message in self.store.load(thread).messages], ["one", "two", "three"])
        self.assertEqual(self.store.load(copy).title, "A better title")
        self.assertEqual(self.invoke(FORK, self.parse(FORK, ["--upto", "-1", thread]))[0], USAGE)
        self.assertEqual(len(self.store.list(limit=20)), 2)

        asked = fake_context(tty=True, home=self.home)
        asked.cwd = self.cwd
        asked.store = self.store
        asked.console.answers = [False]
        previous = self.context
        self.context = asked
        try:
            code, out, err = self.invoke(RM, self.parse(RM, [thread]))
        finally:
            self.context = previous
        self.assertEqual(code, REFUSED)
        self.assertIn(thread, out)
        self.assertIn("Nothing was deleted.", err)
        self.assertEqual(self.store.load(thread).title, "A better title")

    def test_resume_does_not_invent_a_screen(self) -> None:
        self.assertEqual(self.invoke(RESUME, self.parse(RESUME, []))[0], USAGE)
        thread = self.say(("you", "hello"), ("brain", "there"))
        code, _out, err = self.invoke(RESUME, self.parse(RESUME, ["no-such"]))
        self.assertEqual(code, USAGE)
        self.assertIn("brain threads", err)
        code, _out, err = self.invoke(RESUME, self.parse(RESUME, [thread]))
        self.assertEqual(code, USAGE)
        self.assertIn("terminal", err)
        self.assertIn(f"brain show {thread}", err)
        self.assertFalse((self.home / "open-thread").exists())

        asked = fake_context(tty=True, home=self.home)
        asked.cwd = self.cwd
        asked.store = self.store
        previous = self.context
        self.context = asked
        try:
            code, _out, err = self.invoke(RESUME, self.parse(RESUME, [thread, "-C", "missing-folder"]))
            self.assertEqual(code, USAGE)
            self.assertIn("No folder", err)
            code, _out, err = self.invoke(RESUME, self.parse(RESUME, ["-t", thread]))
        finally:
            self.context = previous
        self.assertEqual(code, 1)
        self.assertIn("not available", err)
        self.assertIn(f"brain show {thread}", err)
        self.assertFalse((self.home / "open-thread").exists())
        self.assertEqual(self.context.backend.prompts, [])


if __name__ == "__main__":
    unittest.main()
