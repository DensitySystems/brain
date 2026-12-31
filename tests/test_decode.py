"""Lane 09: every key and every paste, from bytes, with no terminal."""

import random
import sys
import time
import unittest
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain_cli.contracts import Key, Paste, Scroll, clean  # noqa: E402
from brain_cli.ui.decode import DISABLE, ENABLE, Decoder  # noqa: E402


def _ctrl(letter: str) -> Key:
    """What a legacy Ctrl byte means. A few of them are a plain key."""
    special = {"h": Key("backspace"), "i": Key("tab"), "m": Key("enter")}
    if letter in special:
        return special[letter]
    return Key(letter, ctrl=True)


def sequences() -> list[tuple[str, bytes, list]]:
    """Sequences these terminals actually send. One row, one expectation."""
    rows: list[tuple[str, bytes, list]] = []

    def add(source: str, raw: bytes, expected: list) -> None:
        rows.append((source, raw, expected))

    arrows = (("A", "up"), ("B", "down"), ("C", "right"), ("D", "left"))
    mods = (
        (2, {"shift": True}),
        (3, {"alt": True}),
        (4, {"alt": True, "shift": True}),
        (5, {"ctrl": True}),
        (6, {"ctrl": True, "shift": True}),
        (7, {"ctrl": True, "alt": True}),
        (8, {"ctrl": True, "alt": True, "shift": True}),
    )
    for letter, name in arrows:
        add("xterm", f"\x1b[{letter}".encode(), [Key(name)])
        add("screen", f"\x1bO{letter}".encode(), [Key(name)])
        for number, flags in mods:
            add("xterm", f"\x1b[1;{number}{letter}".encode(), [Key(name, **flags)])

    # Home and End, four spellings each.
    for source, raw, name in (
        ("xterm", b"\x1b[H", "home"),
        ("Terminal.app", b"\x1bOH", "home"),
        ("screen", b"\x1b[1~", "home"),
        ("GNOME Terminal", b"\x1b[7~", "home"),
        ("xterm", b"\x1b[F", "end"),
        ("Terminal.app", b"\x1bOF", "end"),
        ("screen", b"\x1b[4~", "end"),
        ("GNOME Terminal", b"\x1b[8~", "end"),
    ):
        add(source, raw, [Key(name)])

    for number, name in (
        (11, "f1"), (12, "f2"), (13, "f3"), (14, "f4"), (15, "f5"),
        (17, "f6"), (18, "f7"), (19, "f8"), (20, "f9"), (21, "f10"),
        (23, "f11"), (24, "f12"),
    ):
        add("xterm", f"\x1b[{number}~".encode(), [Key(name)])
    for letter, name in (("P", "f1"), ("Q", "f2"), ("R", "f3"), ("S", "f4")):
        add("Terminal.app", f"\x1bO{letter}".encode(), [Key(name)])
    add("xterm", b"\x1b[1;2P", [Key("f1", shift=True)])
    add("xterm", b"\x1b[11;5~", [Key("f1", ctrl=True)])
    add("tmux", b"\x1b[15;5~", [Key("f5", ctrl=True)])
    add("tmux", b"\x1b[3~", [Key("delete")])
    add("tmux", b"\x1b[2~", [Key("insert")])
    add("tmux", b"\x1b[5~", [Key("pageup")])
    add("tmux", b"\x1b[6~", [Key("pagedown")])
    add("tmux", b"\x1b[5;5~", [Key("pageup", ctrl=True)])
    add("tmux", b"\x1b[6;5~", [Key("pagedown", ctrl=True)])
    add("tmux", b"\x1b[3;5~", [Key("delete", ctrl=True)])
    add("GNOME Terminal", b"\x1b[1;5H", [Key("home", ctrl=True)])
    add("GNOME Terminal", b"\x1b[1;5F", [Key("end", ctrl=True)])
    add("iTerm2", b"\x1b[1;2H", [Key("home", shift=True)])
    add("iTerm2", b"\x1b[1;2F", [Key("end", shift=True)])
    add("xterm", b"\x1b[Z", [Key("tab", shift=True)])
    for letter, name in (("a", "up"), ("b", "down"), ("c", "right"), ("d", "left")):
        add("GNOME Terminal", f"\x1b[{letter}".encode(), [Key(name, shift=True)])

    # Kitty CSI u, including Shift+Enter, which has no legacy byte.
    add("kitty", b"\x1b[13;2u", [Key("enter", shift=True)])
    add("kitty", b"\x1b[13;3u", [Key("enter", alt=True)])
    add("kitty", b"\x1b[13;5u", [Key("enter", ctrl=True)])
    add("kitty", b"\x1b[13;6u", [Key("enter", ctrl=True, shift=True)])
    add("kitty", b"\x1b[13;4u", [Key("enter", alt=True, shift=True)])
    add("kitty", b"\x1b[13;7u", [Key("enter", ctrl=True, alt=True)])
    add("kitty", b"\x1b[9;2u", [Key("tab", shift=True)])
    add("kitty", b"\x1b[9;5u", [Key("tab", ctrl=True)])
    add("kitty", b"\x1b[127;5u", [Key("backspace", ctrl=True)])
    add("kitty", b"\x1b[127;3u", [Key("backspace", alt=True)])
    add("kitty", b"\x1b[32;5u", [Key("space", ctrl=True)])
    add("kitty", b"\x1b[97;5u", [Key("a", ctrl=True)])
    add("kitty", b"\x1b[97;6u", [Key("a", ctrl=True, shift=True)])
    add("kitty", b"\x1b[97;3u", [Key("a", alt=True)])
    add("kitty", b"\x1b[97;2u", [Key("a", shift=True)])
    add("kitty", b"\x1b[27u", [Key("esc")])
    add("kitty", b"\x1b[27;3u", [Key("esc", alt=True)])
    add("kitty", b"\x1b[97;5:2u", [Key("a", ctrl=True)])  # A repeat is another press.
    add("kitty", b"\x1b[97;5:3u", [])  # A release is not a key.
    add("kitty", b"\x1b[97;2;65u", [Key("A")])  # The text is what was typed.
    add("kitty", b"\x1b[57376u", [Key("f13")])
    add("iTerm2", b"\x1b[13;2:1u", [Key("enter", shift=True)])

    # xterm modifyOtherKeys. Windows Terminal sends the same for Shift+Enter.
    add("Windows Terminal", b"\x1b[27;2;13~", [Key("enter", shift=True)])
    add("Windows Terminal", b"\x1b[27;5;13~", [Key("enter", ctrl=True)])
    add("Windows Terminal", b"\x1b[27;3;13~", [Key("enter", alt=True)])
    add("Windows Terminal", b"\x1b[27;6;13~", [Key("enter", ctrl=True, shift=True)])
    add("xterm", b"\x1b[27;5;9~", [Key("tab", ctrl=True)])
    add("xterm", b"\x1b[27;5;105~", [Key("i", ctrl=True)])
    add("Windows Terminal", b"\x1b[27;5;8~", [Key("backspace", ctrl=True)])
    add("xterm", b"\x1b[27;2;32~", [Key("space", shift=True)])

    for index, letter in enumerate("abcdefghijklmnopqrstuvwxyz"):
        add("xterm", bytes([index + 1]), [_ctrl(letter)])
    # Alt is Esc, then the key. Every one of these terminals does that.
    alt_from = (
        "xterm", "iTerm2", "Terminal.app", "GNOME Terminal",
        "tmux", "screen", "Windows Terminal", "kitty",
    )
    for index, letter in enumerate("abcdefghijklmnopqrstuvwxyz"):
        add(alt_from[index % len(alt_from)], b"\x1b" + letter.encode(), [Key(letter, alt=True)])

    add("xterm", b"a", [Key("a")])
    add("xterm", b"A", [Key("A")])
    add("xterm", b" ", [Key("space")])
    add("xterm", b"+", [Key("+")])
    add("xterm", b"\r", [Key("enter")])
    add("xterm", b"\n", [Key("j", ctrl=True)])
    add("xterm", b"\t", [Key("tab")])
    add("xterm", b"\x7f", [Key("backspace")])
    add("Windows Terminal", b"\x08", [Key("backspace")])
    add("xterm", b"\x1b\r", [Key("enter", alt=True)])
    add("iTerm2", b"\x1b\x7f", [Key("backspace", alt=True)])
    add("iTerm2", b"\x1bA", [Key("A", alt=True)])
    add("xterm", b"\x1b\x01", [Key("a", ctrl=True, alt=True)])
    add("xterm", b"\x1b\x1b[A", [Key("up", alt=True)])
    add("GNOME Terminal", b"\x1b\x1b[1;5C", [Key("right", ctrl=True, alt=True)])
    add("xterm", "日".encode(), [Key("日")])
    add("xterm", "é".encode(), [Key("é")])
    add("Windows Terminal", "👋".encode(), [Key("👋")])
    add("xterm", b"\x1b[200~hi\x1b[201~", [Paste("hi")])
    add("GNOME Terminal", b"\x1b[200~a\r\nb\x1b[201~", [Paste("a\nb")])
    add("iTerm2", b"\x1b[200~\x1b[31mred\x07\x1b[201~", [Paste("[31mred")])
    add("xterm", b"\x1b[<64;1;1M", [Scroll(-1)])
    add("xterm", b"\x1b[<65;20;5M", [Scroll(1)])
    add("Windows Terminal", b"\x1b[<80;3;3M", [Scroll(-1)])  # Ctrl+wheel is still a wheel.
    add("GNOME Terminal", b"\x1b[M" + bytes((96, 33, 33)), [Scroll(-1)])
    add("tmux", b"\x1b[M" + bytes((97, 40, 40)), [Scroll(1)])
    add("screen", b"\x1bOM", [Key("enter")])  # Keypad enter.
    add("xterm", b"\x1bOp", [Key("0")])
    return rows


class Decode(unittest.TestCase):
    def test_table_whole_and_split_at_every_byte(self) -> None:
        table = sequences()
        self.assertGreaterEqual(len(table), 150)
        sources = {source for source, _raw, _expected in table}
        for name in (
            "xterm", "kitty", "iTerm2", "Terminal.app", "Windows Terminal",
            "GNOME Terminal", "tmux", "screen",
        ):
            self.assertIn(name, sources)
        seen: dict[bytes, list] = {}
        for source, raw, expected in table:
            if raw in seen:
                self.assertEqual(seen[raw], expected, source)
                continue
            seen[raw] = expected
            self.assertEqual(Decoder().feed(raw), expected, source)
            part = Decoder()
            got: list = []
            for index in range(len(raw)):
                got += part.feed(raw[index:index + 1])
            self.assertEqual(got, expected, source + " split")
            self.assertEqual(part.flush(), [], source + " held bytes")

    def test_lone_esc_is_esc_only_after_flush(self) -> None:
        dec = Decoder()
        self.assertEqual(dec.feed(b"\x1b"), [])
        self.assertEqual(dec.flush(), [Key("esc")])
        # The bytes of Up, arriving apart, are still Up. Flush is not in between.
        dec = Decoder()
        self.assertEqual(dec.feed(b"\x1b"), [])
        self.assertEqual(dec.feed(b"["), [])
        self.assertEqual(dec.feed(b"A"), [Key("up")])
        # A partial sequence is a late Esc, not a guessed arrow, and the rest is typed.
        dec = Decoder()
        self.assertEqual(dec.feed(b"\x1b[1;5"), [])
        self.assertEqual(dec.flush()[0], Key("esc"))
        self.assertNotIn(Key("up"), dec.flush())

    def test_unknown_sequence_is_dropped_whole(self) -> None:
        raw = b"\x1b[999~"
        dec = Decoder()
        got: list = []
        for index in range(len(raw)):
            got += dec.feed(raw[index:index + 1])
        self.assertEqual(got, [])
        self.assertEqual(dec.feed(b"hello"), [Key(ch) for ch in "hello"])
        # A finished colour reply, split or not, types nothing. The next letter does.
        colour = b"\x1b]11;rgb:0000/0000/0000\x07"
        self.assertEqual(Decoder().feed(colour), [])
        dec = Decoder()
        got = []
        for index in range(len(colour)):
            got += dec.feed(colour[index:index + 1])
        self.assertEqual(got, [])
        self.assertEqual(dec.feed(b"z"), [Key("z")])
        click = b"\x1b[<0;4;4M\x1b[<0;4;4m"
        self.assertEqual(Decoder().feed(click + b"q"), [Key("q")])

    def test_fallback_paste_only_when_a_break_arrives_with_the_keys(self) -> None:
        self.assertEqual(Decoder().feed(b"one\ntwo"), [Paste("one\ntwo")])
        self.assertEqual(Decoder().feed(b"ab\r"), [Key("a"), Key("b"), Key("enter")])
        self.assertEqual(Decoder().feed(b"ab\r\n"), [Key("a"), Key("b"), Key("enter")])
        self.assertEqual(Decoder().feed(b"ab\r\ncd"), [Paste("ab\ncd")])
        self.assertEqual(Decoder().feed(b"\r\n"), [Key("enter")])
        # The same bytes, one at a time, are keys. The fallback is only a burst.
        dec = Decoder()
        got: list = []
        for byte in b"one\ntwo":
            got += dec.feed(bytes([byte]))
        self.assertEqual(
            got,
            [Key("o"), Key("n"), Key("e"), Key("j", ctrl=True), Key("t"), Key("w"), Key("o")],
        )

    def test_utf8_split_anywhere_and_bad_utf8(self) -> None:
        raw = "日é👋".encode()
        whole = Decoder().feed(raw)
        self.assertEqual(whole, [Key("日"), Key("é"), Key("👋")])
        for cut in range(len(raw) + 1):
            dec = Decoder()
            got = dec.feed(raw[:cut]) + dec.feed(raw[cut:])
            self.assertEqual(got, whole, cut)
        dec = Decoder()
        self.assertEqual(dec.feed(raw[:1]), [])
        self.assertEqual(dec.feed(raw[1:3]), [Key("日")])
        dec = Decoder()
        self.assertEqual(dec.feed("é".encode()[:1]), [])
        self.assertEqual(dec.flush(), [])
        self.assertEqual(dec.feed(b"a"), [Key("a")])
        # Bad lead, an overlong encoding, a lone continuation, then a real letter.
        events = Decoder().feed(b"\xff\xfe\xc0\x80\x80a")
        self.assertEqual(events, [Key("a")])
        names = [event.name for event in Decoder().feed(b"\xff" + "é".encode() + b"\x80b") if isinstance(event, Key)]
        self.assertEqual(names, ["é", "b"])

    def test_five_megabyte_paste_is_one_event(self) -> None:
        body = b"hello\r\n\x00\x07\x1b[31m" + (b"y" * (5 * 1024 * 1024))
        raw = b"\x1b[200~" + body + b"\x1b[201~"
        dec = Decoder()
        started = time.perf_counter()
        events: list = []
        for index in range(0, len(raw), 4096):
            events += dec.feed(raw[index:index + 4096])
        took = time.perf_counter() - started
        self.assertLess(took, 1.0, f"took {took:.3f}s")
        self.assertEqual(len(events), 1)
        self.assertIsInstance(events[0], Paste)
        text = events[0].text
        self.assertTrue(text.startswith("hello\n"))
        self.assertNotIn("\x00", text)
        self.assertNotIn("\x07", text)
        self.assertNotIn("\x1b", text)
        self.assertIn("[31m", text)
        self.assertEqual(len(text), len("hello\n[31m") + 5 * 1024 * 1024)
        for ch in text:
            self.assertTrue(ch == "\n" or unicodedata.category(ch) != "Cc")

    def test_paste_matches_clean(self) -> None:
        samples = [bytes(range(128)), "é\x00\t\r\n→".encode(), b"", b"\r\n\r"]
        for body in samples:
            got = Decoder().feed(b"\x1b[200~" + body + b"\x1b[201~")
            self.assertEqual(got, [Paste(clean(body.decode("utf-8")))])

    def test_random_bytes_then_a_plain_a(self) -> None:
        rng = random.Random(237)
        data = bytearray(rng.randbytes(1_000_000))
        # A bracketed paste that never closes would hold the following key.
        # Random data almost never contains one; make sure this run does not.
        marker = b"\x1b[200~"
        found = data.find(marker)
        while found >= 0:
            data[found] = 0x20
            found = data.find(marker, found)
        dec = Decoder()
        steps = 0
        while steps < len(data):
            size = 1 + (data[steps] % 5)
            dec.feed(bytes(data[steps:steps + size]))
            steps += size
        self.assertGreaterEqual(steps, 1_000_000)
        dec.flush()
        self.assertEqual(dec.feed(b"a"), [Key("a")])

    def test_enable_asks_and_is_not_typed_if_echoed(self) -> None:
        self.assertIn("\x1b[?2004h", ENABLE)
        self.assertIn("\x1b[>4;1m", ENABLE)
        self.assertIn("\x1b[>1u", ENABLE)
        self.assertEqual(Decoder().feed(ENABLE.encode() + DISABLE.encode()), [])
        self.assertEqual(Decoder().feed(ENABLE.encode() + b"a"), [Key("a")])


if __name__ == "__main__":
    unittest.main()
