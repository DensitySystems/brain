import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain_cli.contracts import (  # noqa: E402
    App, BrainError, Cancel, Canvas, DoneEvent, FailedEvent, Key, Message, Store, Style, TextEvent, cells, clean,
    settled,
)
from brain_cli.testing import FakeApp, FakeStore, FakeTerminal, fake_context, show  # noqa: E402


class Contracts(unittest.TestCase):
    def test_canvas_clips_and_keeps_wide_characters_whole(self) -> None:
        canvas = Canvas(2, 6)
        self.assertEqual(canvas.put(0, 0, "a\u65e5b"), 4)
        canvas.put(1, 5, "\u65e5")  # Half of it would hang over the edge.
        canvas.put(0, 4, "xyz", Style("error"))
        canvas.put(9, 0, "off")
        self.assertEqual(canvas.text(), "a\u65e5bxy\n")
        self.assertEqual(cells("a\u65e5e\u0301"), 4)

    def test_combining_marks_join(self) -> None:
        canvas = Canvas(1, 4)
        canvas.put(0, 0, "e\u0301x")
        self.assertEqual(canvas.text(), "e\u0301x")

    def test_keys_round_trip(self) -> None:
        for text in ("a", "ctrl+g", "ctrl+alt+up", "shift+enter", "+"):
            self.assertEqual(str(Key.parse(text)), text)
        with self.assertRaises(ValueError):
            Key.parse("hyper+x")

    def test_clean(self) -> None:
        self.assertEqual(clean("a\x1b]0;x\x07\r\nb\tc"), "a]0;x\nb   c")

    def test_cancel_runs_hooks_once(self) -> None:
        seen = []
        cancel = Cancel()
        cancel.on_cancel(lambda: seen.append(1))
        cancel.cancel()
        cancel.cancel()
        cancel.on_cancel(lambda: seen.append(2))
        self.assertEqual(seen, [1, 2])

    def test_a_turn_with_fakes(self) -> None:
        context = fake_context("hello there", BrainError("busy", "Brain is busy.", retry=True))
        thread = context.store.new()
        context.store.append(thread, Message("you", "hi"))
        events = []
        for _ in range(2):
            context.turns.run(thread, None, Cancel(), events.append, lambda change: "no")
        self.assertEqual("".join(e.text for e in events if isinstance(e, TextEvent)), "hello there")
        self.assertIsInstance(events[-2], DoneEvent)
        self.assertIsInstance(events[-1], FailedEvent)
        self.assertEqual(context.store.find("last").title, "hi")

    def test_fakes_draw_and_type(self) -> None:
        class Hello:
            def draw(self, canvas: Canvas, app: FakeApp) -> None:
                canvas.put(0, 0, "hello")

        self.assertEqual(show(Hello(), FakeApp(), 1, 10), "hello")
        term = FakeTerminal()
        term.type("a \n")
        self.assertEqual([str(term.read(0)) for _ in range(3)], ["a", "space", "enter"])
        store: Store = FakeStore()
        self.assertEqual(store.list(), [])

    def test_the_fake_app_has_all_of_the_app(self) -> None:
        app = FakeApp()
        methods = [name for name in vars(App) if not name.startswith("_")]
        for name in [*App.__annotations__, *methods]:
            self.assertTrue(hasattr(app, name), name)
        self.assertEqual([settled("ask"), settled("write"), settled("read-only")], [None, "yes", "no"])


if __name__ == "__main__":
    unittest.main()
