"""Proofs for the file steps Brain is told to use."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain_cli.contracts import ToolCall  # noqa: E402
from brain_cli.tools.edit import TOOL as EDIT  # noqa: E402
from brain_cli.tools.list import run as list_run  # noqa: E402
from brain_cli.tools.read import run as read_run  # noqa: E402
from brain_cli.tools.replace import run as replace_run  # noqa: E402
from brain_cli.tools.search import run as search_run  # noqa: E402
from brain_cli.tools.write import run as write_run  # noqa: E402
from brain_cli.workspace import Workspace  # noqa: E402


class Steps(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name) / "project"
        self.home = Path(self._tmp.name) / "home"
        self.root.mkdir()
        self.home.mkdir()
        self.ws = Workspace(self.root, home=self.home)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_list_shows_size_and_a_folder_count(self) -> None:
        (self.root / "readme.md").write_text("hello", encoding="utf-8")
        (self.root / "src").mkdir()
        (self.root / "src" / "a.py").write_text("a", encoding="utf-8")
        (self.root / "src" / "b.py").write_text("b", encoding="utf-8")
        (self.root / ".secret").write_text("hidden", encoding="utf-8")
        result = list_run(ToolCall("list", "."), self.ws)
        self.assertFalse(result.failed)
        self.assertIn("readme.md 5b", result.text)
        self.assertIn("src/ 2", result.text)
        self.assertNotIn(".secret", result.text)
        self.assertIsNone(result.change)

    def test_search_skips_ignored_files(self) -> None:
        (self.root / "a.txt").write_text("Needle here\n", encoding="utf-8")
        (self.root / "skip.log").write_text("Needle in the log\n", encoding="utf-8")
        (self.root / ".gitignore").write_text("*.log\n", encoding="utf-8")
        result = search_run(ToolCall("search", "needle"), self.ws)
        self.assertFalse(result.failed)
        self.assertIn("a.txt:1:", result.text)
        self.assertNotIn("skip.log", result.text)
        self.assertNotIn(".gitignore", result.text)

    def test_proof_replace_miss_and_two_matches_change_nothing(self) -> None:
        path = self.root / "note.txt"
        original = b"alpha\nbeta\n"
        path.write_bytes(original)
        missed = replace_run(
            ToolCall("replace", "note.txt", "<<<OLD>>>\nalph\n<<<NEW>>>\nAL\n<<<END>>>"),
            self.ws,
        )
        self.assertTrue(missed.failed)
        self.assertIsNone(missed.change)
        self.assertIn("No match", missed.text)
        self.assertIn("1:", missed.text)
        self.assertEqual(path.read_bytes(), original)

        path.write_bytes(b"one\none\n")
        twice = replace_run(
            ToolCall("replace", "note.txt", "<<<OLD>>>\none\n<<<NEW>>>\nTWO\n<<<END>>>"),
            self.ws,
        )
        self.assertTrue(twice.failed)
        self.assertIsNone(twice.change)
        self.assertIn("Found 2 matches", twice.text)
        self.assertIn("1", twice.text)
        self.assertIn("2", twice.text)
        self.assertEqual(path.read_bytes(), b"one\none\n")

    def test_read_range_and_one_replace(self) -> None:
        path = self.root / "note.txt"
        path.write_bytes(b"one\ntwo\nthree")
        shown = read_run(ToolCall("read", "note.txt#2-2"), self.ws)
        self.assertEqual(shown.text, "two\n")
        result = replace_run(
            ToolCall("replace", "note.txt", "<<<OLD>>>\ntwo\n<<<NEW>>>\nTWO\n<<<END>>>"),
            self.ws,
        )
        self.assertFalse(result.failed)
        assert result.change is not None
        self.ws.apply(result.change)
        self.assertEqual(path.read_bytes(), b"one\nTWO\nthree")

    def test_write_needs_a_full_read_and_edit_is_write(self) -> None:
        path = self.root / "note.txt"
        path.write_text("old\nmore\n", encoding="utf-8", newline="\n")
        early = write_run(ToolCall("write", "note.txt", "<<<FILE>>>\nnew\n<<<END>>>"), self.ws)
        self.assertTrue(early.failed)
        self.assertIsNone(early.change)
        self.assertEqual(path.read_text(encoding="utf-8"), "old\nmore\n")
        read_run(ToolCall("read", "note.txt#1-1"), self.ws)
        still = write_run(ToolCall("write", "note.txt", "<<<FILE>>>\nnew\n<<<END>>>"), self.ws)
        self.assertTrue(still.failed)
        self.assertEqual(path.read_text(encoding="utf-8"), "old\nmore\n")
        read_run(ToolCall("read", "note.txt"), self.ws)
        ready = EDIT.run(ToolCall("edit", "note.txt", "<<<FILE>>>\nnew\n<<<END>>>"), self.ws)
        self.assertFalse(ready.failed)
        assert ready.change is not None
        self.assertEqual(ready.change.old, "old\nmore\n")
        self.assertEqual(ready.change.new, "new\n")
        self.ws.apply(ready.change)
        self.assertEqual(path.read_text(encoding="utf-8"), "new\n")
        created = write_run(ToolCall("write", "fresh.txt", "<<<FILE>>>\nhello\n<<<END>>>"), self.ws)
        self.assertFalse(created.failed)
        assert created.change is not None
        self.assertIsNone(created.change.old)
        self.ws.apply(created.change)
        self.assertEqual((self.root / "fresh.txt").read_text(encoding="utf-8"), "hello\n")


if __name__ == "__main__":
    unittest.main()
