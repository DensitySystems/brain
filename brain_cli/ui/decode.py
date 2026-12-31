"""Bytes from a terminal in, keys and pastes out.

Nothing here opens a terminal, so every sequence is a table. A lone Esc is
held until flush(), which the screen calls after 25 ms of silence: a late Esc
is better than a key the person did not press. Shift+Enter has no legacy
byte, so ENABLE asks for the two protocols that can send it; a terminal that
does not know one ignores it.
"""

from __future__ import annotations

import unicodedata

from ..contracts import InputEvent, Key, Paste, Scroll, clean

# Bracketed paste, xterm modifyOtherKeys for keys with no ordinary form, and
# kitty's disambiguation. Shift+Enter needs one of the last two.
ENABLE = "\x1b[?2004h\x1b[>4;1m\x1b[>1u"
DISABLE = "\x1b[<u\x1b[>4;0m\x1b[?2004l"

_PASTE_END = b"\x1b[201~"
_PASTE_CAP = 16 * 1024 * 1024  # Above the 5 MB proof, so that one stays one event.
_OSC_CAP = 8192
# clean() walks every character. ASCII has no category to ask about: drop the
# C0 controls and DEL after the same newline and tab rules, which is what clean does.
_ASCII_DROP = str.maketrans("", "", "".join(chr(i) for i in range(32) if i != 10) + "\x7f")

# CSI letter, SS3 letter, and the ~ number all name the same keys.
_LETTER = {
    "A": "up", "B": "down", "C": "right", "D": "left",
    "H": "home", "F": "end",
    "P": "f1", "Q": "f2", "R": "f3", "S": "f4",
    "Z": "tab",
}
_RXVT_SHIFT = {"a": "up", "b": "down", "c": "right", "d": "left"}
_SS3 = {
    **_LETTER,
    "M": "enter",
    "j": "*", "k": "+", "l": ",", "m": "-", "n": ".", "o": "/",
    "p": "0", "q": "1", "r": "2", "s": "3", "t": "4",
    "u": "5", "v": "6", "w": "7", "x": "8", "y": "9",
}
_TILDE = {
    1: "home", 2: "insert", 3: "delete", 4: "end",
    5: "pageup", 6: "pagedown", 7: "home", 8: "end",
    11: "f1", 12: "f2", 13: "f3", 14: "f4", 15: "f5",
    17: "f6", 18: "f7", 19: "f8", 20: "f9", 21: "f10",
    23: "f11", 24: "f12",
}
# Kitty's functional keys that are not already a Unicode character.
_CODE = {
    9: "tab", 13: "enter", 27: "esc", 8: "backspace", 127: "backspace", 32: "space",
    57358: "capslock", 57359: "scrolllock", 57360: "numlock",
    57361: "printscreen", 57362: "pause", 57363: "menu",
}
for _n in range(13, 36):
    _CODE[57376 + (_n - 13)] = f"f{_n}"


def _mods(group: list[int | None]) -> tuple[bool, bool, bool, int]:
    """ctrl, alt, shift, and the kitty event (1 press, 2 repeat, 3 release)."""
    mod = 1
    event = 1
    if group:
        if group[0] is not None:
            mod = group[0]
        if len(group) > 1 and group[1] is not None:
            event = group[1]
    if mod < 1:
        mod = 1
    bits = mod - 1
    # Meta has no flag of its own; it is the same key as Alt on this keyboard.
    return bool(bits & 4), bool(bits & 2) or bool(bits & 32), bool(bits & 1), event


def _groups(text: str) -> list[list[int | None]] | None:
    if not text:
        return []
    out: list[list[int | None]] = []
    for part in text.split(";"):
        group: list[int | None] = []
        for sub in part.split(":"):
            if not sub:
                group.append(None)
            elif sub.isdigit() and len(sub) <= 8:
                group.append(int(sub))
            else:
                return None
        out.append(group)
    return out


def _c0(code: int) -> Key:
    """The legacy one-byte form. Several of these are also a plain key."""
    if code in (8, 127):
        return Key("backspace")
    if code == 9:
        return Key("tab")
    if code == 10:
        return Key("j", ctrl=True)  # Enter is CR. LF is ctrl+j, the newline.
    if code == 13:
        return Key("enter")
    if code == 0:
        return Key("space", ctrl=True)
    if 1 <= code <= 26:
        return Key(chr(ord("a") + code - 1), ctrl=True)
    if code == 28:
        return Key("\\", ctrl=True)
    if code == 29:
        return Key("]", ctrl=True)
    if code == 30:
        return Key("^", ctrl=True)
    if code == 31:
        return Key("_", ctrl=True)
    return Key("esc")


def _char_key(ch: str, ctrl: bool = False, alt: bool = False, shift: bool = False) -> Key:
    code = ord(ch)
    if code < 32 or code == 127:
        base = _c0(code)
        return Key(base.name, base.ctrl or ctrl, alt, base.shift or shift)
    if ch == " ":
        return Key("space", ctrl, alt, shift)
    return Key(ch, ctrl, alt, shift)


def _from_code(code: int, ctrl: bool, alt: bool, shift: bool, event: int = 1) -> list[InputEvent]:
    if event == 3 or code < 0 or code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
        return []
    named = _CODE.get(code)
    if named:
        return [Key(named, ctrl, alt, shift)]
    if code < 32:
        key = _c0(code)
        return [Key(key.name, True, alt, shift)]
    ch = chr(code)
    # A private-use key we do not know must not be typed into the draft.
    if unicodedata.category(ch) in ("Cc", "Cs", "Co", "Cn"):
        return []
    return [_char_key(ch, ctrl, alt, shift)]


def _text_keys(points: list[int]) -> list[InputEvent] | None:
    chars: list[str] = []
    for code in points:
        if code < 32 or code == 127 or code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
            return None
        ch = chr(code)
        if unicodedata.category(ch)[0] == "C":
            return None
        chars.append(ch)
    if not chars:
        return None
    return [_char_key(ch) for ch in chars]


def _wheel(button: int) -> list[InputEvent]:
    if button & 64:
        low = button & 3
        if low == 0:
            return [Scroll(-1)]
        if low == 1:
            return [Scroll(1)]
    return []


def _decode_at(buf: bytearray, index: int) -> tuple[str | None, int]:
    """One Unicode character at index. 0 means wait, -1 means this byte is bad."""
    if index >= len(buf):
        return None, 0
    lead = buf[index]
    if lead < 0x80:
        return chr(lead), 1
    if 0xC2 <= lead <= 0xDF:
        need = 2
    elif 0xE0 <= lead <= 0xEF:
        need = 3
    elif 0xF0 <= lead <= 0xF4:
        need = 4
    else:
        return None, -1
    if index + need > len(buf):
        return None, 0
    try:
        text = bytes(buf[index:index + need]).decode("utf-8")
    except UnicodeDecodeError:
        return None, -1
    if len(text) != 1:
        return None, -1
    return text, need


def _paste_text(body: bytes) -> str:
    if body.isascii():
        text = body.decode("ascii").replace("\r\n", "\n").replace("\r", "\n").expandtabs(4)
        return text.translate(_ASCII_DROP)
    return clean(body.decode("utf-8", "replace"))


def _interior_break(text: str) -> bool:
    """A line break with something after it, not a final Enter on one line."""
    body = text[:-2] if text.endswith("\r\n") else text[:-1] if text.endswith(("\n", "\r")) else text
    return "\n" in body or "\r" in body


def _keys_from_text(text: str) -> list[InputEvent]:
    out: list[InputEvent] = []
    i = 0
    while i < len(text):
        if text[i] == "\r" and i + 1 < len(text) and text[i + 1] == "\n":
            out.append(Key("enter"))
            i += 2
            continue
        out.append(_char_key(text[i]))
        i += 1
    return out


def _find_final(buf: bytearray, start: int) -> int:
    """Index of the CSI final byte, -1 if it has not arrived, -2 if it cannot."""
    i = start
    limit = min(len(buf), start + 256)
    while i < limit:
        byte = buf[i]
        if 0x40 <= byte <= 0x7E:
            return i
        if 0x20 <= byte <= 0x3F:
            i += 1
            continue
        return -2
    if len(buf) > start + 256:
        return -2
    return -1


def _with_alt(event: InputEvent) -> InputEvent:
    if isinstance(event, Key):
        return Key(event.name, event.ctrl, True, event.shift)
    return event


class Decoder:
    """One terminal's bytes, in whatever pieces they arrive."""

    def __init__(self) -> None:
        self._buf = bytearray()
        self._paste = False
        self._scan = 0

    def feed(self, data: bytes) -> list[InputEvent]:
        if data:
            self._buf += data
        return self._drain(False)

    def flush(self) -> list[InputEvent]:
        """Nothing came for 25 ms. A lone Esc is Esc. An open paste keeps waiting."""
        return self._drain(True)

    def _drain(self, final: bool) -> list[InputEvent]:
        out: list[InputEvent] = []
        while self._buf:
            before = len(self._buf)
            if self._paste:
                if not self._pull_paste(out):
                    break
            elif self._buf[0] == 0x1B:
                if not self._pull_esc(out, final):
                    break
            elif not self._pull_plain(out, final):
                break
            if len(self._buf) >= before:
                # A step that consumes nothing would spin. A paste may legitimately wait.
                break
        return out

    def _pull_paste(self, out: list[InputEvent]) -> bool:
        idx = self._buf.find(_PASTE_END, self._scan)
        if idx < 0:
            self._scan = max(0, len(self._buf) - (len(_PASTE_END) - 1))
            if len(self._buf) <= _PASTE_CAP:
                return False
            # No end marker and more than we will hold. Give back what we have.
            keep = len(_PASTE_END) - 1
            body = bytes(self._buf[:-keep])
            del self._buf[:-keep]
            self._paste = False
            self._scan = 0
            out.append(Paste(_paste_text(body)))
            return True
        body = bytes(self._buf[:idx])
        del self._buf[:idx + len(_PASTE_END)]
        self._paste = False
        self._scan = 0
        out.append(Paste(_paste_text(body)))
        return True

    def _pull_plain(self, out: list[InputEvent], final: bool) -> bool:
        chars: list[str] = []
        i = 0
        buf = self._buf
        while i < len(buf):
            if buf[i] == 0x1B:
                break
            ch, size = _decode_at(buf, i)
            if size == 0:
                break
            if size < 0:
                i += 1
                continue
            chars.append(ch or "")
            i += size
        if i == 0:
            if buf and buf[0] != 0x1B and final:
                # The rest of a character is not coming. Drop it, do not type it.
                del buf[0:1]
                return True
            return False
        text = "".join(chars)
        if _interior_break(text):
            # Many keys at once, with a line break in the middle: a paste.
            # Only when they arrived together. One key at a time stays keys.
            out.append(Paste(clean(text)))
        else:
            out.extend(_keys_from_text(text))
        del buf[:i]
        return True

    def _pull_esc(self, out: list[InputEvent], final: bool) -> bool:
        buf = self._buf
        if len(buf) == 1:
            if not final:
                return False
            out.append(Key("esc"))
            del buf[:1]
            return True
        second = buf[1]
        if second == 0x1B:
            return self._pull_double(out, final)
        if second == 0x5D:  # OSC. A colour reply must not land in the draft.
            return self._pull_osc(out, final)
        if second == 0x5B:
            return self._pull_csi(out, final)
        if second == 0x4F:
            return self._pull_ss3(out, final)
        return self._pull_alt(out, final)

    def _pull_double(self, out: list[InputEvent], final: bool) -> bool:
        """Esc before a sequence is Alt. Esc Esc alone is Alt+Esc."""
        buf = self._buf
        if len(buf) < 3:
            if not final:
                return False
            out.append(Key("esc", alt=True))
            del buf[:2]
            return True
        if buf[2] not in (0x5B, 0x4F):
            out.append(Key("esc", alt=True))
            del buf[:2]
            return True
        saved = buf[0]
        del buf[:1]
        start = len(out)
        if not self._pull_esc(out, False):
            buf.insert(0, saved)
            return False
        for i in range(start, len(out)):
            out[i] = _with_alt(out[i])
        return True

    def _pull_osc(self, out: list[InputEvent], final: bool) -> bool:
        buf = self._buf
        bel = buf.find(b"\x07", 2)
        st = buf.find(b"\x1b\\", 2)
        ends = [n for n in (bel, st) if n >= 0]
        if ends:
            at = min(ends)
            del buf[:at + (1 if buf[at] == 7 else 2)]
            return True
        if not final and len(buf) <= _OSC_CAP:
            return False
        if len(buf) == 2:
            out.append(Key("esc"))
            del buf[:1]
            return True
        # A reply that never finished. None of it is typed.
        del buf[:]
        return True

    def _pull_alt(self, out: list[InputEvent], final: bool) -> bool:
        ch, size = _decode_at(self._buf, 1)
        if size == 0:
            if not final:
                return False
            out.append(Key("esc"))
            del self._buf[:1]
            return True
        if size < 0:
            out.append(Key("esc"))
            del self._buf[:1]
            return True
        out.append(_char_key(ch or "", alt=True))
        del self._buf[:1 + size]
        return True

    def _pull_csi(self, out: list[InputEvent], final: bool) -> bool:
        end = _find_final(self._buf, 2)
        if end < 0:
            if not final:
                return False
            out.append(Key("esc"))
            del self._buf[:1]
            return True
        body = bytes(self._buf[2:end + 1])
        final_b = chr(body[-1])
        params = body[:-1]
        private = ""
        if params and params[:1] in b"?>=!<":
            private = chr(params[0])
            params = params[1:]
        while params and 0x20 <= params[-1] <= 0x2F:
            params = params[:-1]
        # X10 mouse: ESC [ M then three payload bytes that are not parameters.
        if private == "" and not params and final_b == "M":
            if len(self._buf) < end + 1 + 3:
                if not final:
                    return False
                del self._buf[:min(len(self._buf), end + 1 + 3)]
                return True
            payload = bytes(self._buf[end + 1:end + 4])
            del self._buf[:end + 4]
            button = payload[0] - 32
            if button >= 0:
                out.extend(_wheel(button))
            return True
        if params == b"200" and final_b == "~" and private == "":
            del self._buf[:end + 1]
            self._paste = True
            self._scan = 0
            return True
        del self._buf[:end + 1]
        out.extend(_csi_events(private, params, final_b))
        return True

    def _pull_ss3(self, out: list[InputEvent], final: bool) -> bool:
        buf = self._buf
        if len(buf) < 3:
            if not final:
                return False
            out.append(Key("esc"))
            del buf[:1]
            return True
        third = buf[2]
        if 0x40 <= third <= 0x7E:
            name = _SS3.get(chr(third))
            del buf[:3]
            if name:
                # A word ("up", "f1") is a key. One character is the keypad symbol.
                if len(name) == 1:
                    out.append(_char_key(name))
                else:
                    out.append(Key(name, shift=(name == "tab")))
            return True
        if third in b"0123456789;:":
            end = _find_final(buf, 2)
            if end < 0:
                if not final:
                    return False
                out.append(Key("esc"))
                del buf[:1]
                return True
            params = bytes(buf[2:end])
            final_b = chr(buf[end])
            del buf[:end + 1]
            out.extend(_csi_events("", params, final_b))
            return True
        out.append(Key("esc"))
        del buf[:1]
        return True


def _csi_events(private: str, params: bytes, final: str) -> list[InputEvent]:
    # Membership, not a substring: "" is in every string, and that is not a marker.
    if private in {"?", ">", "=", "!"}:
        return []
    text = params.decode("ascii", "replace")
    if private == "<":
        return _sgr(text, final)
    groups = _groups(text)
    if groups is None:
        return []
    if final in "Mm" and groups:
        first = groups[0][0] if groups[0] else None
        if first is not None and first >= 64 and final == "M":
            return _wheel(first)
        return []
    if final == "u":
        return _csi_u(groups)
    if final == "~":
        return _tilde(groups)
    if final in _RXVT_SHIFT and not groups:
        return [Key(_RXVT_SHIFT[final], shift=True)]
    if final in _LETTER:
        return _letter(final, groups)
    return []


def _sgr(text: str, final: str) -> list[InputEvent]:
    # `m` is a button release. The wheel notch is the press, `M`.
    if final != "M":
        return []
    head = text.split(";", 1)[0]
    if not head.isdigit():
        return []
    return _wheel(int(head))


def _letter(final: str, groups: list[list[int | None]]) -> list[InputEvent]:
    ctrl = alt = shift = False
    event = 1
    if len(groups) == 1:
        if groups[0] and groups[0][0] not in (None, 1):
            return []
    elif len(groups) >= 2:
        first = groups[0][0] if groups[0] else None
        if first not in (None, 1):
            return []
        ctrl, alt, shift, event = _mods(groups[1])
    if event == 3:
        return []
    if final == "Z":
        shift = True
    return [Key(_LETTER[final], ctrl, alt, shift)]


def _tilde(groups: list[list[int | None]]) -> list[InputEvent]:
    if not groups or not groups[0] or groups[0][0] is None:
        return []
    number = groups[0][0]
    # xterm modifyOtherKeys: CSI 27 ; modifier ; code ~
    if number == 27 and len(groups) >= 3 and groups[2] and groups[2][0] is not None:
        ctrl, alt, shift, event = _mods(groups[1] if len(groups) > 1 else [])
        return _from_code(groups[2][0], ctrl, alt, shift, event)
    name = _TILDE.get(number)
    if not name:
        return []
    ctrl = alt = shift = False
    event = 1
    if len(groups) >= 2:
        ctrl, alt, shift, event = _mods(groups[1])
    if event == 3:
        return []
    return [Key(name, ctrl, alt, shift)]


def _csi_u(groups: list[list[int | None]]) -> list[InputEvent]:
    if not groups or not groups[0] or groups[0][0] is None:
        return []
    code = groups[0][0]
    ctrl = alt = shift = False
    event = 1
    if len(groups) >= 2 and groups[1]:
        ctrl, alt, shift, event = _mods(groups[1])
    if event == 3:
        return []
    points = [n for n in groups[2] if n is not None] if len(groups) >= 3 else []
    if points and code == 0:
        return _text_keys(points) or []
    # The text is what would be typed. Modifiers that change the meaning stay.
    if points and not ctrl and not alt:
        typed = _text_keys(points)
        if typed is not None:
            return typed
    return _from_code(code, ctrl, alt, shift, event)
