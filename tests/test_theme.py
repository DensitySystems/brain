"""Lane 12. Contrast, the nearest colour, which switch wins, and OSC 11."""

import sys
import unittest
from pathlib import Path
from typing import get_args

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain_cli.contracts import Role, Style, clean  # noqa: E402
from brain_cli.render.ansi import ansi, nearest, palette  # noqa: E402
from brain_cli.testing import FakeSettings  # noqa: E402
from brain_cli.ui.theme import (  # noqa: E402
    NAMES, ROLES, BackgroundAsk, luminance, parse_colour, pick_theme, theme_named,
)

# The order the colour switches win in. First match.
# no_color, FORCE_COLOR, NO_COLOR, TERM, COLORTERM, tty, depth
DEPTHS = (
    (True, "3", "1", "xterm-256color", "truecolor", True, "none"),
    (False, "0", "", "xterm-256color", "truecolor", True, "none"),
    (False, "false", "", "xterm-256color", "truecolor", True, "none"),
    (False, "3", "1", "dumb", "", False, "24"),
    (False, "2", "1", "dumb", "", False, "256"),
    (False, "1", "", "dumb", "", False, "16"),
    (False, "", "1", "dumb", "", False, "16"),
    (False, None, "1", "xterm-256color", "truecolor", True, "none"),
    (False, None, "", "xterm-256color", "truecolor", True, "24"),
    (False, None, None, "dumb", "truecolor", True, "none"),
    (False, None, None, "xterm-256color", "truecolor", False, "none"),
    (False, None, None, "xterm-256color", "truecolor", True, "24"),
    (False, None, None, "xterm-256color", "", True, "256"),
    (False, None, None, "xterm", "", True, "16"),
    (False, None, None, "", "truecolor", True, "24"),
    (False, None, None, "", "", True, "16"),
)

# Where the theme name comes from. flag, file, BRAIN_THEME, background, COLORFGBG, name
NAMES_FROM = (
    ("flag", "light", "dark", "#000000", "15;0", "light"),
    ("user file", "light", "dark", "", "", "dark"),
    ("default", "", "", "#ffffff", "0;15", "light"),
    ("default", "", "", "", "0;15", "light"),
    ("default", "", "", "", "15;0", "dark"),
    ("default", "", "", "", "", "dark"),
    ("user file", "mono", "", "#ffffff", "", "mono"),
    ("flag", "contrast", "light", "", "", "contrast"),
    ("default", "", "mono", "#000000", "", "mono"),
    ("default", "", "", "not-a-colour", "0;15", "light"),
    ("default", "", "", "", "nope", "dark"),
    ("user file", "auto", "", "rgb:ffff/ffff/ffff", "15;0", "light"),
)


def _contrast(fg: str, bg: str) -> float:
    lighter, darker = luminance(fg), luminance(bg)
    if lighter < darker:
        lighter, darker = darker, lighter
    return (lighter + 0.05) / (darker + 0.05)


def _env(term: str, colorterm: str, no_color: str | None, force: str | None) -> dict[str, str]:
    env: dict[str, str] = {}
    if term:
        env["TERM"] = term
    if colorterm:
        env["COLORTERM"] = colorterm
    if no_color is not None:
        env["NO_COLOR"] = no_color
    if force is not None:
        env["FORCE_COLOR"] = force
    return env


class Settings(FakeSettings):
    def __init__(self, origin: str, value: str) -> None:
        super().__init__(**({"screen__theme": value} if value else {}))
        self._origin = origin

    def origin(self, key: str) -> str:
        return self._origin


class Contrast(unittest.TestCase):
    def test_every_role_in_every_theme(self) -> None:
        self.assertEqual(set(ROLES), set(get_args(Role)))
        for name in NAMES:
            theme = theme_named(name)
            for role in ROLES:
                fg, bg = theme.colour(role)
                ground = bg or theme.background
                ratio = _contrast(fg, ground)
                self.assertGreaterEqual(ratio, 4.5, f"{name} {role} {fg} on {ground} is {ratio:.2f}")

    def test_dark_keeps_blue_and_gold(self) -> None:
        theme = theme_named("dark")
        accent, _ = theme.colour("accent")
        brand, _ = theme.colour("brand")
        self.assertGreater(int(accent[5:7], 16), int(accent[1:3], 16))
        self.assertGreater(int(brand[1:3], 16), int(brand[5:7], 16))


class NearestColour(unittest.TestCase):
    def test_picks_the_nearest_at_each_depth(self) -> None:
        samples = ["#000000", "#ffffff", "#ff0000", "#58b8f8", "#e8b028", "#808080", "#123456", "#00cd00"]
        for depth in (16, 256):
            colours = palette(depth)
            self.assertEqual(len(colours), depth)
            for sample in samples:
                red, green, blue = (int(sample[i:i + 2], 16) for i in (1, 3, 5))
                best = min(
                    range(len(colours)),
                    key=lambda i: (
                        (red - colours[i][0]) ** 2 + (green - colours[i][1]) ** 2 + (blue - colours[i][2]) ** 2,
                        i,
                    ),
                )
                self.assertEqual(nearest(sample, depth), best, f"{sample} at {depth}")

    def test_roles_stay_apart_in_16(self) -> None:
        for name in NAMES:
            theme = theme_named(name, "16")
            drawn: dict[str, str] = {}
            for role in ROLES:
                text = ansi((("X", Style(role)),), theme)
                self.assertNotIn(text, drawn, f"{name} {role} matches {drawn.get(text)}")
                drawn[text] = role
            if name == "mono":
                continue  # Four gray inks. Weight and underline keep the roles apart.
            pairs = set()
            for role in ROLES:
                fg, bg = theme_named(name).colour(role)
                pair = (nearest(fg, 16), nearest(bg, 16) if bg else None)
                self.assertNotIn(pair, pairs, f"{name} {role}")
                pairs.add(pair)

    def test_depths_emit_that_colour(self) -> None:
        line = (("X", Style("accent")),)
        true = ansi(line, theme_named("dark", "24"))
        self.assertIn("\x1b[38;2;88;184;248m", true)
        indexed = ansi(line, theme_named("dark", "256"))
        self.assertIn(f"38;5;{nearest('#58b8f8', 256)}", indexed)
        basic = ansi(line, theme_named("dark", "16"))
        self.assertIn("94", basic)  # Bright blue, the cell accent lands in.
        plain = ansi(line, theme_named("dark", "none"))
        self.assertNotIn("\x1b", plain)
        self.assertEqual(plain, "X")

    def test_a_reply_cannot_write_its_own_codes(self) -> None:
        text = ansi((("a\x1b[31m;\x07b", Style("text")),), theme_named("dark"))
        self.assertNotIn("\x1b[31", text)
        self.assertIn(clean("a\x1b[31m;\x07b"), text)

    def test_links_are_http_only(self) -> None:
        ok = ansi((("docs", Style("link", link="https://example.test/a")),), theme_named("dark"))
        self.assertIn("\x1b]8;;https://example.test/a\x1b\\", ok)
        bad = ansi((("docs", Style("link", link="javascript:alert(1)")),), theme_named("dark"))
        self.assertNotIn("]8;", bad)
        off = ansi((("docs", Style("link", link="https://example.test")),), theme_named("dark", "none"))
        self.assertNotIn("\x1b", off)


class Switches(unittest.TestCase):
    def test_depth_order(self) -> None:
        for no_color, force, no, term, colorterm, tty, depth in DEPTHS:
            theme = pick_theme(
                FakeSettings(), _env(term, colorterm, no, force), no_color=no_color, tty=tty,
            )
            self.assertEqual(
                theme.depth, depth,
                f"no_color={no_color} FORCE={force!r} NO={no!r} TERM={term!r} tty={tty}",
            )

    def test_name_order(self) -> None:
        for origin, value, env_name, background, fgbg, name in NAMES_FROM:
            env = {"TERM": "xterm-256color", "COLORTERM": "truecolor"}
            if env_name:
                env["BRAIN_THEME"] = env_name
            if fgbg:
                env["COLORFGBG"] = fgbg
            theme = pick_theme(Settings(origin, value), env, background)
            self.assertEqual(theme.name, name, f"{origin} {value!r} {env_name!r} {background!r} {fgbg!r}")

    def test_colour_is_empty_when_off(self) -> None:
        theme = pick_theme(FakeSettings(), {"NO_COLOR": "1", "TERM": "xterm-256color"})
        self.assertEqual(theme.colour("text"), ("", ""))
        self.assertEqual(theme.name, "dark")


class Osc11(unittest.TestCase):
    def _run(self, arrivals: list[tuple[float, bytes]]) -> tuple[str, bytes]:
        ask = BackgroundAsk()
        out = bytearray()
        for at, data in arrivals:
            out += ask.feed(data, at)
        out += ask.finish()
        return ask.colour, bytes(out)

    def test_a_whole_reply_in_time(self) -> None:
        reply = b"\x1b]11;rgb:0000/0000/0000\x07"
        colour, typed = self._run([(0.02, reply + b"hi")])
        self.assertEqual(colour, "#000000")
        self.assertEqual(typed, b"hi")
        self.assertNotIn(b"\x1b", typed)

    def test_late_cut_and_missing_replies_are_not_typed(self) -> None:
        late = b"\x1b]11;rgb:ffff/ffff/ffff\x07"
        colour, typed = self._run([(0.2, late + b"ab")])
        self.assertEqual(colour, "")
        self.assertEqual(typed, b"ab")

        colour, typed = self._run([(0.02, b"\x1b]11;rgb:0000/0000")])
        self.assertEqual(colour, "")
        self.assertEqual(typed, b"")

        colour, typed = self._run([(0.04, b"yo")])
        self.assertEqual(colour, "")
        self.assertEqual(typed, b"yo")

    def test_a_reply_split_across_reads(self) -> None:
        colour, typed = self._run([
            (0.01, b"\x1b]11;rgb:ffff/ffff/"),
            (0.04, b"ffff\x1b\\Z"),
        ])
        self.assertEqual(colour, "#ffffff")
        self.assertEqual(typed, b"Z")

    def test_keys_during_the_wait_stay(self) -> None:
        colour, typed = self._run([(0.03, b"\x1b[A\x1b]11;#010203\x07")])
        self.assertEqual(parse_colour("#010203"), colour)
        self.assertEqual(typed, b"\x1b[A")

    def test_query_echo_is_not_a_colour_or_a_key(self) -> None:
        colour, typed = self._run([(0.01, BackgroundAsk().query() + b"q")])
        self.assertEqual(colour, "")
        self.assertEqual(typed, b"q")


if __name__ == "__main__":
    unittest.main()
