"""Proofs for the editor: keys, undo, layout, a shared history, speed, a crash."""

from __future__ import annotations

import gc
import os
import random
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain_cli.contracts import Key, Paste, Resize, Scroll, cells  # noqa: E402
from brain_cli.ui.editor import Editor  # noqa: E402
from brain_cli.ui.history import History  # noqa: E402

ROOT = str(Path(__file__).resolve().parent.parent)
FLAG = "\U0001F1EC\U0001F1E7"
FAMILY = "\U0001F468\u200d\U0001F469\u200d\U0001F467"
ACCENT = "e\u0301"


def _positions(text: str) -> list[int]:
    if not text:
        return [0]
    return [0, len(text) // 2, len(text)]


class HistoryTests(unittest.TestCase):
    def test_repeats_spaces_cap_and_a_broken_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history"
            history = History(path)
            history.add("one")
            history.add("one")
            history.add(" secret")
            history.add("two\nlines")
            self.assertEqual(history.lines(), ["one", "two\nlines"])
            raw = path.read_text(encoding="utf-8")
            self.assertEqual(raw.count("\n"), 2)
            self.assertNotIn("secret", raw)
            path.write_text(raw + "this is not json\n", encoding="utf-8")
            history.add("three")
            self.assertEqual(history.lines(), ["one", "two\nlines", "three"])
            fresh = History(path)
            for i in range(2005):
                fresh.add(f"n{i}")
            lines = fresh.lines()
            self.assertEqual(len(lines), 2000)
            self.assertEqual(lines[0], "n5")
            self.assertEqual(lines[-1], "n2004")
            self.assertEqual(fresh.search("n2004"), ["n2004"])
            self.assertEqual(fresh.search("n")[0], "n2004")

    @unittest.skipUnless(os.name == "posix", "file modes are not enforced on Windows")
    def test_history_file_is_private(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history"
            History(path).add("hello")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_two_editors_adding_at_once_lose_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history"
            script = textwrap.dedent(
                """
                import sys
                from pathlib import Path
                sys.path.insert(0, sys.argv[1])
                from brain_cli.ui.editor import Editor
                from brain_cli.ui.history import History
                prefix = sys.argv[2]
                editor = Editor(history=History(Path(sys.argv[3])))
                for i in range(40):
                    editor.set("%s-%03d" % (prefix, i))
                    editor.take()
                """
            )
            processes = [
                subprocess.Popen(
                    [sys.executable, "-c", script, ROOT, prefix, str(path)],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                for prefix in ("a", "b")
            ]
            for process in processes:
                _out, err = process.communicate(timeout=30)
                self.assertEqual(process.returncode, 0, err.decode())
            lines = History(path).lines()
            expect = {f"{p}-{i:03d}" for p in ("a", "b") for i in range(40)}
            self.assertEqual(set(lines), expect)

            def add_more(prefix: str) -> None:
                editor = Editor(history=History(path))
                for i in range(20):
                    editor.set(f"{prefix}-{i:03d}")
                    editor.take()

            threads = [threading.Thread(target=add_more, args=(prefix,)) for prefix in ("c", "d")]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            lines = History(path).lines()
            expect |= {f"{p}-{i:03d}" for p in ("c", "d") for i in range(20)}
            self.assertEqual(set(lines), expect)


class EditorTests(unittest.TestCase):
    def test_every_editing_key_at_each_spot(self) -> None:
        buffers = {"none": "", "one": "hello world", "three": "one\ntwo\nthree"}
        editing: list[Key | Paste] = [
            Key("z"),
            Key("space"),
            Key("backspace"),
            Key("delete"),
            Key("left"),
            Key("right"),
            Key("up"),
            Key("down"),
            Key("home"),
            Key("end"),
            Key("a", ctrl=True),
            Key("e", ctrl=True),
            Key("b", ctrl=True),
            Key("f", ctrl=True),
            Key("k", ctrl=True),
            Key("u", ctrl=True),
            Key("w", ctrl=True),
            Key("y", ctrl=True),
            Key("_", ctrl=True),
            Key("-", ctrl=True),
            Key("y", alt=True),
            Key("_", alt=True),
            Key("d", ctrl=True),
            Key("j", ctrl=True),
            Key("enter", shift=True),
            Key("enter", alt=True),
            Key("s", ctrl=True),
            Key("r", ctrl=True),
            Key("c", ctrl=True),
            Paste("x"),
            Paste("p\nq"),
        ]
        quits_when_empty = {("d", True), ("c", True)}
        for label, text in buffers.items():
            for spot in _positions(text):
                for event in editing:
                    editor = Editor()
                    editor.set(text)
                    editor.cursor = spot
                    handled = editor.key(event)
                    with self.subTest(buffer=label, spot=spot, event=event):
                        if not text and isinstance(event, Key) and (event.name, event.ctrl) in quits_when_empty:
                            self.assertFalse(handled)
                            self.assertEqual(editor.text, "")
                        else:
                            self.assertTrue(handled)
                        self.assertGreaterEqual(editor.cursor, 0)
                        self.assertLessEqual(editor.cursor, len(editor.text))

    def test_keys_that_do_not_edit_are_left_alone(self) -> None:
        for text in ("", "hello world", "one\ntwo\nthree"):
            for spot in _positions(text):
                for event in (Key("enter"), Key("tab"), Key("pageup"), Key("t", ctrl=True), Scroll(-1)):
                    editor = Editor()
                    editor.set(text)
                    editor.cursor = spot
                    self.assertFalse(editor.key(event))
                    self.assertEqual(editor.text, text)
                    self.assertEqual(editor.cursor, spot)
                editor = Editor()
                editor.set(text)
                editor.cursor = spot
                self.assertFalse(editor.key(Key("esc")))
                self.assertEqual(editor.text, text)

    def test_line_edits_kill_and_yank(self) -> None:
        editor = Editor()
        editor.set("hello world")
        editor.cursor = len(editor.text)
        editor.key(Key("w", ctrl=True))
        self.assertEqual(editor.text, "hello ")
        editor.key(Key("y", ctrl=True))
        self.assertEqual(editor.text, "hello world")

        editor.set("abcdef")
        editor.cursor = 3
        editor.key(Key("k", ctrl=True))
        self.assertEqual(editor.text, "abc")
        editor.key(Key("y", ctrl=True))
        self.assertEqual(editor.text, "abcdef")
        editor.set("abcdef")
        editor.cursor = 3
        editor.key(Key("u", ctrl=True))
        self.assertEqual(editor.text, "def")
        editor.key(Key("y", ctrl=True))
        self.assertEqual(editor.text, "abcdef")

        editor.set("ab\ncd")
        editor.cursor = 2
        editor.key(Key("k", ctrl=True))
        self.assertEqual(editor.text, "abcd")
        editor.cursor = 1
        editor.key(Key("a", ctrl=True))
        self.assertEqual(editor.cursor, 0)
        editor.key(Key("e", ctrl=True))
        self.assertEqual(editor.cursor, len(editor.text))

        editor.set("alpha beta")
        editor.cursor = 5
        editor.key(Key("u", ctrl=True))
        editor.cursor = len(editor.text)
        editor.key(Key("w", ctrl=True))
        editor.key(Key("y", ctrl=True))
        self.assertTrue(editor.text.endswith("beta"))
        editor.key(Key("y", alt=True))
        self.assertTrue(editor.text.endswith("alpha"))
        self.assertNotIn("beta", editor.text)

    def test_new_line_and_double_esc_and_clear(self) -> None:
        history = History()
        editor = Editor(history=history)
        editor.set("ab")
        editor.cursor = 1
        self.assertTrue(editor.key(Key("enter", shift=True)))
        self.assertEqual(editor.text, "a\nb")
        editor.set("ab\\")
        self.assertTrue(editor.key(Key("enter")))
        self.assertEqual(editor.text, "ab\n")
        editor.set("send")
        self.assertFalse(editor.key(Key("enter")))
        self.assertEqual(editor.text, "send")
        self.assertTrue(editor.key(Key("j", ctrl=True)))
        self.assertEqual(editor.text, "send\n")

        editor.set("keep me")
        self.assertFalse(editor.key(Key("esc")))
        self.assertTrue(editor.key(Key("esc")))
        self.assertEqual(editor.text, "")
        self.assertEqual(history.lines(), ["keep me"])
        self.assertFalse(editor.key(Key("esc")))
        self.assertFalse(editor.key(Key("esc")))

        editor.set("gone")
        self.assertTrue(editor.key(Key("c", ctrl=True)))
        self.assertEqual(editor.text, "")
        self.assertTrue(editor.key(Key("_", ctrl=True)))
        self.assertEqual(editor.text, "gone")
        editor.set("")
        self.assertFalse(editor.key(Key("d", ctrl=True)))
        editor.set("ab")
        editor.cursor = 0
        self.assertTrue(editor.key(Key("d", ctrl=True)))
        self.assertEqual(editor.text, "b")

    def test_stash_puts_the_draft_aside(self) -> None:
        editor = Editor()
        editor.set("draft one")
        editor.key(Key("s", ctrl=True))
        self.assertEqual(editor.text, "")
        editor.key(Key("s", ctrl=True))
        self.assertEqual(editor.text, "draft one")
        editor.set("left")
        editor.key(Key("s", ctrl=True))
        editor.set("right")
        editor.key(Key("s", ctrl=True))
        self.assertEqual(editor.text, "left")
        editor.key(Key("s", ctrl=True))
        self.assertEqual(editor.text, "right")

    def test_up_and_down_keep_the_column_then_walk_history(self) -> None:
        history = History()
        history.add("older")
        history.add("newer")
        editor = Editor(history=history)
        editor.set("abcdef\nxyzzzz")
        editor.cursor = 4
        _rows, row, col = editor.layout(20)
        self.assertEqual((row, col), (0, 4))
        editor.key(Key("down"))
        _rows, row, col = editor.layout(20)
        self.assertEqual((row, col), (1, 4))
        self.assertEqual(editor.text[editor.cursor], "z")
        editor.key(Key("up"))
        self.assertEqual(editor.cursor, 4)

        editor.set("aa\nbb\ncc")
        editor.cursor = len(editor.text)
        editor.key(Key("up"))
        self.assertEqual(editor.text, "aa\nbb\ncc")
        self.assertLess(editor.cursor, len(editor.text))
        editor.cursor = 0
        editor.key(Key("up"))
        self.assertEqual(editor.text, "newer")
        editor.key(Key("up"))
        self.assertEqual(editor.text, "older")
        editor.key(Key("down"))
        self.assertEqual(editor.text, "newer")
        editor.key(Key("down"))
        self.assertEqual(editor.text, "aa\nbb\ncc")

        editor.set("under way")
        editor.cursor = 3
        editor.key(Key("up"))
        self.assertEqual(editor.text, "newer")
        editor.key(Key("down"))
        self.assertEqual(editor.text, "under way")
        self.assertEqual(editor.cursor, 3)

    def test_ctrl_r_searches_newest_first_and_esc_restores(self) -> None:
        history = History()
        history.add("alpha")
        history.add("beta")
        history.add("alphabet")
        editor = Editor(history=history)
        editor.set("draft")
        editor.cursor = 2
        editor.key(Key("r", ctrl=True))
        editor.key(Key("a"))
        editor.key(Key("l"))
        self.assertEqual(editor.text, "alphabet")
        editor.key(Key("r", ctrl=True))
        self.assertEqual(editor.text, "alpha")
        editor.key(Key("esc"))
        self.assertEqual(editor.text, "draft")
        self.assertEqual(editor.cursor, 2)
        self.assertFalse(editor.searching)

    def test_undo_all_the_way_then_redo(self) -> None:
        editor = Editor()
        editor.set("start")
        first = editor.text
        rng = random.Random(10)
        for _ in range(30):
            kind = rng.randrange(5)
            if kind == 0:
                editor.key(Key(rng.choice("abc ")))
            elif kind == 1:
                editor.key(Key("backspace"))
            elif kind == 2:
                editor.key(Key("left"))
            elif kind == 3:
                editor.key(Key("right"))
            else:
                editor.insert(rng.choice(["x", "\n", "yz"]))
        last = editor.text
        self.assertNotEqual(first, last)
        while editor.undo():
            pass
        self.assertEqual(editor.text, first)
        while editor.redo():
            pass
        self.assertEqual(editor.text, last)

    def test_layout_does_not_split_a_wide_character_and_cursor_matches(self) -> None:
        editor = Editor()
        editor.set("a\u65e5b")
        editor.cursor = 0
        rows, row, col = editor.layout(10)
        self.assertEqual(rows, ["a\u65e5b"])
        self.assertEqual((row, col), (0, 0))
        for index, column in ((1, 1), (2, 3), (3, 4)):
            editor.cursor = index
            rows, row, col = editor.layout(10)
            self.assertEqual((row, col), (0, column))
        editor.cursor = 1
        rows, row, col = editor.layout(2)
        self.assertEqual(rows, ["a", "\u65e5", "b"])
        self.assertEqual((row, col), (1, 0))
        self.assertLessEqual(cells(rows[0]), 2)
        self.assertLessEqual(cells(rows[1]), 2)

        sample = "a" + FLAG + ACCENT + FAMILY + "\u65e5"
        editor.set(sample)
        editor.cursor = 0
        for width in range(1, 8):
            rows, row, col = editor.layout(width)
            self.assertEqual("".join(rows), sample)
            self.assertGreaterEqual(row, 0)
            self.assertLess(row, len(rows))
            self.assertGreaterEqual(col, 0)
            for piece in (FLAG, ACCENT, FAMILY, "\u65e5"):
                self.assertTrue(any(piece in line for line in rows), piece)

        editor.set("|" + FLAG + ACCENT + FAMILY + "|")
        editor.cursor = 1
        editor.key(Key("right"))
        self.assertEqual(editor.cursor, 1 + len(FLAG))
        editor.key(Key("right"))
        self.assertEqual(editor.cursor, 1 + len(FLAG) + len(ACCENT))
        editor.key(Key("right"))
        self.assertEqual(editor.cursor, 1 + len(FLAG) + len(ACCENT) + len(FAMILY))
        editor.key(Key("left"))
        self.assertEqual(editor.cursor, 1 + len(FLAG) + len(ACCENT))
        editor.set(ACCENT)
        editor.cursor = len(ACCENT)
        editor.key(Key("backspace"))
        self.assertEqual(editor.text, "")

    def test_a_long_paste_is_one_chip_and_is_sent_whole(self) -> None:
        editor = Editor()
        body = "\n".join(f"l{i}" for i in range(214))
        self.assertTrue(editor.key(Paste(body)))
        rows, _row, _col = editor.layout(80)
        self.assertTrue(any("[pasted 214 lines]" in line for line in rows))
        self.assertEqual(editor.text, body)
        editor.key(Key("z"))
        editor.key(Key("backspace"))
        self.assertEqual(editor.text, body)
        editor.key(Key("backspace"))
        self.assertEqual(editor.text, "")
        editor.key(Paste("hi"))
        self.assertEqual(editor.layout(20)[0], ["hi"])
        self.assertEqual(editor.take(), "hi")
        self.assertEqual(editor.text, "")

    def test_word_under_the_cursor(self) -> None:
        editor = Editor()
        editor.set("say @notes.md please")
        editor.cursor = 8
        self.assertEqual(editor.word_at(), (4, "@notes.md"))
        editor.cursor = len("say @notes.md")
        self.assertEqual(editor.word_at()[1], "@notes.md")
        editor.set("   ")
        editor.cursor = 1
        self.assertEqual(editor.word_at(), (1, ""))

    def test_one_megabyte_key_is_under_five_milliseconds(self) -> None:
        editor = Editor()
        editor.set("x" * 1_000_000)
        editor.cursor = 1_000_000
        gc.collect()
        gc.disable()
        try:
            start = time.perf_counter()
            handled = editor.key(Key("y"))
            elapsed = time.perf_counter() - start
        finally:
            gc.enable()
        self.assertTrue(handled)
        self.assertLess(elapsed, 0.005, f"{elapsed:.6f}s")
        self.assertEqual(len(editor.text), 1_000_001)
        self.assertTrue(editor.text.endswith("y"))

    def test_a_killed_draft_is_offered_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "drafts" / "thread"
            editor = Editor(draft=path)
            for ch in "hello":
                self.assertTrue(editor.key(Key(ch)))
                self.assertEqual(path.read_text(encoding="utf-8"), editor.text)
            del editor
            revived = Editor(draft=path)
            self.assertTrue(revived.recovered)
            self.assertEqual(revived.offer(), "hello")
            self.assertEqual(revived.text, "hello")
            self.assertEqual(revived.take(), "hello")
            self.assertFalse(path.exists())

    def test_resize_is_not_an_edit_but_up_uses_the_new_width(self) -> None:
        editor = Editor()
        editor.set("abcd")
        self.assertFalse(editor.key(Resize(10, 2)))
        editor.cursor = 3
        editor.key(Key("up"))
        self.assertEqual(editor.text, "abcd")
        self.assertEqual(editor.cursor, 1)
        _rows, row, col = editor.layout(2)
        self.assertEqual((row, col), (0, 1))


if __name__ == "__main__":
    unittest.main()
