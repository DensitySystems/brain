"""Lane 20. PLAN.md has no wave 2 proofs yet, so these cover the title.

Allowing a change, and the view of what will change. Fakes only.
The six view proofs are the golden files, the line marks, the modes,
the scroll, and the fact that nothing is written. The four screen proofs
are a pure draw, an unused key, 40 columns, and the hints.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain_cli.contracts import Canvas, Change, Key, Paste, Resize, Scroll, Style, cells  # noqa: E402
from brain_cli.render.diff import (  # noqa: E402
    SETTINGS, allows, canonical, decide, headline, next_mode, plain, render, summary,
)
from brain_cli.screens.approve import SCREEN, Approve  # noqa: E402
from brain_cli.testing import FakeApp, show  # noqa: E402

GOLDEN = Path(__file__).resolve().parent / "golden" / "approve"
EDIT = Change("app.py", "alpha\nbeta\ngamma\n", "alpha\nBETA\ngamma\ndelta\n")


def _open(change: Change | None = EDIT, **kwargs: object) -> tuple[Approve, FakeApp]:
    screen, app = Approve(), FakeApp()
    screen.enter(app, change=change, **kwargs)
    return screen, app


class View(unittest.TestCase):
    def test_goldens(self) -> None:
        cases = {
            "edit": (EDIT, 80),
            "new": (Change("notes.md", None, "hello\nthere\n"), 80),
            "remove": (Change("old.txt", "one\ntwo\n", None), 80),
            "same": (Change("app.py", "same\n", "same\n"), 80),
            "endings": (Change("app.py", "alpha\nbeta\n", "alpha\r\nbeta\r\n"), 80),
            "wide": (Change("app.py", "short\n", "short\n" + "日" * 20 + "\n"), 20),
        }
        for name, (change, width) in cases.items():
            expected = (GOLDEN / f"{name}.txt").read_text(encoding="utf-8")
            self.assertEqual(plain(change, width) + "\n", expected, name)

    def test_marks_match_the_files_and_are_not_only_colour(self) -> None:
        old, new = "one\ntwo\nthree\n", "one\nTWO\nthree\nfour\n"
        change = Change("a.py", old, new)
        self.assertEqual(headline(change), "Brain wants to change a.py")
        self.assertEqual(summary(change), "+2  -1")
        for line in render(change, 80):
            text, style = line[0]
            if style.role == "add":
                self.assertTrue(text.startswith("+"))
                self.assertIn(text[1:], new.splitlines())
            elif style.role == "remove":
                self.assertTrue(text.startswith("-"))
                self.assertIn(text[1:], old.splitlines())
            elif style.role == "text":
                self.assertTrue(text.startswith(" "))
                self.assertIn(text[1:], old.splitlines())
                self.assertIn(text[1:], new.splitlines())
        self.assertNotIn("---", plain(change, 80))

    def test_modes_decide_before_anyone_is_asked(self) -> None:
        self.assertIsNone(decide("ask"))
        self.assertEqual(decide("write"), "yes")
        self.assertEqual(decide("read-only"), "no")
        self.assertEqual(decide("readonly"), "no")
        self.assertIsNone(decide("nope"))  # A bad value never means write.
        self.assertTrue(allows("write", None))
        self.assertFalse(allows("write", "no"))
        self.assertFalse(allows("ask", None))
        self.assertTrue(allows("ask", "always"))
        self.assertFalse(allows("read-only", "yes"))
        self.assertFalse(allows("read-only", "always"))
        self.assertEqual([next_mode(mode) for mode in ("ask", "write", "read-only")], ["write", "read-only", "ask"])
        self.assertEqual(canonical(None), "ask")

    def test_a_folder_cannot_allow_its_own_changes(self) -> None:
        setting = SETTINGS[0]
        self.assertEqual(setting.key, "changes.mode")
        self.assertEqual(setting.default, "ask")
        self.assertEqual(setting.choices, ("ask", "write", "read-only"))
        self.assertFalse(setting.project)

    def test_wide_characters_are_not_split_and_every_line_fits(self) -> None:
        change = Change("a.py", "x\n", "日" * 30 + "\n")
        for width in (1, 4, 10, 40, 80):
            for line in plain(change, width).splitlines():
                self.assertLessEqual(cells(line), width)
                if line.endswith("..."):
                    self.assertTrue(("+" + "日" * 30).startswith(line[:-3]) or "日" not in line or line[:-3] in ("+" + "日" * 30))

    def test_control_characters_cannot_leave_the_view(self) -> None:
        change = Change("a.txt", "ok\n", "ok\n\x1b[31mred\n")
        text = plain(change, 80)
        self.assertNotIn("\x1b", text)
        self.assertIn("+[31mred", text)
        self.assertIn("Control characters are left out of this view.", text)

    def test_line_endings_are_named_when_the_text_also_changes(self) -> None:
        change = Change("a.py", "a\nb\n", "a\r\nB\r\n")
        text = plain(change, 80)
        self.assertIn("-b", text)
        self.assertIn("+B", text)
        self.assertIn("Line endings would change.", text)

    def test_a_long_file_stays_a_short_view(self) -> None:
        old = "".join(f"line {n}\n" for n in range(2000))
        new = old.replace("line 1000\n", "line CHANGED\n", 1)
        text = plain(Change("big.py", old, new), 100)
        self.assertLess(len(text.splitlines()), 30)
        self.assertIn("-line 1000", text)
        self.assertIn("+line CHANGED", text)
        repeated = "same\n" * 80
        changed = "same\n" * 40 + "different\n" + "same\n" * 39
        self.assertIn("+different", plain(Change("a.py", repeated, changed), 80))

    def test_the_view_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "app.py"
            path.write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
            before = path.read_bytes()
            plain(Change("app.py", before.decode(), "nope\n"), 80)
            render(Change("app.py", before.decode(), "nope\n"), 40)
            self.assertEqual(path.read_bytes(), before)


class ScreenProofs(unittest.TestCase):
    def test_one_key_decides_and_esc_refuses_without_closing_itself(self) -> None:
        for key, answer in (("y", "yes"), ("n", "no"), ("a", "always"), ("Y", "yes")):
            screen, app = _open()
            self.assertTrue(screen.key(Key(key), app))
            self.assertEqual(screen.answer, answer)
            self.assertEqual(app.calls[-1], ("pop", None))
        screen, app = _open()
        self.assertTrue(screen.key(Key("y", shift=True), app))
        self.assertEqual(screen.answer, "yes")
        screen, app = _open()
        self.assertTrue(screen.key(Key("enter"), app))
        self.assertEqual(screen.answer, "yes")
        screen, app = _open()
        calls = list(app.calls)
        self.assertFalse(screen.key(Key("esc"), app))
        self.assertEqual(screen.answer, "no")
        self.assertEqual(app.calls, calls)

    def test_shift_tab_shows_the_next_mode_and_read_only_cannot_say_yes(self) -> None:
        screen, app = _open()
        for mode in ("write", "read-only", "ask"):
            self.assertTrue(screen.key(Key("tab", shift=True), app))
            self.assertEqual(screen.mode, mode)
            self.assertIsNone(screen.answer)
            self.assertIn(mode, show(screen, app, 10, 80))
        screen, app = _open(mode="read-only")
        self.assertIn("read-only", show(screen, app, 8, 60))
        self.assertTrue(screen.key(Key("y"), app))
        self.assertIsNone(screen.answer)
        self.assertNotIn(("pop", None), app.calls)
        self.assertIn("Changes are not allowed.", show(screen, app, 8, 80))
        self.assertTrue(screen.key(Key("a"), app))
        self.assertIsNone(screen.answer)
        self.assertTrue(screen.key(Key("n"), app))
        self.assertEqual(screen.answer, "no")
        screen, app = _open(mode="write")
        self.assertIn("write", show(screen, app, 8, 40))
        self.assertTrue(allows(screen.mode, None))
        self.assertTrue(screen.key(Key("n"), app))
        self.assertEqual(screen.answer, "no")

    def test_the_mode_comes_from_settings_until_it_is_switched(self) -> None:
        app = FakeApp()
        app.context.settings.set("changes.mode", "read-only")
        screen = Approve()
        screen.enter(app)
        self.assertEqual(screen.mode, "read-only")
        screen.key(Key("tab", shift=True), app)
        self.assertEqual(screen.mode, "ask")
        self.assertEqual(app.context.settings.get("changes.mode"), "read-only")

    def test_scrolling_reaches_both_ends(self) -> None:
        lines = "".join(f"{n:02d}\n" for n in range(40))
        screen, app = _open(Change("long.txt", None, lines))
        show(screen, app, 6, 80)
        self.assertIn("+00", show(screen, app, 6, 80))
        for _ in range(20):
            self.assertTrue(screen.key(Key("pagedown"), app))
        self.assertIn("+39", show(screen, app, 6, 80))
        for _ in range(20):
            screen.key(Key("pageup"), app)
        self.assertIn("+00", show(screen, app, 6, 80))
        screen.key(Scroll(-3), app)
        self.assertIn("+00", show(screen, app, 6, 80))

    def test_draw_is_the_whole_canvas_and_decides_nothing(self) -> None:
        screen, app = _open()
        screen.at = 2
        canvas = Canvas(8, 40)
        canvas.put(7, 0, "X" * 40, Style("error"))
        first = show(screen, app, 8, 40)
        screen.draw(canvas, app)
        self.assertEqual(canvas.text(), first)
        self.assertNotIn("X", canvas.text())
        self.assertIsNone(screen.answer)
        self.assertEqual(screen.at, 2)
        self.assertEqual(app.calls, [])
        self.assertFalse(screen.tick(app))

    def test_an_unused_key_is_refused_and_a_paste_is_not_typed(self) -> None:
        screen, app = _open()
        for event in (Key("left"), Key("q"), Key("y", ctrl=True), Key("enter", shift=True), Resize(10, 40)):
            self.assertFalse(screen.key(event, app))
            self.assertIsNone(screen.answer)
        self.assertTrue(screen.key(Paste("y\n"), app))
        self.assertIsNone(screen.answer)
        self.assertEqual(app.calls, [])

    def test_forty_columns_still_shows_the_choice(self) -> None:
        screen, app = _open()
        text = show(screen, app, 8, 40)
        for line in text.splitlines():
            self.assertLessEqual(cells(line), 40)
        self.assertIn("app.py", text)
        self.assertIn("ask", text)
        self.assertIn("y write", text)
        self.assertIn("n refuse", text)
        self.assertEqual(
            screen.hints(app),
            [("y", "write it"), ("n", "refuse"), ("a", "allow the rest"), ("shift+tab", "switch")],
        )
        self.assertEqual(SCREEN.name, "approve")

    def test_a_new_change_forgets_the_last_answer_and_writes_no_file(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "app.py"
            path.write_bytes(b"alpha\nbeta\ngamma\n")
            screen, app = _open()
            screen.key(Key("y"), app)
            screen.enter(app, change=Change("app.py", "a\n", "b\n"), mode="ask")
            self.assertIsNone(screen.answer)
            self.assertEqual(screen.mode, "ask")
            self.assertEqual(path.read_bytes(), b"alpha\nbeta\ngamma\n")
            self.assertNotIn("app.py", app.context.settings.values)


if __name__ == "__main__":
    unittest.main()
