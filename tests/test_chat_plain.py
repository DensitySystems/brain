"""Proofs for line-by-line chat.

Lane 23's proofs are not in PLAN.md yet (wave 2 is still being written).
These four cover the title: a conversation of lines, with no screen control.
They run against the fakes. Real turns, the store, the folder and slash
commands are not on master yet.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import sys
import tempfile
import unittest
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain_cli.commands.chat import COMMAND, run  # noqa: E402
from brain_cli.contracts import (  # noqa: E402
    BrainError, Change, ChangeEvent, DoneEvent, Reply, ResetEvent, StepEvent, TextEvent,
)
from brain_cli.testing import fake_context  # noqa: E402


def args(**kwargs: object) -> argparse.Namespace:
    base: dict[str, object] = {
        "words": [], "lines": [], "resume": False, "thread": None, "folder": None,
        "json": False, "yes": False, "quiet": False, "no_input": False, "limit": None, "output": None,
    }
    base.update(kwargs)
    return argparse.Namespace(**base)


def controls(text: str) -> list[str]:
    return [ch for ch in text if ch != "\n" and unicodedata.category(ch) == "Cc"]


class PlainChat(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)

    def test_no_screen_control(self) -> None:
        source = Path(COMMAND.run.__code__.co_filename).read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported += [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.append(node.module.split(".")[0])
        for name in ("curses", "termios", "tty", "msvcrt"):
            self.assertNotIn(name, imported)
        self.assertNotIn("print", [isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id for node in ast.walk(tree)])

        nasty = "hi\x1b[2J\x1b]0;title\x07there\r\nnext\t日"
        context = fake_context(nasty)
        code = run(args(lines=["yo"]), context)
        self.assertEqual(code, 0)
        both = context.console.stdout + context.console.stderr
        self.assertEqual(controls(both), [])
        self.assertNotIn("\x1b", both)
        self.assertIn("hi", context.console.stdout)
        self.assertIn("there", context.console.stdout)
        self.assertIn("日", context.console.stdout)
        self.assertNotIn("TOOL", context.console.stdout)

        class Preamble:
            def run(self, thread, workspace, cancel, emit, approve) -> None:  # noqa: ANN001
                emit(TextEvent("Look\nTOOL read secret.txt\n<<<FILE>>>\nhidden\n"))
                emit(ResetEvent())
                emit(StepEvent("read secret.txt"))
                emit(DoneEvent(Reply("All well.")))

        context = fake_context()
        context.turns = Preamble()
        code = run(args(lines=["go"]), context)
        self.assertEqual(code, 0)
        self.assertEqual(context.console.stdout, "step: read secret.txt\nAll well.\n")
        self.assertNotIn("TOOL", context.console.stdout)
        self.assertNotIn("<<<", context.console.stdout)
        self.assertNotIn("hidden", context.console.stdout)
        self.assertEqual(controls(context.console.stdout + context.console.stderr), [])

    def test_lines_are_the_whole_conversation(self) -> None:
        self.assertEqual(COMMAND.name, "chat")
        self.assertNotIn(".", COMMAND.help)
        parser = argparse.ArgumentParser()
        COMMAND.add_args(parser)
        self.assertEqual(parser.parse_args(["hello", "there"]).words, ["hello", "there"])

        context = fake_context("one", "two")
        code = run(args(lines=["", "  ", "a", "b", ""]), context)
        self.assertEqual(code, 0)
        self.assertEqual(context.backend.prompts, ["a", "b"])
        self.assertEqual(context.console.stdout, "one\ntwo\n")
        self.assertEqual(context.console.stderr, "")
        thread = context.store.find("last")
        self.assertEqual([message.text for message in thread.messages], ["a", "one", "b", "two"])
        self.assertTrue(all(message.at for message in thread.messages))

        context = fake_context("ok")
        self.assertEqual(run(args(lines=["one\\", "two"]), context), 0)
        self.assertEqual(context.backend.prompts, ["one\ntwo"])

        context = fake_context("seen")
        self.assertEqual(run(args(lines=["//quit"]), context), 0)
        self.assertEqual(context.backend.prompts, ["/quit"])
        self.assertIn("seen", context.console.stdout)

        context = fake_context("one", "two")
        self.assertEqual(run(args(lines=["hi", "/quit", "nope"]), context), 0)
        self.assertEqual(context.backend.prompts, ["hi"])

        context = fake_context("nope")
        self.assertEqual(run(args(lines=["/help"]), context), 0)
        self.assertEqual(context.backend.prompts, [])
        self.assertIn("/quit ends this chat.", context.console.stdout)
        self.assertIn("// sends a line", context.console.stdout)

        context = fake_context("next", tty=True)
        thread = context.store.new()
        from brain_cli.contracts import Message

        context.store.append(thread, Message("you", "old question"))
        context.store.append(thread, Message("brain", "old answer"))
        code = run(args(lines=["more"], resume=True), context)
        self.assertEqual(code, 0)
        self.assertIn("you: old question", context.console.stdout)
        self.assertIn("brain: old answer", context.console.stdout)
        self.assertIn("next", context.console.stdout)
        self.assertIn("Type a line. /quit ends.", context.console.stderr)
        self.assertNotIn("Type a line", context.console.stdout)

        context = fake_context("next")
        thread = context.store.new()
        context.store.append(thread, Message("you", "old question"))
        context.store.append(thread, Message("brain", "old answer"))
        code = run(args(lines=["more"], thread=thread.id), context)
        self.assertEqual(code, 0)
        self.assertEqual(context.console.stdout, "next\n")
        self.assertNotIn("old question", context.console.stdout)
        self.assertEqual(context.console.stderr, "")
        self.assertEqual(context.backend.prompts, ["more"])
        self.assertEqual(len(context.store.find(thread.id).messages), 4)

    def test_failures_stop_a_pipe_and_ctrl_c_is_130(self) -> None:
        context = fake_context("nope")
        context.auth.signed_in = False
        code = run(args(lines=["hi"], json=True), context)
        self.assertEqual(code, 3)
        self.assertEqual(context.backend.prompts, [])
        self.assertIn("Not signed in.", context.console.stderr)
        self.assertIn("brain login", context.console.stderr)
        self.assertEqual(json.loads(context.console.stdout), {
            "type": "error", "code": "signed_out", "message": "Not signed in.",
            "hint": "brain login", "retry": False,
        })

        context = fake_context(BrainError("busy", "Brain is busy.", "Try again in a moment.", retry=True), "second")
        code = run(args(lines=["a", "b"]), context)
        self.assertEqual(code, 1)
        self.assertEqual(context.backend.prompts, ["a"])
        self.assertIn("Brain is busy.", context.console.stderr)
        self.assertIn("Try again in a moment.", context.console.stderr)
        self.assertEqual(context.console.stdout, "")

        context = fake_context(BrainError("busy", "Brain is busy.", "Try again in a moment.", retry=True), "second", tty=True)
        code = run(args(lines=["a", "b"]), context)
        self.assertEqual(code, 0)
        self.assertEqual(context.backend.prompts, ["a", "b"])
        self.assertEqual(context.console.stdout, "second\n")

        context = fake_context("short")
        context.backend.prompt_limit = lambda: 10  # type: ignore[method-assign]
        code = run(args(lines=["y" * 11, "ok"]), context)
        self.assertEqual(code, 2)
        self.assertEqual(context.backend.prompts, [])
        self.assertIn("That is 11 characters. Brain takes 10 here.", context.console.stderr)
        self.assertIn("Send a file with -f", context.console.stderr)

        context = fake_context("nope")
        code = run(args(lines=["hi"], thread="missing"), context)
        self.assertEqual(code, 2)
        self.assertIn("No single thread matches missing.", context.console.stderr)
        self.assertEqual(context.backend.prompts, [])

        context = fake_context("nope")
        code = run(args(lines=["hi"], resume=True), context)
        self.assertEqual(code, 2)
        self.assertIn("No single thread matches last.", context.console.stderr)

        def missing(raw: str) -> None:
            raise BrainError("usage", f"No folder {raw}.")

        context = fake_context("hi")
        context.open_folder = missing  # type: ignore[method-assign]
        code = run(args(lines=["hi"], folder="missing"), context)
        self.assertEqual(code, 2)
        self.assertIn("No folder missing.", context.console.stderr)
        self.assertEqual(context.backend.prompts, [])

        seen: dict[str, object] = {}

        class FolderTurns:
            def run(self, thread, workspace, cancel, emit, approve) -> None:  # noqa: ANN001
                seen["workspace"] = workspace
                emit(DoneEvent(Reply("ok")))

        class Folder:
            root = self.tmp / "work"

        folder = Folder()
        context = fake_context()
        context.turns = FolderTurns()
        context.open_folder = lambda raw: folder  # type: ignore[assignment, return-value]
        self.assertEqual(run(args(lines=["hi"], folder="work"), context), 0)
        self.assertIs(seen["workspace"], folder)
        self.assertEqual(context.store.find("last").folder, str(folder.root))

        context = fake_context("nope")
        code = run(args(lines=["/nope", "hi"]), context)
        self.assertEqual(code, 2)
        self.assertEqual(context.backend.prompts, [])
        self.assertIn("No command /nope.", context.console.stderr)

        context = fake_context("after", tty=True)
        code = run(args(lines=["/nope", "hi"]), context)
        self.assertEqual(code, 0)
        self.assertEqual(context.backend.prompts, ["hi"])
        self.assertIn("No command /nope.", context.console.stderr)

        class Boom:
            def run(self, thread, workspace, cancel, emit, approve) -> None:  # noqa: ANN001
                raise RuntimeError("token dcli_secret")

        context = fake_context()
        context.turns = Boom()
        code = run(args(lines=["hi"]), context)
        self.assertEqual(code, 1)
        self.assertNotIn("dcli_", context.console.stderr)
        self.assertNotIn("Traceback", context.console.stderr)
        self.assertIn("Something broke in the client.", context.console.stderr)

        class Stop:
            def run(self, thread, workspace, cancel, emit, approve) -> None:  # noqa: ANN001
                raise KeyboardInterrupt

        context = fake_context()
        context.turns = Stop()
        code = run(args(lines=["hi"]), context)
        self.assertEqual(code, 130)
        self.assertNotIn("Traceback", context.console.stderr)
        saved = context.store.find("last")
        self.assertEqual([message.text for message in saved.messages], ["hi", "Stopped."])
        self.assertEqual(saved.messages[-1].role, "note")

        def broken() -> None:
            raise KeyboardInterrupt
            yield "x"  # pragma: no cover

        context = fake_context("nope")
        code = run(args(lines=broken()), context)
        self.assertEqual(code, 130)
        self.assertEqual(context.store.list(), [])
        self.assertEqual(context.backend.prompts, [])

        class Full:
            def append(self, thread, message) -> None:  # noqa: ANN001
                raise OSError("full")

            def new(self, folder: str = ""):  # noqa: ANN001
                from brain_cli.contracts import Thread
                return Thread(id="t-full", folder=folder)

            def find(self, name: str):  # noqa: ANN001
                raise AssertionError(name)

        context = fake_context("nope")
        context.store = Full()  # type: ignore[assignment]
        code = run(args(lines=["hi"]), context)
        self.assertEqual(code, 1)
        self.assertIn("could not be saved", context.console.stderr)
        self.assertEqual(context.backend.prompts, [])

    def test_scripts_get_json_and_no_prompts(self) -> None:
        class Steps:
            def run(self, thread, workspace, cancel, emit, approve) -> None:  # noqa: ANN001
                emit(StepEvent("read app.py"))
                emit(DoneEvent(Reply("The bug is here.", output_id="out_1", seconds=1.5)))

        context = fake_context()
        context.turns = Steps()
        code = run(args(lines=["q"], json=True, quiet=True), context)
        self.assertEqual(code, 0)
        self.assertEqual(context.console.stderr, "")
        rows = [json.loads(line) for line in context.console.stdout.splitlines()]
        self.assertEqual(rows[0]["type"], "start")
        self.assertEqual(rows[1], {"type": "step", "text": "read app.py", "failed": False})
        self.assertEqual(rows[2]["type"], "done")
        self.assertEqual(rows[2]["text"], "The bug is here.")
        self.assertEqual(rows[2]["output_id"], "out_1")
        self.assertEqual(rows[2]["seconds"], 1.5)
        self.assertNotIn("step:", context.console.stdout)

        context = fake_context(BrainError("down", "Brain is down right now.", "brain status"))
        code = run(args(lines=["q"], json=True), context)
        self.assertEqual(code, 1)
        rows = [json.loads(line) for line in context.console.stdout.splitlines()]
        self.assertEqual(rows[-1]["code"], "down")
        self.assertEqual(rows[-1]["retry"], False)
        self.assertIn("brain: Brain is down right now. brain status", context.console.stderr)

        context = fake_context("A", "B")
        code = run(args(words=["hello"], lines=["nope"], no_input=True), context)
        self.assertEqual(code, 0)
        self.assertEqual(context.backend.prompts, ["hello"])
        self.assertEqual(context.console.stdout, "A\n")
        self.assertEqual(context.console.stderr, "")

        context = fake_context("A")
        code = run(args(no_input=True), context)
        self.assertEqual(code, 2)
        self.assertIn("Nothing to say.", context.console.stderr)
        self.assertEqual(context.backend.prompts, [])

        context = fake_context("one", "two")
        code = run(args(lines=["a", "b"], limit=1, quiet=True), context)
        self.assertEqual(code, 0)
        self.assertEqual(context.backend.prompts, ["a"])
        self.assertEqual(context.console.stdout, "one\n")

        out = self.tmp / "out.txt"
        context = fake_context("kept")
        code = run(args(lines=["hi"], output=str(out)), context)
        self.assertEqual(code, 0)
        self.assertEqual(out.read_text(encoding="utf-8"), context.console.stdout)
        if os.name != "nt":
            self.assertEqual(out.stat().st_mode & 0o777, 0o600)

        context = fake_context("kept")
        code = run(args(lines=["hi"], output=str(self.tmp)), context)
        self.assertEqual(code, 1)
        self.assertIn("output file", context.console.stderr)
        self.assertEqual(context.backend.prompts, [])

        class Ask:
            def __init__(self) -> None:
                self.answer = ""

            def run(self, thread, workspace, cancel, emit, approve) -> None:  # noqa: ANN001
                change = Change("a.txt", "SECRET-LINE", "other")
                self.answer = approve(change)
                emit(ChangeEvent(change, written=self.answer == "yes"))
                emit(DoneEvent(Reply("done")))

        turns = Ask()
        context = fake_context()
        context.turns = turns
        code = run(args(lines=["go"], yes=True), context)
        self.assertEqual(code, 0)
        self.assertEqual(turns.answer, "yes")
        self.assertIn("change: a.txt", context.console.stdout)
        self.assertNotIn("SECRET-LINE", context.console.stdout + context.console.stderr)

        turns = Ask()
        context = fake_context()
        context.turns = turns
        code = run(args(lines=["go"]), context)
        self.assertEqual(code, 0)
        self.assertEqual(turns.answer, "no")
        self.assertIn("a.txt not changed.", context.console.stderr)
        self.assertIn("Add --yes", context.console.stderr)
        self.assertNotIn("SECRET-LINE", context.console.stdout + context.console.stderr)
        self.assertNotIn("change:", context.console.stdout)

        turns = Ask()
        context = fake_context(tty=True)
        context.console.answers = [True]
        context.turns = turns
        self.assertEqual(run(args(lines=["go"]), context), 0)
        self.assertEqual(turns.answer, "yes")

        turns = Ask()
        context = fake_context(tty=True)
        context.console.answers = [False]
        context.turns = turns
        self.assertEqual(run(args(lines=["go"]), context), 0)
        self.assertEqual(turns.answer, "no")


if __name__ == "__main__":
    unittest.main()
