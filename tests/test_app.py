"""Lane 13: the app loop. FakeTerminal only, no real screen."""

import json
import sys
import tempfile
import threading
import time
import tracemalloc
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain_cli.app import App  # noqa: E402
from brain_cli.contracts import (  # noqa: E402
    BrainError, Cancel, Canvas, DoneEvent, FailedEvent, Key, Reply, TextEvent,
)
from brain_cli.store import Store  # noqa: E402
from brain_cli.testing import FakeTerminal, fake_context  # noqa: E402


def wait_until(check, seconds: float = 2.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.001)
    return bool(check())


class Screen:
    def __init__(self, name: str, take: set[str] | None = None) -> None:
        self.name = name
        self.take = take if take is not None else set()
        self.keys: list[str] = []
        self.entered = 0

    def enter(self, app: App, **kwargs: object) -> None:
        self.entered += 1
        self.kwargs = kwargs

    def draw(self, canvas: Canvas, app: App) -> None:
        shown = self.name
        if app.queue:
            shown += " " + "|".join(app.queue)
        tail = (app.live.text if app.live is not None else "") or (
            app.thread.messages[-1].text if app.thread.messages else ""
        )
        if tail:
            shown += " " + tail[-12:]
        canvas.put(0, 0, shown)

    def key(self, event: object, app: App) -> bool:
        name = str(event)
        self.keys.append(name)
        return name in self.take

    def tick(self, app: App) -> bool:
        return False

    def hints(self, app: App) -> list[tuple[str, str]]:
        return []


class Hold:
    """The first chat blocks for up to a minute, unless released or cancelled."""

    def __init__(self, piece: str = "") -> None:
        self.piece = piece
        self.prompts: list[str] = []
        self.started = threading.Event()
        self.release = threading.Event()

    def prompt_limit(self) -> int:
        return 8000

    def chat(self, prompt: str, cancel: Cancel, on_text) -> Reply:
        self.prompts.append(prompt)
        first = len(self.prompts) == 1
        if first and self.piece:
            on_text(self.piece)
        if first:
            self.started.set()
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if cancel.cancelled:
                    raise BrainError("refused", "Stopped.")
                if self.release.is_set():
                    break
                cancel.wait(0.01)
            else:
                raise BrainError(
                    "timeout", "Brain took longer than 150 seconds.", "Try again, or ask for less at once.",
                )
        if cancel.cancelled:
            raise BrainError("refused", "Stopped.")
        on_text("done")
        return Reply((self.piece or "") + "done", streamed=True)


class Script:
    def __init__(self, hold: Hold) -> None:
        self.hold = hold

    def run(self, thread, workspace, cancel, emit, approve) -> None:
        try:
            emit(DoneEvent(self.hold.chat(thread.messages[-1].text, cancel, lambda text: emit(TextEvent(text)))))
        except BrainError as error:
            emit(FailedEvent(error))


class Flood:
    def __init__(self, app: App) -> None:
        self.app = app
        self.count = 100_000

    def run(self, thread, workspace, cancel, emit, approve) -> None:
        last = self.count - 1
        for index in range(self.count):
            emit(TextEvent("THE-END" if index == last else "ab"))
        emit(DoneEvent(Reply("ab" * last + "THE-END", streamed=True)))


class Boom:
    def __init__(self, where: str) -> None:
        self.name = f"boom-{where}"
        self.where = where

    def enter(self, app: App, **kwargs: object) -> None:
        if self.where == "enter":
            raise RuntimeError("enter broke")

    def draw(self, canvas: Canvas, app: App) -> None:
        if self.where == "draw":
            raise RuntimeError("draw broke")
        canvas.put(0, 0, "ok")

    def key(self, event: object, app: App) -> bool:
        if self.where == "key":
            raise RuntimeError("key broke")
        return False

    def tick(self, app: App) -> bool:
        if self.where == "tick":
            raise RuntimeError("tick broke")
        return False

    def hints(self, app: App) -> list[tuple[str, str]]:
        return []


def settle(app: App, seconds: float = 2.0) -> bool:
    """Drain until the turn thread has posted its last event. The loop is not running."""
    return wait_until(lambda: app._drain() or not app.busy, seconds)


def whole(path: Path) -> list[dict]:
    """Every line is one JSON object, or the file is not there yet."""
    if not path.exists():
        return []
    raw = path.read_text(encoding="utf-8")
    if raw == "":
        return []
    if not raw.endswith("\n"):
        raise AssertionError("torn thread file")
    return [json.loads(line) for line in raw.splitlines() if line]


def _retry(read, tries: int = 5):
    """A single write can be seen halfway. Count a tear only when it stays torn."""
    last = None
    for _ in range(tries):
        try:
            return read()
        except OSError:
            return None
        except (json.JSONDecodeError, AssertionError) as exc:
            last = exc
            time.sleep(0.001)
    if last is not None:
        raise last
    return None


class AppLoop(unittest.TestCase):
    def _settled(self, path: Path) -> None:
        _retry(lambda: whole(path))

    def _settled_json(self, path: Path) -> None:
        _retry(lambda: json.loads(path.read_text(encoding="utf-8")))

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self.term = FakeTerminal()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def app(self, screens: dict, **kwargs: object) -> App:
        context = fake_context(home=self.home)
        store = kwargs.pop("store", None)
        if store is not None:
            context.store = store
        if "turns" in kwargs or "backend" in kwargs:
            context.turns = kwargs.pop("turns")
        return App(context, self.term, screens=screens, **kwargs)

    def test_push_pop_replace_and_a_key_the_screen_does_not_want(self) -> None:
        screens = {name: (lambda name=name: Screen(name, take={"z"})) for name in ("base", "top", "other")}
        app = self.app(screens)
        app.push("base")
        app.push("top")
        app._draw()
        self.assertTrue(self.term.shown.startswith("top"))
        app.pop()
        app._draw()
        self.assertTrue(self.term.shown.startswith("base"))
        app.replace("other")
        app._draw()
        self.assertTrue(self.term.shown.startswith("other"))
        self.assertEqual(app._stack[-1].name, "other")
        app.handle(Key("z"))
        self.assertEqual(app._stack[-1].keys, ["z"])
        app.handle(Key.parse("ctrl+l"))
        self.assertEqual(app._stack[-1].keys[-1], "ctrl+l")
        self.assertTrue(app._dirty)
        self.assertFalse(app._quit)
        app.handle(Key.parse("ctrl+c"))
        self.assertEqual(app.message, "Press Ctrl-C again to quit.")
        self.assertFalse(app._quit)

    def test_keys_while_a_backend_blocks_for_a_minute(self) -> None:
        hold = Hold("waiting")
        seen = threading.Event()
        answered: list[float] = []

        class Probe(Screen):
            def key(self, event: object, app: App) -> bool:
                if str(event) == "k":
                    answered.append(time.monotonic())
                    seen.set()
                    return True
                return False

        app = self.app({"probe": lambda: Probe("probe")}, turns=Script(hold))
        app.push("probe")
        app.draft.set("hello")
        self.term.events.append(Key("enter"))
        loop = threading.Thread(target=app.run, daemon=True)
        loop.start()
        self.assertTrue(hold.started.wait(2), "backend never blocked")
        self.assertTrue(wait_until(lambda: app.busy, 2))
        started = time.monotonic()
        self.term.events.append(Key("k"))
        self.assertTrue(seen.wait(1), "key was not answered while the backend blocked")
        self.assertLess(answered[0] - started, 0.05)
        self.assertTrue(hold.started.is_set())
        self.assertFalse(hold.release.is_set())
        hold.release.set()
        app.quit(0)
        loop.join(2)
        self.assertLess(time.monotonic() - started, 5)

    def test_a_flood_of_text_stays_bounded_and_whole(self) -> None:
        expected = "ab" * 99_999 + "THE-END"
        quiet = self.app({"view": lambda: Screen("view")})
        tracemalloc.start()
        for index in range(100_000):
            quiet._post_event(TextEvent("THE-END" if index == 99_999 else "ab"))
        _current, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        quiet._drain()
        self.assertIsNotNone(quiet.live)
        self.assertEqual(quiet.live.text, expected)
        self.assertEqual(quiet.received, len(expected))
        self.assertLessEqual(quiet.pending_high_water, 32)
        self.assertGreater(quiet.pending_high_water, 1)
        self.assertLess(peak, 12 * 1024 * 1024)

        app = self.app({"view": lambda: Screen("view")})
        app.push("view")
        app.context.turns = Flood(app)
        paints = {"n": 0}
        term = self.term

        def paint(canvas: Canvas) -> None:
            paints["n"] += 1
            FakeTerminal.paint(term, canvas)

        term.paint = paint  # type: ignore[method-assign]
        loop = threading.Thread(target=app.run, daemon=True)
        loop.start()
        app._post(lambda: app.send("go"))
        self.assertTrue(wait_until(
            lambda: "THE-END" in self.term.shown
            and any(message.role == "brain" and message.text.endswith("THE-END") for message in app.thread.messages),
            5,
        ), self.term.shown)
        reply = next(message.text for message in app.thread.messages if message.role == "brain")
        self.assertEqual(reply, expected)
        self.assertEqual(app.received, len(expected))
        self.assertLessEqual(app.pending_high_water, 32)
        self.assertLess(paints["n"], 500)
        app.quit(0)
        loop.join(2)

    def test_three_queued_one_taken_back_two_sent_in_order(self) -> None:
        hold = Hold()
        ready = threading.Event()

        class QueueScreen(Screen):
            def draw(self, canvas: Canvas, app: App) -> None:
                canvas.put(0, 0, "|".join(app.queue))
                if app.queue == ["one", "two", "three"]:
                    ready.set()

            def key(self, event: object, app: App) -> bool:
                name = str(event)
                if name in ("one", "two", "three"):
                    app.send(name)
                    return True
                return False

        app = self.app({"queue": lambda: QueueScreen("queue")}, turns=Script(hold))
        app.push("queue")
        app.draft.set("first")
        self.term.events.append(Key("enter"))
        loop = threading.Thread(target=app.run, daemon=True)
        loop.start()
        self.assertTrue(hold.started.wait(2))
        for name in ("one", "two", "three"):
            self.term.events.append(Key(name))
        self.assertTrue(ready.wait(2), self.term.shown)
        self.assertIn("one|two|three", self.term.shown)
        self.term.events.append(Key("up"))
        self.assertTrue(wait_until(lambda: app.queue == ["one", "two"] and app.draft.text == "three", 2))
        hold.release.set()
        self.assertTrue(wait_until(lambda: hold.prompts == ["first", "one", "two"], 2), hold.prompts)
        app.quit(0)
        loop.join(2)

    def test_ctrl_c_and_esc_in_each_state(self) -> None:
        # State | Key | What happens
        # busy | ctrl+c | stop the answer, keep the draft
        # draft has text | ctrl+c | clear the draft
        # empty, first ctrl+c | ctrl+c | ask for a second press
        # empty, second ctrl+c within 2s | ctrl+c | quit 130
        # empty, second ctrl+c after 2s | ctrl+c | ask again, stay open
        # a screen on top | esc | close it, leave the answer running
        # busy, nothing on top | esc | stop the answer
        # chat, not busy | esc | home
        # home, esc then esc, draft has text | esc | clear it into history
        # home, esc then esc, draft empty | esc | bring the last send back
        now = [0.0]

        def clock() -> float:
            return now[0]

        def fresh(names: tuple[str, ...] = ()) -> App:
            screens = {name: (lambda name=name: Screen(name)) for name in names}
            return self.app(screens, clock=clock)

        hold = Hold("kept")
        app = fresh()
        app.context.turns = Script(hold)
        app.draft.set("still here")
        app.send("question")
        self.assertTrue(hold.started.wait(2))
        app.handle(Key.parse("ctrl+c"))
        self.assertTrue(settle(app))
        self.assertEqual(app.draft.text, "still here")
        self.assertFalse(app._quit)
        self.assertTrue(any(message.text == "kept" and message.role == "brain" for message in app.thread.messages))
        self.assertTrue(any(message.text == "Stopped." and message.role == "note" for message in app.thread.messages))
        if app._worker is not None:
            app._worker.join(1)

        app = fresh()
        app.draft.set("wipe me")
        app.handle(Key.parse("ctrl+c"))
        self.assertEqual(app.draft.text, "")
        self.assertFalse(app._quit)

        app = fresh()
        app.handle(Key.parse("ctrl+c"))
        self.assertEqual(app.message, "Press Ctrl-C again to quit.")
        self.assertFalse(app._quit)
        now[0] = 1.0
        app.handle(Key.parse("ctrl+c"))
        self.assertTrue(app._quit)
        self.assertEqual(app._code, 130)

        now[0] = 0.0
        app = fresh()
        app.handle(Key.parse("ctrl+c"))
        now[0] = 2.01
        app.handle(Key.parse("ctrl+c"))
        self.assertFalse(app._quit)
        self.assertEqual(app.message, "Press Ctrl-C again to quit.")

        hold = Hold()
        app = fresh(("home", "threads"))
        app.context.turns = Script(hold)
        app.push("home")
        app.push("threads")
        app.send("running")
        self.assertTrue(hold.started.wait(2))
        app.handle(Key("esc"))
        self.assertEqual([screen.name for screen in app._stack], ["home"])
        self.assertTrue(app.busy)
        app.handle(Key("esc"))
        self.assertTrue(settle(app))
        hold.release.set()
        if app._worker is not None:
            app._worker.join(1)

        app = fresh(("home", "chat"))
        app.push("chat")
        app.handle(Key("esc"))
        self.assertEqual(app._stack[-1].name, "home")

        app = fresh(("home",))
        app.push("home")
        app.draft.set("put away")
        now[0] = 30
        app.handle(Key("esc"))
        self.assertEqual(app.draft.text, "put away")
        now[0] = 31
        app.handle(Key("esc"))
        self.assertEqual(app.history, ["put away"])
        self.assertEqual(app.draft.text, "")

        app = fresh(("home",))
        app.push("home")
        app.sent.append("earlier")
        now[0] = 20
        app.handle(Key("esc"))
        now[0] = 21
        app.handle(Key("esc"))
        self.assertEqual(app.draft.text, "earlier")

    def test_a_screen_that_raises_is_popped_and_the_app_goes_on(self) -> None:
        base = Screen("base")
        app = self.app({
            "base": lambda: base,
            "draw": lambda: Boom("draw"),
            "key": lambda: Boom("key"),
            "tick": lambda: Boom("tick"),
            "enter": lambda: Boom("enter"),
        })
        app.push("base")
        for _ in range(12):
            app.push("draw")
        app._draw()
        self.assertEqual([screen.name for screen in app._stack], ["base"])
        self.assertTrue(self.term.shown.startswith("base"))
        reports = [path for path in (self.home / "reports").iterdir() if path.suffix == ".txt"]
        self.assertEqual(len(reports), 10)
        self.assertTrue(any("draw broke" in path.read_text(encoding="utf-8") for path in reports))

        app.push("key")
        app.handle(Key("a"))
        self.assertEqual([screen.name for screen in app._stack], ["base"])
        app.handle(Key.parse("ctrl+l"))
        self.assertFalse(app._quit)

        app.push("tick")
        app._tick()
        self.assertEqual([screen.name for screen in app._stack], ["base"])

        app.push("enter")
        self.assertEqual([screen.name for screen in app._stack], ["base"])
        app._draw()
        self.assertTrue(self.term.shown.startswith("base"))

    def test_killed_thread_is_whole_and_the_draft_returns(self) -> None:
        hold = Hold("half-answer")
        app = self.app({"view": lambda: Screen("view")}, turns=Script(hold), store=Store(self.home))
        app.push("view")
        log = self.home / "logs" / f"{app.thread.id}.jsonl"
        torn = {"n": 0}
        stop = threading.Event()

        def watch() -> None:
            while not stop.is_set():
                try:
                    self._settled(log)
                    partial = self.home / "logs" / f"{app.thread.id}.partial"
                    if partial.exists():
                        self._settled_json(partial)
                except OSError:
                    pass  # The name was mid-replace, or Windows still had it open.
                except (json.JSONDecodeError, AssertionError):
                    torn["n"] += 1
                time.sleep(0.001)

        reader = threading.Thread(target=watch, daemon=True)
        reader.start()
        loop = threading.Thread(target=app.run, daemon=True)
        loop.start()

        def start() -> None:
            app.draft.set("still typing")
            app.send("question")

        app._post(start)
        self.assertTrue(hold.started.wait(2))
        app._post(lambda: app.send("later"))
        partial = self.home / "logs" / f"{app.thread.id}.partial"
        draft_path = self.home / "drafts" / app.thread.id
        def parked() -> bool:
            try:
                return (
                    partial.exists()
                    and "half-answer" in partial.read_text(encoding="utf-8")
                    and draft_path.exists()
                    and "later" in draft_path.read_text(encoding="utf-8")
                )
            except OSError:
                return False

        self.assertTrue(wait_until(parked, 2))
        # As if the process was killed: leave the loop without shutdown, then let the turn end.
        app._shutdown = lambda: None  # type: ignore[method-assign]
        app._quit = True
        app._wake.set()
        loop.join(2)
        self.assertFalse(loop.is_alive())
        hold.release.set()
        if app._worker is not None:
            app._worker.join(2)
        stop.set()
        reader.join(1)
        self.assertEqual(torn["n"], 0)
        saved = whole(log)
        self.assertEqual([line["text"] for line in saved], ["question"])
        self.assertEqual(json.loads(partial.read_text(encoding="utf-8"))["text"], "half-answer")
        left = json.loads(draft_path.read_text(encoding="utf-8"))
        self.assertEqual(left["text"], "still typing")
        self.assertEqual(left["queue"], ["later"])

        revived = self.app({"view": lambda: Screen("view")}, store=Store(self.home))
        seen: dict[str, str] = {}

        class Remember(Screen):
            def draw(self, canvas: Canvas, app: App) -> None:
                seen["draft"] = app.draft.text
                seen["queued"] = "|".join(app.queue)
                texts = [message.text for message in app.thread.messages]
                seen["messages"] = "|".join(texts)
                canvas.put(0, 0, "back")

        revived._screens["view"] = lambda: Remember("view")
        revived.push("view")

        def stop_after_draw(self, event: object, app: App) -> bool:
            app.quit(0)
            return True

        Remember.key = stop_after_draw  # type: ignore[method-assign]
        self.term.events.append(Key("x"))
        self.assertEqual(revived.run(), 0)
        self.assertEqual(seen["draft"], "still typing")
        self.assertEqual(seen["queued"], "later")
        self.assertIn("half-answer", seen["messages"])
        self.assertIn("Stopped.", seen["messages"])
        reloaded = whole(self.home / "logs" / f"{revived.thread.id}.jsonl")
        self.assertEqual([line["text"] for line in reloaded], ["question", "half-answer", "Stopped."])
        self.assertFalse(partial.exists())


if __name__ == "__main__":
    unittest.main()
