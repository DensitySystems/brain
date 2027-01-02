"""The chat screen.

PLAN.md section 10 has not written lane 17's proofs, so the spec was the title:
the answer appears as it is written, and lines already on screen stay put.
The seven tests named below are those behaviours from sections 3 and 7.
The four after them are what every screen owes the app: a pure draw, a key it
does not use handed back, a quiet tick, and hints as pairs.
"""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain_cli.contracts import (  # noqa: E402
    BrainError, Canvas, Change, ChangeEvent, DoneEvent, FailedEvent, Key, Message, Paste, Reply, ResetEvent,
    Scroll, StatusEvent, StepEvent, TextEvent, cells,
)
from brain_cli.screens._chat_layout import render_message, visible_answer, wrap_line  # noqa: E402
from brain_cli.screens.chat import SCREEN, Chat  # noqa: E402
from brain_cli.testing import FakeApp, show  # noqa: E402

GOLDEN = Path(__file__).resolve().parent / "golden" / "chat" / "settled.txt"


def frame(screen: Chat, app: FakeApp, rows: int = 24, cols: int = 80) -> str:
    canvas = Canvas(rows, cols)
    screen.draw(canvas, app)
    return canvas.text()


class ChatScreen(unittest.TestCase):
    def setUp(self) -> None:
        self.app = FakeApp()
        self.screen = Chat()
        self.screen.enter(self.app)

    def type(self, text: str) -> None:
        for ch in text:
            if ch == "\n":
                self.screen.key(Key("enter", shift=True), self.app)
            elif ch == " ":
                self.screen.key(Key("space"), self.app)
            else:
                self.screen.key(Key(ch), self.app)

    def test_screen_is_the_chat_class(self) -> None:
        self.assertIs(SCREEN, Chat)
        self.assertEqual(Chat.name, "chat")

    def test_the_answer_appears_as_it_is_written(self) -> None:
        self.screen.note(TextEvent("Hel"))
        first = frame(self.screen, self.app)
        self.assertIn("Hel", first)
        self.assertNotIn("Hello", first)
        self.screen.note(TextEvent("lo"))
        second = frame(self.screen, self.app)
        self.assertIn("Hello", second)
        self.screen.note(DoneEvent(Reply("Hello there")))
        settled = frame(self.screen, self.app)
        self.assertIn("Hello there", settled)
        self.assertNotIn("Hello\n", settled)

    def test_finished_lines_and_the_draft_do_not_jump(self) -> None:
        self.screen.note(TextEvent("The bug is in the parser.\n"))
        before = frame(self.screen, self.app, 30, 80).split("\n")
        self.screen.note(TextEvent("It skips the last token when the line is long enough to wrap here."))
        after = frame(self.screen, self.app, 30, 80).split("\n")
        self.assertEqual(before[0], after[0])
        parser = next(index for index, line in enumerate(before) if "parser" in line)
        self.assertIn("parser", after[parser])
        draft = next(index for index, line in enumerate(before) if line.startswith(">"))
        self.assertTrue(after[draft].startswith(">"))
        self.assertEqual(before[draft - 1], after[draft - 1])
        done = "The bug is in the parser.\n"
        more = done + "It skips the last token."
        head = render_message(done, 40)
        full = render_message(more, 40)
        self.assertEqual(full[:len(head)], head)

    def test_reset_hides_tool_talk_and_status_is_not_the_answer(self) -> None:
        self.app.busy = True
        self.screen.note(StatusEvent("queued, 2 ahead"))
        self.assertIn("queued, 2 ahead", frame(self.screen, self.app))
        self.screen.note(TextEvent("The bug is"))
        self.assertIn("The bug is", frame(self.screen, self.app))
        self.assertNotIn("queued", frame(self.screen, self.app))
        self.screen.note(ResetEvent())
        self.assertNotIn("The bug is", frame(self.screen, self.app))
        self.screen.note(TextEvent("Look.\nTOOL read app.py\n"))
        self.screen.note(TextEvent("<<<FILE>>>\nsecret body\n<<<END>>>\n"))
        self.screen.note(TextEvent("Done now."))
        shown = frame(self.screen, self.app)
        self.assertIn("Look.", shown)
        self.assertIn("Done now.", shown)
        self.assertNotIn("TOOL", shown)
        self.assertNotIn("secret", shown)
        self.assertNotIn("<<<", shown)
        self.screen.note(DoneEvent(Reply("Look.\nDone now.")))
        settled = frame(self.screen, self.app)
        self.assertIn("Done now.", settled)
        self.assertNotIn("queued", settled)
        self.assertNotIn("TOOL", settled)
        self.assertEqual(visible_answer("See\nTOOL list .\nNext"), "See\nNext")

    def test_generating_image_stays_on_the_open_chat(self) -> None:
        self.app.busy = True
        self.app.thread.messages.append(Message("you", "Make a picture of a red square."))
        self.screen.note(StatusEvent("Generating image"))
        shown = frame(self.screen, self.app)
        self.assertIn("Generating image", shown)
        self.assertIn("Make a picture of a red square.", shown)
        self.assertIn("New thread", shown)
        self.assertNotIn("closed", shown)
        self.screen._wait_from = self.screen.clock() - 2
        self.assertTrue(self.screen.tick(self.app))
        later = frame(self.screen, self.app)
        self.assertIn("Generating image 2s", later)
        self.assertIn("Make a picture of a red square.", later)
        self.assertFalse(any(name == "pop" for name, _rest in self.app.calls))

    def test_generating_image_shows_the_saved_file_beside_it(self) -> None:
        self.app.busy = True
        self.app.thread.messages.append(Message("brain", "Here is the image.\nImage: /tmp/red-square.png"))
        self.screen.note(StatusEvent("Generating image"))
        shown = frame(self.screen, self.app)
        self.assertIn("Generating image", shown)
        self.assertIn("File: /tmp/red-square.png", shown)

    def test_steps_fold_and_unfold(self) -> None:
        self.screen.note(StepEvent("read app.py"))
        self.screen.note(StepEvent("list ."))
        self.screen.note(StepEvent("read main.py", failed=True))
        folded = frame(self.screen, self.app)
        self.assertIn("3 steps", folded)
        self.assertNotIn("read app.py", folded)
        self.assertTrue(self.screen.key(Key("o", ctrl=True), self.app))
        open_ = frame(self.screen, self.app)
        self.assertIn("read app.py", open_)
        self.assertIn("list .", open_)
        self.assertIn("read main.py", open_)
        self.screen.key(Key("o", ctrl=True), self.app)
        self.assertIn("3 steps", frame(self.screen, self.app))
        fresh = Chat()
        self.app.context.settings.set("screen.fold_steps", False)
        fresh.enter(self.app)
        fresh.note(StepEvent("read app.py"))
        fresh.note(StepEvent("list ."))
        self.assertIn("read app.py", frame(fresh, self.app))

    def test_messages_typed_while_busy_can_be_taken_back(self) -> None:
        recalled: list[str] = []
        self.app.recall = lambda: recalled.append("yes")  # type: ignore[attr-defined]
        self.app.busy = True
        self.screen._set_draft(self.app, "first")
        self.screen.key(Key("enter"), self.app)
        self.screen._set_draft(self.app, "second")
        self.screen.key(Key("enter"), self.app)
        shown = frame(self.screen, self.app)
        self.assertIn("queued first", shown)
        self.assertIn("queued second", shown)
        self.assertEqual([call[1] for call in self.app.calls if call[0] == "send"], ["first", "second"])
        self.screen.key(Key("up"), self.app)
        self.assertEqual(recalled, ["yes"])
        self.assertEqual(self.screen._draft(self.app), "second")
        self.assertNotIn("queued second", frame(self.screen, self.app))
        self.assertIn("queued first", frame(self.screen, self.app))

    def test_esc_twice_restores_or_clears(self) -> None:
        self.type("keep me")
        self.screen.key(Key("esc"), self.app)
        self.screen.key(Key("esc"), self.app)
        self.assertEqual(self.screen._draft(self.app), "")
        self.screen.key(Key("up"), self.app)
        self.assertEqual(self.screen._draft(self.app), "keep me")
        self.screen._set_draft(self.app, "")
        self.screen._set_draft(self.app, "earlier one")
        self.screen.key(Key("enter"), self.app)
        self.screen.key(Key("esc"), self.app)
        self.screen.key(Key("esc"), self.app)
        self.assertEqual(self.screen._draft(self.app), "earlier one")
        self.app.busy = True
        self.screen.key(Key("esc"), self.app)
        self.assertEqual(self.app.calls[-1], ("stop", None))

    def test_fast_narrow_and_a_long_thread(self) -> None:
        canvas = Canvas(60, 200)
        started = time.perf_counter()
        self.screen.note(TextEvent("Hello"))
        self.screen.draw(canvas, self.app)
        self.assertLess(time.perf_counter() - started, 0.05)
        self.assertIn("Hello", canvas.text())
        times = []
        for _ in range(30):
            started = time.perf_counter()
            self.screen.key(Key("a"), self.app)
            self.screen.draw(Canvas(60, 200), self.app)
            times.append(time.perf_counter() - started)
        times.sort()
        self.assertLess(times[28], 0.016)
        narrow = Canvas(16, 40)
        self.screen.note(TextEvent("word " * 80))
        self.screen.draw(narrow, self.app)
        self.assertEqual(len(narrow.grid[0]), 40)
        self.assertIn("word", narrow.text())
        for line in narrow.text().split("\n"):
            self.assertLessEqual(cells(line), 40)
        thread = self.app.thread
        thread.messages = [Message("you" if index % 2 == 0 else "brain", f"line {index}") for index in range(10000)]
        started = time.perf_counter()
        self.screen.enter(self.app)
        shown = frame(self.screen, self.app, 60, 200)
        self.assertLess(time.perf_counter() - started, 0.3)
        self.assertIn("line 9999", shown)

    def test_draw_twice_changes_nothing(self) -> None:
        self.screen.note(TextEvent("Hello\n"))
        self.type("hi")
        calls = list(self.app.calls)
        message, busy = self.app.message, self.app.busy
        texts = [item.text for item in self.app.thread.messages]
        first = frame(self.screen, self.app)
        second = frame(self.screen, self.app)
        self.assertEqual(first, second)
        self.assertEqual(self.app.calls, calls)
        self.assertEqual(self.app.message, message)
        self.assertEqual(self.app.busy, busy)
        self.assertEqual([item.text for item in self.app.thread.messages], texts)

    def test_a_key_it_does_not_use_is_refused(self) -> None:
        self.assertFalse(self.screen.key(Key("f5"), self.app))
        self.assertFalse(self.screen.key(Key("c", ctrl=True), self.app))
        self.assertFalse(self.screen.key(Key("p", ctrl=True), self.app))
        self.assertFalse(self.screen.key(Key("g", ctrl=True), self.app))
        self.assertFalse(self.screen.key(Key("tab", shift=True), self.app))
        self.assertFalse(self.screen.key(Key("f1"), self.app))
        self.assertFalse(self.screen.key(Key("?"), self.app))
        self.type("x")
        self.assertTrue(self.screen.key(Key("?"), self.app))
        self.assertEqual(self.screen._draft(self.app), "x?")

    def test_tick_asks_for_a_redraw_only_when_something_moved(self) -> None:
        self.assertFalse(self.screen.tick(self.app))
        self.app.busy = True
        self.assertFalse(self.screen.tick(self.app))
        self.screen._wait_from = self.screen.clock() - 2
        self.assertTrue(self.screen.tick(self.app))
        self.assertIn("thinking 2s", frame(self.screen, self.app))
        self.screen._esc_at = self.screen.clock() - 1
        self.app.busy = False
        self.assertTrue(self.screen.tick(self.app))
        self.assertEqual(self.app.calls[-1], ("pop", None))

    def test_hints_are_key_and_label_pairs(self) -> None:
        pairs = self.screen.hints(self.app)
        self.assertTrue(pairs)
        for key, label in pairs:
            self.assertIsInstance(key, str)
            self.assertIsInstance(label, str)
            self.assertTrue(key and label)
        self.assertIn(("enter", "send"), pairs)
        self.app.busy = True
        self.assertEqual(self.screen.hints(self.app), [("esc", "stop")])

    def test_enter_sends_and_a_slash_or_bang_does_not(self) -> None:
        self.screen._set_draft(self.app, "hello")
        self.screen.key(Key("enter"), self.app)
        self.assertEqual(self.app.calls[-1], ("send", "hello"))
        self.assertIn("hello", frame(self.screen, self.app))
        self.screen._set_draft(self.app, "//not a command")
        self.screen.key(Key("enter"), self.app)
        self.assertEqual(self.app.calls[-1], ("send", "/not a command"))
        self.screen._set_draft(self.app, "/nope")
        self.screen.key(Key("enter"), self.app)
        self.assertEqual(self.app.message, "No command /nope.")
        self.assertFalse(any(call[0] == "send" and call[1] == "/nope" for call in self.app.calls))
        self.screen._set_draft(self.app, "!ls")
        self.screen.key(Key("enter"), self.app)
        self.assertIn("Enter again", self.app.message)
        self.assertEqual(self.screen._draft(self.app), "!ls")
        self.screen.key(Key("enter"), self.app)
        self.assertFalse(any(call[0] == "send" and str(call[1]).startswith("!") for call in self.app.calls))
        self.assertIn("tools on this computer", self.app.message)

    def test_scroll_stays_when_more_arrives_and_end_follows(self) -> None:
        self.screen.note(TextEvent("\n".join(f"line {index}" for index in range(80))))
        frame(self.screen, self.app, 20, 80)
        self.screen.key(Key("pageup"), self.app)
        before = frame(self.screen, self.app, 20, 80).split("\n")
        self.screen.note(TextEvent("\nbrand new bottom"))
        after = frame(self.screen, self.app, 20, 80).split("\n")
        held = next(index for index, line in enumerate(before) if "line " in line)
        self.assertEqual(before[held], after[held])
        self.screen.key(Key("end"), self.app)
        self.assertIn("brand new bottom", frame(self.screen, self.app, 20, 80))

    def test_a_change_is_one_line_and_a_failure_can_be_retried(self) -> None:
        self.screen.note(ChangeEvent(Change("app.py", "a\n", "b\n"), False))
        self.screen.note(ChangeEvent(Change("app.py", "a\n", "b\n"), True))
        shown = frame(self.screen, self.app)
        self.assertIn("wants to write app.py", shown)
        self.assertIn("wrote app.py", shown)
        self.screen.note(FailedEvent(BrainError("down", "Brain is down right now.", "brain status")))
        self.assertIn("Brain is down right now.", frame(self.screen, self.app))
        self.screen.key(Key("enter"), self.app)
        self.assertEqual(self.app.calls[-1], ("retry", None))

    def test_wrap_keeps_a_wide_character_whole(self) -> None:
        lines = wrap_line("a" + "\u65e5" * 5, 3)
        self.assertGreater(len(lines), 1)
        for line in lines:
            self.assertLessEqual(cells(line), 3)
        self.assertEqual("".join(lines), "a" + "\u65e5" * 5)

    def test_settled_frame_matches_the_golden(self) -> None:
        self.app.thread.title = "Parser bug"
        self.screen.note(TextEvent("The bug is in the parser.\n"))
        self.screen.note(DoneEvent(Reply("The bug is in the parser.\n")))
        self.screen._set_draft(self.app, "next")
        got = frame(self.screen, self.app, 12, 48)
        self.assertEqual(got + "\n", GOLDEN.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
