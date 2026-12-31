"""Pickers for threads, folders and files.

PLAN.md section 10 has not written the lane 19 proofs. These tests hold the
title: a few letters find a thread, a folder or a file, on a list other
screens can embed, drawn against the fakes.
"""

from __future__ import annotations

import random
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain_cli.contracts import (  # noqa: E402
    BrainError, Canvas, Key, Message, Paste, Screen, Scroll, cells,
)
from brain_cli.screens.files import Files  # noqa: E402
from brain_cli.screens.folders import Folders, folder_choices, start_grok  # noqa: E402
from brain_cli.screens.threads import Threads  # noqa: E402
from brain_cli.testing import FakeApp, show  # noqa: E402
from brain_cli.ui.fuzzy import rank  # noqa: E402
from brain_cli.ui.listbox import ListBox  # noqa: E402


def _fits(canvas: Canvas) -> None:
    for line in canvas.text().split("\n"):
        if cells(line) > canvas.cols:
            raise AssertionError(f"wider than {canvas.cols}: {line!r}")


def _roles(canvas: Canvas) -> set[str]:
    return {style.role for row in canvas.grid for _ch, style in row}


class Fuzzy(unittest.TestCase):
    def test_empty_query_keeps_order_and_has_no_marks(self) -> None:
        self.assertEqual(rank("", ["b", "a"], str), [("b", []), ("a", [])])

    def test_a_few_letters_put_the_tight_name_first(self) -> None:
        names = ["snap.py", "app.py", "a_p_p.py", "readme"]
        order = [item for item, _marks in rank("app", names, str)]
        self.assertEqual(order[0], "app.py")
        self.assertEqual(set(order), {"app.py", "snap.py", "a_p_p.py"})
        self.assertEqual(rank("site", ["parasite", "site"], str)[0][0], "site")
        self.assertEqual(rank("read", ["already.py", "to_read.py"], str)[0][0], "to_read.py")

    def test_positions_are_the_letters_and_case_does_not_matter(self) -> None:
        self.assertEqual(rank("ab", ["a-b"], str)[0][1], [0, 2])
        self.assertEqual(rank("Fix", ["fix the login"], str)[0][1][:3], [0, 1, 2])
        self.assertEqual(rank("cafe", ["Café"], str)[0][1], [0, 1, 2, 3])
        self.assertEqual(rank("rf", ["readFile"], str)[0][1], [0, 4])
        self.assertEqual(rank("日", ["a日b"], str)[0][1], [1])

    def test_a_miss_is_absent(self) -> None:
        self.assertEqual(rank("zzz", ["abc", "zz"], str), [])
        self.assertEqual(rank("ab", [], str), [])

    def test_equal_scores_keep_the_original_order(self) -> None:
        self.assertEqual([item for item, _marks in rank("ab", ["abx", "aby"], str)], ["abx", "aby"])

    def test_random_queries_only_mark_a_real_subsequence(self) -> None:
        rng = random.Random(19)
        alphabet = "abc/_-XYZ"
        for _ in range(300):
            text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 24)))
            query = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 6)))
            found = rank(query, [text], str)
            folded = text.casefold()
            needle = query.casefold()
            if not found:
                self.assertFalse(_subsequence(needle, folded), (query, text))
                continue
            positions = found[0][1]
            self.assertEqual(positions, sorted(set(positions)))
            self.assertEqual("".join(folded[i] for i in positions), needle)

    def test_five_thousand_names_stay_quick(self) -> None:
        names = [f"dir{i // 20}/file{i:04}.py" for i in range(5000)]
        started = time.perf_counter()
        found = rank("file1234", names, str)
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 0.5)
        self.assertEqual(found[0][0], "dir61/file1234.py")


class List(unittest.TestCase):
    def test_keys_move_filter_and_leave_enter_and_esc(self) -> None:
        box = ListBox(["alpha", "beta", "album"])
        self.assertTrue(box.key(Key("l")))
        self.assertEqual(box.query, "l")
        self.assertEqual([item for item, _marks in box.ranked()], ["alpha", "album"])
        self.assertTrue(box.key(Key("down")))
        self.assertEqual(box.current(), "album")
        self.assertTrue(box.key(Key("up")))
        self.assertEqual(box.current(), "alpha")
        self.assertFalse(box.key(Key("enter")))
        self.assertTrue(box.key(Key("backspace")))
        self.assertEqual(box.query, "")
        self.assertTrue(box.key(Paste("be")))
        self.assertEqual(box.current(), "beta")
        self.assertTrue(box.key(Key("esc")))
        self.assertEqual(box.query, "")
        self.assertFalse(box.key(Key("esc")))
        self.assertFalse(box.key(Key.parse("ctrl+c")))
        self.assertFalse(box.key(Key.parse("ctrl+q")))

    def test_home_end_page_and_wheel(self) -> None:
        box = ListBox([f"item{i:02}" for i in range(30)])
        canvas = Canvas(8, 40)
        box.draw(canvas, 0, 0, 8, 40, title="Items")
        box.key(Key("end"))
        box.draw(canvas, 0, 0, 8, 40, title="Items")
        text = canvas.text()
        self.assertIn("item29", text)
        self.assertNotIn("item00", text)
        box.key(Key("home"))
        self.assertEqual(box.current(), "item00")
        box.key(Key("pagedown"))
        self.assertEqual(box.current(), "item06")
        box.key(Scroll(-1))
        self.assertEqual(box.current(), "item05")
        _fits(canvas)

    def test_draw_marks_the_match_and_the_selected_row(self) -> None:
        box = ListBox(["app.py", "snap.py"])
        box.key(Key("a"))
        canvas = Canvas(6, 40)
        box.draw(canvas, 0, 0, 6, 40, title="Files")
        self.assertIn("accent", _roles(canvas))
        self.assertIn("select", _roles(canvas))
        self.assertIn("> app.py", canvas.text())
        self.assertIn("filter: a", canvas.text())
        box.key(Key("z"))
        box.draw(canvas, 0, 0, 6, 20, title="Files")
        self.assertIn("Nothing matches", canvas.text())
        self.assertNotIn("app.py", canvas.text())
        _fits(canvas)

    def test_a_tiny_window_does_not_break(self) -> None:
        box = ListBox(["one"])
        canvas = Canvas(1, 3)
        box.draw(canvas, 0, 0, 1, 3, title="Threads")
        _fits(canvas)
        self.assertTrue(canvas.text().strip())


class ThreadsScreen(unittest.TestCase):
    def setUp(self) -> None:
        self.app = FakeApp()
        self.login = self._add("Fix the login")
        self.other = self._add("Write the readme")

    def _add(self, text: str) -> object:
        thread = self.app.context.store.new()
        self.app.context.store.append(thread, Message("you", text))
        thread.updated = 1_767_000_000 + len(text)
        return thread

    def test_a_few_letters_open_that_thread(self) -> None:
        screen = Threads()
        self.assertIsInstance(screen, Screen)
        screen.enter(self.app)
        for ch in "login":
            self.assertTrue(screen.key(Key(ch), self.app))
        canvas = Canvas(12, 40)
        screen.draw(canvas, self.app)
        text = canvas.text()
        self.assertIn("Fix the login", text)
        self.assertNotIn("readme", text)
        _fits(canvas)
        before = list(self.app.calls)
        screen.draw(Canvas(12, 40), self.app)
        screen.draw(Canvas(12, 40), self.app)
        self.assertEqual(self.app.calls, before)
        self.assertTrue(screen.key(Key("enter"), self.app))
        self.assertEqual(self.app.calls, [("pop", None), ("open_thread", self.login.id)])
        self.assertIs(self.app.thread, self.login)

    def test_esc_goes_back_and_ctrl_n_starts_a_thread(self) -> None:
        screen = Threads()
        screen.enter(self.app)
        screen.key(Key("x"), self.app)
        self.assertTrue(screen.key(Key("esc"), self.app))
        self.assertEqual(self.app.calls, [])
        self.assertTrue(screen.key(Key("esc"), self.app))
        self.assertEqual(self.app.calls, [("pop", None)])
        screen.enter(self.app)
        self.app.thread.folder = "/work"
        self.assertTrue(screen.key(Key.parse("ctrl+n"), self.app))
        self.assertEqual(self.app.calls[-1][0], "open_thread")
        self.assertEqual(self.app.thread.folder, "/work")
        self.assertEqual(screen.hints(self.app)[0], ("enter", "open"))
        self.assertFalse(screen.tick(self.app))

    def test_nothing_saved_and_a_store_error_are_sentences(self) -> None:
        app = FakeApp()
        screen = Threads()
        screen.enter(app)
        self.assertIn("No threads yet.", show(screen, app, 8, 40))
        app.context.store.list = lambda *args, **kwargs: (_ for _ in ()).throw(
            BrainError("storage", "Could not read threads.")
        )
        screen.enter(app)
        self.assertIn("Could not read threads.", show(screen, app, 8, 40))

    def test_forty_columns_keeps_the_title_on_screen(self) -> None:
        screen = Threads()
        screen.enter(self.app)
        canvas = Canvas(8, 40)
        screen.draw(canvas, self.app)
        self.assertIn("Threads", canvas.text())
        self.assertIn("Fix the login", canvas.text())
        _fits(canvas)


class FoldersScreen(unittest.TestCase):
    def test_projects_and_the_open_folder_skip_hidden_names(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            cwd = root / "here"
            projects = root / "projects"
            cwd.mkdir()
            projects.mkdir()
            (projects / "site").mkdir()
            (projects / ".secret").mkdir()
            (projects / "notes.txt").write_text("x", encoding="utf-8")
            (cwd / "pkg").mkdir()
            rows, warning = folder_choices(cwd, str(projects))
            titles = [row.title for row in rows]
            self.assertTrue(titles[0].startswith("this folder"))
            self.assertIn("site", titles)
            self.assertIn("pkg", titles)
            self.assertNotIn(".secret", titles)
            self.assertNotIn("notes.txt", titles)
            self.assertEqual(warning, "")
            _rows, missing = folder_choices(cwd, str(root / "missing"))
            self.assertIn("missing", missing)

    def test_enter_opens_the_folder_a_few_letters_found(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            cwd = root / "here"
            projects = root / "projects"
            cwd.mkdir()
            (projects / "site").mkdir(parents=True)
            app = FakeApp()
            app.context.cwd = cwd
            app.context.settings.set("projects.dir", str(projects))
            screen = Folders()
            screen.enter(app)
            for ch in "site":
                screen.key(Key(ch), app)
            canvas = Canvas(12, 40)
            screen.draw(canvas, app)
            self.assertIn("> site", canvas.text())
            self.assertEqual(screen.box.current().title, "site")
            _fits(canvas)
            screen.key(Key("enter"), app)
            self.assertEqual(app.calls[0], ("pop", None))
            self.assertEqual(app.calls[1][0], "open_folder")
            self.assertTrue(app.calls[1][1].endswith("site"))

    def test_grok_starts_there_and_a_missing_grok_does_not(self) -> None:
        app = FakeApp()
        app.context.settings.set("projects.open", "grok")
        screen = Folders()
        screen.enter(app, items=[_choice()])
        with mock.patch("brain_cli.screens.folders.start_grok", return_value="") as launch:
            screen.key(Key("enter"), app)
        launch.assert_called_once()
        self.assertNotIn("open_folder", [name for name, _arg in app.calls])
        app.calls.clear()
        with mock.patch("brain_cli.screens.folders.start_grok", return_value="grok is not on PATH."):
            screen.key(Key("enter"), app)
        self.assertEqual(app.message, "grok is not on PATH.")
        self.assertEqual(app.calls, [])

    def test_start_grok_is_a_sentence_when_it_is_missing(self) -> None:
        with mock.patch("brain_cli.screens.folders.shutil.which", return_value=None):
            self.assertEqual(start_grok("/work"), "grok is not on PATH.")
        with (
            mock.patch("brain_cli.screens.folders.shutil.which", return_value="/usr/bin/grok"),
            mock.patch("brain_cli.screens.folders.os.chdir") as chdir,
            mock.patch("brain_cli.screens.folders.os.execvp") as execvp,
        ):
            self.assertEqual(start_grok("/work"), "")
        chdir.assert_called_once_with("/work")
        execvp.assert_called_once_with("/usr/bin/grok", ["/usr/bin/grok", "--cwd", "/work"])

    def test_settings_match_the_plan(self) -> None:
        from brain_cli.screens.folders import SETTINGS

        found = {row.key: row for row in SETTINGS}
        self.assertEqual(found["projects.dir"].default, "none")
        self.assertEqual(found["projects.open"].default, "brain")
        self.assertEqual(found["projects.open"].choices, ("brain", "grok"))
        self.assertFalse(Threads().tick(FakeApp()))


class FilesScreen(unittest.TestCase):
    def test_no_folder_is_a_sentence_and_esc_goes_back(self) -> None:
        app = FakeApp()
        screen = Files()
        screen.enter(app)
        canvas = Canvas(8, 40)
        screen.draw(canvas, app)
        self.assertIn("No folder is open.", canvas.text())
        _fits(canvas)
        self.assertFalse(screen.key(Key.parse("ctrl+c"), app))
        self.assertTrue(screen.key(Key("esc"), app))
        self.assertEqual(app.calls, [("pop", None)])

    def test_a_few_letters_attach_the_file(self) -> None:
        app = FakeApp()
        app.workspace = _Workspace(["src/app.py", "src/snap.py", "readme.md"])
        app.draft = _Draft()
        screen = Files()
        screen.enter(app)
        for ch in "app":
            screen.key(Key(ch), app)
        canvas = Canvas(10, 40)
        screen.draw(canvas, app)
        text = canvas.text()
        self.assertIn("src/app.py", text)
        self.assertNotIn("readme", text)
        self.assertIn("accent", _roles(canvas))
        _fits(canvas)
        before = list(app.calls)
        screen.draw(canvas, app)
        self.assertEqual(app.calls, before)
        screen.key(Key("enter"), app)
        self.assertEqual(app.draft.text, "@src/app.py")
        self.assertEqual(app.calls, [("pop", None)])
        self.assertEqual(screen.hints(app)[0], ("enter", "attach"))
        self.assertFalse(screen.tick(app))

    def test_without_a_draft_the_path_is_still_said(self) -> None:
        app = FakeApp()
        app.workspace = _Workspace(["notes.txt"])
        screen = Files()
        screen.enter(app)
        screen.key(Key("enter"), app)
        self.assertEqual(app.message, "notes.txt")
        self.assertEqual(app.calls, [("pop", None)])

    def test_a_workspace_error_is_the_empty_line(self) -> None:
        app = FakeApp()

        class Broken:
            root = Path(".")

            def files(self) -> list[str]:
                raise BrainError("usage", "That folder could not be read.")

        app.workspace = Broken()
        screen = Files()
        screen.enter(app)
        self.assertIn("That folder could not be read.", show(screen, app, 8, 40))

    def test_an_empty_folder_says_so(self) -> None:
        app = FakeApp()
        app.workspace = _Workspace([])
        screen = Files()
        screen.enter(app)
        self.assertIn("No files yet.", show(screen, app, 8, 40))


class _Draft:
    def __init__(self) -> None:
        self.text = ""

    def insert(self, text: str) -> None:
        self.text += text


class _Workspace:
    def __init__(self, names: list[str]) -> None:
        self.root = Path(".")
        self._names = names

    def files(self) -> list[str]:
        return list(self._names)


def _choice():
    from brain_cli.screens.folders import FolderChoice

    return FolderChoice("site", "/work/site")


def _subsequence(needle: str, text: str) -> bool:
    start = 0
    for ch in needle:
        start = text.find(ch, start)
        if start < 0:
            return False
        start += 1
    return True


if __name__ == "__main__":
    unittest.main()
