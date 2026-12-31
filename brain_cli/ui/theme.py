"""Roles, not raw colours. Dark keeps the electric blue and the gold.

Pure blue on black was the unreadable hint in early builds. Every text role
here is at least 4.5 to 1 against the ground it sits on.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from ..contracts import Role, Setting, Settings

NAMES = ("dark", "light", "contrast", "mono")
CHOICES = ("auto", *NAMES)
ROLES: tuple[Role, ...] = (
    "text", "hint", "accent", "brand", "you", "brain", "code", "head", "link",
    "add", "remove", "error", "warn", "ok", "select",
)

# Page ground, then each role as (foreground, background). Empty background
# means the terminal's own ground, which the page colour stands in for.
_LOOKS: dict[str, tuple[str, dict[str, tuple[str, str]]]] = {
    "dark": ("#07111c", {
        "text": ("#f2f6fb", ""),
        "hint": ("#a8d0e8", ""),
        "accent": ("#58b8f8", ""),
        "brand": ("#e8b028", ""),
        "head": ("#68e8f8", ""),
        "link": ("#30c0c8", ""),
        "add": ("#20c060", ""),
        "ok": ("#50f868", ""),
        "remove": ("#ff6955", ""),
        "error": ("#e66441", ""),
        "warn": ("#f8d830", ""),
        "you": ("#f2f6fb", "#0000aa"),
        "brain": ("#f4f7fb", "#1c2838"),
        "code": ("#e8b028", "#10161e"),
        "select": ("#07111c", "#e8b028"),
    }),
    "light": ("#f6f3ec", {
        "text": ("#182028", ""),
        "hint": ("#0020a0", ""),
        "accent": ("#4030a8", ""),
        "brand": ("#806800", ""),
        "head": ("#383850", ""),
        "link": ("#006088", ""),
        "add": ("#007030", ""),
        "remove": ("#a00010", ""),
        "warn": ("#182028", "#ffd24a"),
        "error": ("#ffffff", "#a00010"),
        "ok": ("#f6f3ec", "#007030"),
        "you": ("#062033", "#6eb0f0"),
        "brain": ("#182028", "#a8a8a8"),
        "code": ("#3d2e00", "#fff1c9"),
        "select": ("#ffffff", "#0020a0"),
    }),
    "contrast": ("#000000", {
        "text": ("#ffffff", ""),
        "hint": ("#ffff55", ""),
        "accent": ("#55ffff", ""),
        "brand": ("#e8b028", ""),
        "head": ("#ffffff", "#000000"),
        "link": ("#ff55ff", ""),
        "add": ("#55ff55", ""),
        "ok": ("#00cd00", ""),
        "remove": ("#ff5555", ""),
        "error": ("#e66441", ""),
        "warn": ("#000000", "#f8d830"),
        "you": ("#000000", "#55ffff"),
        "brain": ("#ffffff", "#484848"),
        "code": ("#000000", "#e8b028"),
        "select": ("#000000", "#ffffff"),
    }),
    # Gray has four inks in a 16-colour terminal. Weight and underline, applied
    # when the line is drawn, keep the roles apart where the ink cannot.
    "mono": ("#000000", {
        "text": ("#ffffff", ""),
        "hint": ("#d8d8d8", ""),
        "accent": ("#8a8a8a", ""),
        "brand": ("#ffffff", ""),
        "you": ("#000000", "#ffffff"),
        "brain": ("#000000", "#d8d8d8"),
        "code": ("#000000", "#8a8a8a"),
        "head": ("#ffffff", "#000000"),
        "link": ("#d8d8d8", "#000000"),
        "add": ("#8a8a8a", "#000000"),
        "remove": ("#ffffff", "#000000"),
        "error": ("#ffffff", "#000000"),
        "warn": ("#d8d8d8", ""),
        "ok": ("#8a8a8a", ""),
        "select": ("#000000", "#ffffff"),
    }),
}

SETTINGS = [
    Setting(
        key="screen.theme",
        default="auto",
        help="Which colours to use: auto, dark, light, contrast or mono.",
        kind="choice",
        choices=CHOICES,
        env="BRAIN_THEME",
    ),
]


_HEX = re.compile(r"#([0-9A-Fa-f]{6}|[0-9A-Fa-f]{3})")
_RGB = re.compile(r"rgb:([0-9A-Fa-f]{1,4})/([0-9A-Fa-f]{1,4})/([0-9A-Fa-f]{1,4})")


def _channel(text: str) -> int:
    width = len(text) * 4
    return round(int(text, 16) * 255 / ((1 << width) - 1))


def _rgb(colour: str) -> tuple[int, int, int]:
    hexes = colour[1:]
    red, green, blue = (int(hexes[i:i + 2], 16) for i in (0, 2, 4))
    return red, green, blue


def _linear(channel: int) -> float:
    value = channel / 255
    if value <= 0.04045:
        return value / 12.92
    return ((value + 0.055) / 1.055) ** 2.4


def luminance(colour: str) -> float:
    red, green, blue = _rgb(colour)
    return 0.2126 * _linear(red) + 0.7152 * _linear(green) + 0.0722 * _linear(blue)


def parse_colour(text: str) -> str:
    """A background report, as `#rrggbb`, or nothing when it is not one."""
    if not text:
        return ""
    rgb = _RGB.search(text)
    if rgb:
        red, green, blue = (_channel(part) for part in rgb.groups())
        return f"#{red:02x}{green:02x}{blue:02x}"
    found = _HEX.search(text)
    if not found:
        return ""
    raw = found.group(1)
    if len(raw) == 3:
        raw = "".join(ch * 2 for ch in raw)
    return f"#{raw.lower()}"


class Theme:
    def __init__(self, name: str, depth: str, background: str, roles: dict[str, tuple[str, str]]) -> None:
        self.name = name
        self.depth = depth  # "24", "256", "16" or "none"
        self.background = background
        self._roles = roles

    @property
    def coloured(self) -> bool:
        return self.depth != "none"

    def colour(self, role: Role) -> tuple[str, str]:
        """Foreground and background as `#rrggbb`. Background is empty on the page ground."""
        if not self.coloured:
            return "", ""
        return self._roles[role]


def theme_named(name: str, depth: str = "24") -> Theme:
    background, roles = _LOOKS[name]
    return Theme(name, depth, background, roles)


def pick_theme(
    settings: Settings,
    env: Mapping[str, str],
    background: str = "",
    *,
    no_color: bool = False,
    tty: bool = True,
) -> Theme:
    """The theme this run should draw.

    `--no-color` wins, then `FORCE_COLOR`, then `NO_COLOR`, then `TERM=dumb`,
    then a pipe. `auto` uses the OSC 11 background, then `COLORFGBG`, then dark.
    A flag beats `BRAIN_THEME`, which beats the settings file.
    """
    name = _requested(settings, env)
    if name == "auto":
        name = _detect(background, env)
    return theme_named(name, _depth(env, no_color=no_color, tty=tty))


def _requested(settings: Settings, env: Mapping[str, str]) -> str:
    origin = "default"
    try:
        origin = settings.origin("screen.theme") or "default"
    except (AttributeError, TypeError):
        origin = "default"
    raw = settings.get("screen.theme")
    chosen = str(raw).strip().lower() if isinstance(raw, str) else ""
    if chosen not in CHOICES:
        chosen = ""
    if origin == "flag" and chosen:
        return chosen
    from_env = str(env.get("BRAIN_THEME", "")).strip().lower()
    if from_env in CHOICES:
        return from_env
    if chosen:
        return chosen
    return "auto"


def _detect(background: str, env: Mapping[str, str]) -> str:
    colour = parse_colour(background)
    if colour:
        return "light" if luminance(colour) >= 0.5 else "dark"
    kind = _colorfgbg(env.get("COLORFGBG", ""))
    return kind or "dark"


def _colorfgbg(value: str) -> str:
    parts = value.split(";")
    if len(parts) < 2:
        return ""
    try:
        bg = int(parts[1])
    except ValueError:
        return ""
    if bg < 0 or bg > 15:
        return ""
    # 7 is the light gray, 8 is the bright black. The rest of the brights are light.
    if bg == 7 or bg >= 9:
        return "light"
    return "dark"


def _depth(env: Mapping[str, str], *, no_color: bool, tty: bool) -> str:
    if no_color:
        return "none"
    if "FORCE_COLOR" in env:
        return _force(env.get("FORCE_COLOR", ""))
    if env.get("NO_COLOR"):
        return "none"
    if env.get("TERM", "") == "dumb":
        return "none"
    if not tty:
        return "none"
    if env.get("COLORTERM", "").lower() in ("truecolor", "24bit"):
        return "24"
    term = env.get("TERM", "").lower()
    if "direct" in term or "truecolor" in term:
        return "24"
    if "256" in term:
        return "256"
    return "16"


def _force(value: str) -> str:
    text = value.strip().lower()
    if text in ("0", "false", "no"):
        return "none"
    if text in ("", "1", "true", "yes"):
        return "16"
    if text == "2":
        return "256"
    if text.isdigit() and int(text) >= 3:
        return "24"
    if text.isdigit() and int(text) <= 0:
        return "none"
    return "16"


class BackgroundAsk:
    """OSC 11, with a short wait. A late, cut or missing reply is never typed.

    Feed every byte the terminal sends, including ones that arrive after the
    wait. Only a whole reply inside the wait becomes the background.
    """

    def __init__(self, timeout: float = 0.1) -> None:
        self.timeout = timeout
        self.colour = ""
        self._buf = bytearray()

    def query(self) -> bytes:
        return b"\x1b]11;?\x07"

    def feed(self, data: bytes, at: float) -> bytes:
        self._buf.extend(data)
        return self._drain(at <= self.timeout)

    def finish(self) -> bytes:
        out = self._drain(False)
        self._buf.clear()  # A cut reply stops here. It is not typed.
        return out

    def _drain(self, accept: bool) -> bytes:
        out = bytearray()
        while self._buf:
            kind, size, colour = _scan(self._buf)
            if kind == "prefix":
                break
            if kind == "complete":
                if accept and colour and not self.colour:
                    self.colour = colour
                del self._buf[:size]
                continue
            if kind == "drop":
                del self._buf[:size]
                continue
            out.append(self._buf.pop(0))
        return bytes(out)


def _scan(buf: bytearray) -> tuple[str, int, str]:
    """Classify a reply at the front of buf: complete, prefix, drop or no."""
    if not buf.startswith(b"\x1b"):
        return "no", 0, ""
    if len(buf) == 1:
        return "prefix", 0, ""
    if buf[1:2] != b"]":
        return "no", 0, ""
    if len(buf) == 2:
        return "prefix", 0, ""
    if not buf.startswith(b"\x1b]11;"):
        head = buf[2:]
        if b"11;".startswith(head):
            return "prefix", 0, ""
        return "no", 0, ""
    payload = bytes(buf[5:])
    if payload == b"":
        return "prefix", 0, ""
    if payload.startswith(b"?"):
        return _terminated(buf, payload, 1, "")
    if payload.startswith(b"#"):
        return _hash(buf, payload[1:])
    if b"rgb:".startswith(payload):
        return "prefix", 0, ""
    if payload.startswith(b"rgb:"):
        return _rgb_reply(buf, payload[4:])
    return "drop", 5, ""


def _terminated(buf: bytearray, payload: bytes, body: int, colour: str) -> tuple[str, int, str]:
    rest = payload[body:]
    if rest == b"" or rest == b"\x1b":
        return "prefix", 0, ""
    if rest.startswith(b"\x07"):
        return "complete", 5 + body + 1, colour
    if rest.startswith(b"\x1b\\"):
        return "complete", 5 + body + 2, colour
    return "drop", 5 + body, ""


def _hash(buf: bytearray, digits: bytes) -> tuple[str, int, str]:
    got = bytearray()
    for byte in digits:
        if byte in b"0123456789abcdefABCDEF" and len(got) < 6:
            got.append(byte)
            continue
        if len(got) == 6:
            colour = parse_colour("#" + got.decode())
            return _terminated(buf, b"#" + digits, 7, colour)
        return "drop", 5, ""
    if len(got) < 6:
        return "prefix", 0, ""
    return "prefix", 0, ""


def _rgb_reply(buf: bytearray, body: bytes) -> tuple[str, int, str]:
    parts: list[bytes] = []
    current = bytearray()
    for index, byte in enumerate(body):
        if byte in b"0123456789abcdefABCDEF" and len(current) < 4:
            current.append(byte)
            continue
        if byte == ord("/") and len(parts) < 2 and current:
            parts.append(bytes(current))
            current = bytearray()
            continue
        if len(parts) == 2 and current and byte in (0x07, 0x1B):
            parts.append(bytes(current))
            colour = parse_colour("rgb:" + "/".join(part.decode() for part in parts))
            return _terminated(buf, b"rgb:" + body, 4 + index, colour)
        return "drop", 5, ""
    return "prefix", 0, ""
