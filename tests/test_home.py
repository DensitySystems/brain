"""Home, the brain art, and sign-in.

Lane 18's proofs are not written in PLAN.md yet (wave 2 is still a heading).
These tests cover what the lane is: the home screen, the picture, and signing in.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain_cli.contracts import (  # noqa: E402
    BrainError, Canvas, Key, Paste, Screen,
)
from brain_cli.screens.home import SETTINGS, Home  # noqa: E402
from brain_cli.screens.login import Login  # noqa: E402
from brain_cli.testing import FakeApp, FakeAuth, FakeSettings, fake_context, show  # noqa: E402
from brain_cli.ui.art import Art, ring_front  # noqa: E402

BRAIN = "-++++++=+%%%%%%%@@@"
GOLDEN = Path(__file__).resolve().parent / "golden" / "home" / "still-100x40.txt"


def roles(canvas: Canvas) -> set[str]:
    found = set()
    for row in canvas.grid:
        for ch, style in row:
            if ch.strip():
                found.add(style.role)
    return found


def fits(text: str, cols: int) -> bool:
    return all(len(line) <= cols for line in text.split("\n"))


def app_for(*, signed_in: bool = True, **settings: object) -> FakeApp:
    context = fake_context()
    context.auth.signed_in = signed_in
    if settings:
        context.settings = FakeSettings(**settings)
    return FakeApp(context)


def paint(art: Art, rows: int, cols: int, *, motion: bool, tick: int | None = None) -> Canvas:
    if tick is not None:
        art.tick = tick
    canvas = Canvas(rows, cols)
    art.paint(canvas, motion=motion, version="0.0.0", bottom=2)
    return canvas


class ArtPicture(unittest.TestCase):
    def test_still_frame_has_the_brain_the_name_and_the_ring(self) -> None:
        canvas = paint(Art(), 40, 100, motion=False)
        self.assertIn(BRAIN, canvas.text())
        self.assertIn("Density Brain CLI v0.0.0", canvas.text())
        found = roles(canvas)
        self.assertIn("brand", found)
        self.assertIn("accent", found)
        self.assertIn("link", found)
        self.assertTrue(all(ch == " " for ch, _style in canvas.grid[-1]))
        self.assertTrue(all(ch == " " for ch, _style in canvas.grid[-2]))

    def test_still_frame_matches_the_golden_picture(self) -> None:
        canvas = paint(Art(), 40, 100, motion=False)
        self.assertEqual(canvas.text(), GOLDEN.read_text(encoding="utf-8"))

    def test_motion_moves_and_a_still_setting_does_not(self) -> None:
        moving = Art()
        first = paint(moving, 40, 100, motion=True).text()
        again = paint(moving, 40, 100, motion=True).text()
        self.assertEqual(first, again)
        moving.advance()
        self.assertNotEqual(first, paint(moving, 40, 100, motion=True).text())
        held = Art()
        still = paint(held, 40, 100, motion=False).text()
        held.advance()
        self.assertEqual(still, paint(held, 40, 100, motion=False).text())

    def test_the_ring_is_only_there_while_it_travels(self) -> None:
        self.assertIsNone(ring_front(32))
        self.assertIsNotNone(ring_front(16))
        resting = roles(paint(Art(), 40, 100, motion=True, tick=32))
        travelling = roles(paint(Art(), 40, 100, motion=True, tick=16))
        self.assertNotIn("link", resting)
        self.assertIn("link", travelling)

    def test_wide_window_boxes_the_name(self) -> None:
        text = paint(Art(), 48, 170, motion=False).text()
        self.assertIn("github.com/densitysystems/", text)
        self.assertIn(BRAIN, text)

    def test_narrow_window_keeps_the_name_and_drops_the_picture(self) -> None:
        canvas = paint(Art(), 24, 40, motion=False)
        text = canvas.text()
        self.assertIn("Density Brain", text)
        self.assertNotIn(BRAIN, text)
        self.assertTrue(fits(text, 40))


class HomeScreen(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Home()

    def test_screen_protocol_and_settings(self) -> None:
        self.assertIsInstance(self.home, Screen)
        by_key = {item.key: item for item in SETTINGS}
        self.assertTrue(by_key["screen.art"].default)
        self.assertTrue(by_key["screen.motion"].default)
        self.assertEqual(by_key["screen.motion"].env, "BRAIN_NO_MOTION")
        self.assertEqual(by_key["screen.art"].env, "")

    def test_signed_in_home_names_itself_and_sends(self) -> None:
        app = app_for()
        self.home.enter(app)
        text = show(self.home, app, 40, 100)
        self.assertIn(BRAIN, text)
        self.assertIn("ask Brain something", text)
        self.assertNotIn("sign in", text)
        self.assertEqual(
            [("enter", "send"), ("ctrl+n", "new thread"), ("ctrl+t", "threads"), ("f1", "help")],
            self.home.hints(app),
        )
        for name in ("h", "i"):
            self.assertTrue(self.home.key(Key(name), app))
        self.assertTrue(self.home.key(Key("enter"), app))
        self.assertEqual(app.calls, [("send", "hi")])
        self.assertEqual(self.home._local.text, "")
        self.assertIn("ask Brain something", show(self.home, app, 40, 100))

    def test_motion_asks_for_another_frame_and_art_off_does_not(self) -> None:
        app = app_for()
        self.home.enter(app)
        first = show(self.home, app, 40, 100)
        self.assertTrue(self.home.tick(app))
        self.assertNotEqual(first, show(self.home, app, 40, 100))
        plain = app_for(screen__art=False, screen__motion=False)
        self.home.enter(plain)
        off = show(self.home, plain, 40, 100)
        self.assertIn("Density Brain", off)
        self.assertNotIn(BRAIN, off)
        self.assertFalse(self.home.tick(plain))
        self.assertEqual(off, show(self.home, plain, 40, 100))

    def test_motion_off_holds_the_picture(self) -> None:
        app = app_for(screen__motion=False)
        self.home.enter(app)
        first = show(self.home, app, 40, 100)
        self.assertIn(BRAIN, first)
        self.assertFalse(self.home.tick(app))
        self.assertEqual(first, show(self.home, app, 40, 100))

    def test_forty_columns_and_a_tiny_window(self) -> None:
        app = app_for()
        self.home.enter(app)
        text = show(self.home, app, 24, 40)
        self.assertIn("Density Brain", text)
        self.assertIn("ask Brain something", text)
        self.assertTrue(fits(text, 40))
        tiny = show(self.home, app, 5, 10)
        self.assertIn("too small", tiny)
        self.assertNotIn("ask Brain something", tiny)

    def test_signed_out_keeps_the_words_until_sign_in(self) -> None:
        app = app_for(signed_in=False)
        self.home.enter(app)
        self.assertIn("[ sign in ]", show(self.home, app))
        self.assertTrue(self.home.key(Key("enter"), app))
        self.assertEqual(app.calls, [("push", ("login", {}))])
        self.home.key(Key("tab"), app)
        self.home.key(Key("enter"), app)
        self.assertEqual(len(app.calls), 1)
        self.home.key(Key("h"), app)
        self.home.key(Key("i"), app)
        self.home.key(Key("enter"), app)
        kind, payload = app.calls[-1]
        self.assertEqual(kind, "push")
        screen, kwargs = payload
        self.assertEqual(screen, "login")
        self.assertEqual(kwargs["text"], "hi")
        kwargs["on_cancel"]()
        self.assertIn("hi", show(self.home, app))
        kwargs["on_done"]()
        self.assertEqual(app.calls[-1], ("send", "hi"))

    def test_keys_the_app_owns_pass_through(self) -> None:
        app = app_for()
        self.home.enter(app)
        for event in (Key("esc"), Key("c", ctrl=True), Key("d", ctrl=True), Key("n", ctrl=True), Key("?"), Key("f1")):
            self.assertFalse(self.home.key(event, app))
        self.assertEqual(app.calls, [])

    def test_paste_and_a_slash_and_a_real_draft(self) -> None:
        app = app_for()
        self.home.enter(app)
        self.home.key(Paste("see this"), app)
        self.assertIn("see this", show(self.home, app))
        self.home.key(Key("backspace"), app)
        self.assertIn("see thi", show(self.home, app))
        self.assertNotIn("see this", show(self.home, app))
        self.home._local.set("")
        for ch in "/login":
            self.home.key(Key(ch), app)
        self.assertFalse(self.home.key(Key("enter"), app))
        self.assertEqual(app.calls, [])
        self.home._local.set("")
        for ch in "//ok":
            self.home.key(Key(ch), app)
        self.assertTrue(self.home.key(Key("enter"), app))
        self.assertEqual(app.calls, [("send", "/ok")])

    def test_shared_draft_is_what_gets_sent(self) -> None:
        app = app_for()

        class Draft:
            def __init__(self) -> None:
                self.text = ""
                self.cursor = 0

            def set(self, text: str) -> None:
                self.text = text
                self.cursor = len(text)

            def insert(self, text: str) -> None:
                self.text = self.text[:self.cursor] + text + self.text[self.cursor:]
                self.cursor += len(text)

            def take(self) -> str:
                text, self.text, self.cursor = self.text, "", 0
                return text

            def key(self, event: Key) -> bool:
                if isinstance(event, Key) and len(event.name) == 1 and not event.ctrl:
                    self.insert(event.name)
                    return True
                return False

        app.draft = Draft()
        self.home.enter(app)
        self.home.key(Key("a"), app)
        self.home.key(Key("enter"), app)
        self.assertEqual(app.draft.text, "")
        self.assertEqual(app.calls, [("send", "a")])


class SignIn(unittest.TestCase):
    def test_screen_protocol(self) -> None:
        self.assertIsInstance(Login(), Screen)

    def test_code_flow_shows_the_code_and_a_refusal_stays_on_the_page(self) -> None:
        app = app_for(signed_in=False)

        class Told(FakeAuth):
            def sign_in_code(self, show_code, cancel):  # type: ignore[no-untyped-def]
                show_code("12345678", "https://example.test/sign-in")
                raise BrainError("timeout", "The account site did not answer.", "Try again.")

        app.context.auth = Told(False)
        login = Login()
        login.enter(app, text="keep")
        login.key(Key("enter"), app)
        text = show(login, app)
        self.assertIn("1234 5678", text)
        self.assertIn("https://example.test/sign-in", text)
        self.assertIn("The account site did not answer.", text)
        self.assertIn("Try again.", text)
        self.assertNotIn("Traceback", text)
        linked = [
            style.link for row in login_canvas(login, app).grid for _ch, style in row if style.link
        ]
        self.assertIn("https://example.test/sign-in", linked)
        self.assertFalse(any(call[0] == "pop" for call in app.calls))

    def test_no_code_says_none_was_made_and_names_the_issuer(self) -> None:
        app = app_for(signed_in=False)

        class Refused(FakeAuth):
            def sign_in_code(self, show_code, cancel):  # type: ignore[no-untyped-def]
                raise BrainError(
                    "offline",
                    "Certificate not trusted. Issued by Let's Encrypt, YE1. Could not reach Account Centre.",
                    "Check your connection.",
                )

        app.context.auth = Refused(False)
        login = Login()
        login.enter(app)
        login.key(Key("enter"), app)
        text = show(login, app)
        self.assertIn("No code was made.", text)
        self.assertIn("Issued by Let's Encrypt, YE1.", text)
        self.assertNotIn("---- ----", text)
        self.assertNotIn("Enter this code", text)
        self.assertNotIn("new code", text)
        self.assertEqual(login.phase, "none")

    def test_approved_code_pops_and_sends_what_was_waiting(self) -> None:
        app = app_for(signed_in=False)
        sent: list[str] = []
        login = Login()
        login.enter(app, on_done=lambda: sent.append("go"))
        login.key(Key("enter"), app)
        self.assertEqual(app.context.auth.state(), "signed_in")
        self.assertEqual(sent, ["go"])
        self.assertEqual(app.calls[-1], ("pop", None))

    def test_escape_cancels_a_code_that_has_not_finished(self) -> None:
        app = app_for(signed_in=False)

        class Hold(FakeAuth):
            def __init__(self) -> None:
                super().__init__(False)
                self.cancel = None

            def sign_in_code(self, show_code, cancel):  # type: ignore[no-untyped-def]
                self.cancel = cancel
                show_code("1234 5678", "https://example.test/sign-in")
                if cancel.cancelled:
                    raise BrainError("refused", "Stopped.")
                self.signed_in = True
                return None

        auth = Hold()
        app.context.auth = auth

        class Later(FakeApp):
            def call(self, work, then):  # type: ignore[no-untyped-def]
                self.work = work
                self.then = then

        later = Later(app.context)
        login = Login()
        login.enter(later)
        login.key(Key("enter"), later)
        self.assertTrue(login.running)
        login.key(Key("esc"), later)
        self.assertEqual(login.phase, "choose")
        result = later.work()
        self.assertIsNotNone(auth.cancel)
        self.assertTrue(auth.cancel.cancelled)
        later.then(result)
        self.assertEqual(auth.state(), "signed_out")
        self.assertFalse(any(call[0] == "pop" for call in later.calls))

    def test_the_key_is_never_drawn(self) -> None:
        secret = "dcli_test_key_value_1234567890"
        app = app_for(signed_in=False)

        class Spy(FakeAuth):
            def __init__(self) -> None:
                super().__init__(False)
                self.got = ""

            def sign_in_key(self, api_key: str) -> None:
                self.got = api_key
                self.signed_in = True

        spy = Spy()
        app.context.auth = spy
        login = Login()
        login.enter(app)
        login.key(Key("down"), app)
        login.key(Key("enter"), app)
        for ch in secret:
            login.key(Key(ch), app)
        text = show(login, app, 24, 80)
        self.assertNotIn(secret, text)
        self.assertIn("*" * 24, text)
        login.key(Key("enter"), app)
        self.assertEqual(spy.got, secret)
        self.assertEqual(app.context.auth.state(), "signed_in")
        self.assertNotIn(secret, show(login, app, 24, 80))
        self.assertEqual(app.calls[-1], ("pop", None))

    def test_a_quoted_key_and_a_crash_stay_off_the_screen(self) -> None:
        secret = "dcli_quoted_secret_value"
        app = app_for(signed_in=False)

        class Bad(FakeAuth):
            def __init__(self) -> None:
                super().__init__(False)
                self.mode = "quote"

            def sign_in_key(self, api_key: str) -> None:
                if self.mode == "quote":
                    raise BrainError("refused", f"rejected {api_key}")
                raise RuntimeError(api_key)

        auth = Bad()
        app.context.auth = auth
        login = Login()
        login.enter(app)
        login.key(Key("down"), app)
        login.key(Key("enter"), app)
        login.key(Paste(secret + "\n"), app)
        login.key(Key("enter"), app)
        text = show(login, app)
        self.assertNotIn(secret, text)
        self.assertIn("That key was not accepted.", text)
        self.assertIn("Check the key, or use the 8-digit code.", text)
        auth.mode = "crash"
        for ch in secret:
            login.key(Key(ch), app)
        login.key(Key("enter"), app)
        text = show(login, app)
        self.assertNotIn(secret, text)
        self.assertIn("Sign-in stopped before it finished.", text)
        self.assertNotIn("Traceback", text)
        self.assertNotIn("RuntimeError", text)

    def test_empty_key_and_escape_and_a_narrow_window(self) -> None:
        app = app_for(signed_in=False)
        restored: list[str] = []
        login = Login()
        login.enter(app, on_cancel=lambda: restored.append("back"))
        text = show(login, app, 24, 40)
        self.assertIn("8-digit code", text)
        self.assertIn("API key", text)
        self.assertTrue(fits(text, 40))
        login.key(Key("down"), app)
        login.key(Key("enter"), app)
        login.key(Key("enter"), app)
        self.assertIn("No API key given.", show(login, app, 24, 40))
        login.key(Key("esc"), app)
        self.assertEqual(login.phase, "choose")
        self.assertEqual(login.key_text, "")
        login.key(Key("esc"), app)
        self.assertEqual(restored, ["back"])
        self.assertEqual(app.calls[-1], ("pop", None))
        self.assertFalse(login.key(Key("c", ctrl=True), app))
        tiny = show(login, app, 5, 10)
        self.assertIn("too small", tiny)

    def test_draw_does_not_sign_anyone_in(self) -> None:
        app = app_for(signed_in=False)
        login = Login()
        login.enter(app)
        show(login, app)
        show(login, app)
        self.assertEqual(app.context.auth.state(), "signed_out")
        self.assertFalse(login.tick(app))


def login_canvas(login: Login, app: FakeApp, rows: int = 24, cols: int = 80) -> Canvas:
    canvas = Canvas(rows, cols)
    login.draw(canvas, app)
    return canvas


if __name__ == "__main__":
    unittest.main()
