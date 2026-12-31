"""The home picture: blue rain, the brain, the name, and a ring.

The shapes are the ones the 0.3 client drew. Colour is a role, so a theme
can tint them. Motion is optional; a still frame still shows every part.
"""

from __future__ import annotations

import math
from typing import Any

from brain_cli.contracts import Canvas, Style

# Printable ASCII, the digital-rain alphabet, drawn here in the brand role.
RAIN_ASCII = "".join(chr(code) for code in range(0x21, 0x7E))
SWEEP_FRAMES = 16
HOLD_ON = 52
BAND = 0.16
PULSE_BAND = 0.18
BADGE_GAP = 8
# The held sweep hides the ring. A still frame keeps one, so motion off is the whole picture.
HERO_RING = 0.62


BRAIN_RAW = '\n                                          -++++++=+%%%%%%%@@@+++:\n                                   ::###@@@@@@@@@@@*=======+@@@@%****\n                               -**%@@%##+:      -=%@*:         ++*@%%@%+=\n                           :=%@@**+=         *#%=  #@-   -+#   :+@=  =*@@%*-\n                        -#%@@#=:  -%%:   *::*@+:   #@-   #@+  =@#-       =@@%+\n                      +%@@+=-      @*   :#@@*:   +@@-     #@=%#:  @+   :   =%@@+\n                   :*@@#-       ++*@*    =@*    #@#       =@#-    @#+*%@#    -%@%=\n                 :+%@*-  ::  +@@%@@@%%%%%@*    :@#     %#:=@+     @+           -%@#\n                =@@*:   :#%=@#-          #=   *@@*     : =@#:     @#==*%*   ##+  +@@=\n               -@@= :-   :@@+    *@#:         +@@*      *@+     -#@+--=*-  *@+-   -%@*\n             :#@@+  -%@@@@@-      -#@*-       +@-*=   =@#-    :#@*:      +@+    :+ :%@@\n             #@@-        +@  #*:    *@%     =#:+#@@*#==:    :#@#:     :+%@- :-  =@= =@@\n            %@@-   @*    -+  =%%+    #@     =%=@ *#=*=@:     %@-     =%%=   =@#+*@#-=@@\n           +@%:    =%%-  :+-   =@#   *@     -*=@=*%%+=@:     #%    -%%+          -  *%@@-\n          -@@-       #@  :%=    @*   *@        -###++=#-:::::+@=--*@*:              ::#@@\n          -@@:  ##:  #@        =@%:  *@+         == -=##%%%%%%%%*==:        -@%#**@#   @@+\n          -@@:  @-   #@:        =:  :#@*          =#@%=:            :#@=   *@+:::      @@+\n          -@@:  =*%- :*@* =@#     +#@@%   +*@@@@@@%+:    =**********##=  -%@%##=       @@+\n           =@@=  +@%:  :#@@%*=   %@%=   =@%=           :#@+----------   +@#---:=  #@-  @@+\n            -%@%= ::  -##-+*   :@@+:  =%%*@*       -=@@@%       ::::::+@%==++=  -=%* :%@%:\n              =%@%*+:  :      *@%-  =%@=   :   -***%#----       =******+       =%#= =%@#\n                -=*@@%%++++++*@@+   --     :=#%@+=:         :+**************+:::---#@@=\n                   :++++@@@@@@@#        :-#@*=:         :*##@@#**********####@@@@@@@*:\n                             =@@=      :%%+         -+#%@@@%@@@%%#****########%@@%:\n                              =@@#=:          :-*#@@@%@@%#%+=--:-======+++++++#@@#\n                                +#@@@@%%%%%%%@@@@@@@# -=%#-#@@@@#++++*++++++*#@@@\n                                   =++++++++++   +@@%:   +@==**+**-*#####*###@@@:\n                                                  :#@%-  %@%=+**++****++++#%@@+:\n                                                    -%@#= -%@@%%@%#%@%@%@@%#+\n                                                      =#@%- :#@@%+====++=:\n                                                        -@@%- -#@%=\n                                                          =%@#*+%@@:\n'
WORD_RAW = '\n                  -#@@:                                    :**+                              \n                  *@@:                                     **+  -**                         \n                  *@@:                                          +@@                         \n          :*#@****%@@:   -#%##@%+ :#@@#%%@@*   :*%#**@%=  +@@* +%@@***-+%@@=   +%@#-        \n          %@@-    *@@:  +@@:   #@@ :@@=  :@@*  %@@=: :=:   @@*  +@@     :@@*    %#          \n          @@@:    *@@:  @@@*+++*## :@@=   @@#  :*@@@@%*:   @@*  +@@      :@@#  *@           \n          @@@:    *@@:  %@@:       :@@=   @@#  :   -=%@@:  @@*  +@@       :@@++@-           \n          =@@%=:::#@@:   #@@*:::+* :@@=   @@#  @*-:::*@*   @@*  +@@--==    -@@@*            \n            =========:    :=++++=  ====: ====- -=++++=    -===:  :+++=:     +@#             \n                                                                        :: -@%              \n                                                                        #@%@*               \n'


def _rows(raw: str) -> list[str]:
    return [line.rstrip() for line in raw.splitlines() if line.strip()]


def sweep(tick: int) -> tuple[str, float]:
    """In from nothing to full, hold, then back out. front is how far the edge has travelled."""
    sweep_n = SWEEP_FRAMES
    cycle = sweep_n * 2 + HOLD_ON
    phase = tick % cycle
    travel = 1.0 + BAND
    if phase < sweep_n:
        return "in", phase / max(1, sweep_n - 1) * travel
    if phase < sweep_n + HOLD_ON:
        return "on", travel
    out_at = phase - sweep_n - HOLD_ON
    return "out", out_at / max(1, sweep_n - 1) * travel


def level(pos: float, phase: str, front: float) -> float:
    if phase == "on":
        return 1.0
    fade_in = phase == "in"
    if fade_in:
        if pos > front:
            return 0.0
        if pos < front - BAND:
            return 1.0
        return (front - pos) / BAND
    if pos > front:
        return 1.0
    if pos < front - BAND:
        return 0.0
    return 1.0 - (front - pos) / BAND


def ring_front(tick: int) -> float | None:
    """Expanding ring. It starts once the name has finished fading in. None while it rests."""
    cycle = SWEEP_FRAMES * 2 + HOLD_ON
    at = (tick - SWEEP_FRAMES) % cycle
    if at >= SWEEP_FRAMES:
        return None
    return at / max(1, SWEEP_FRAMES - 1) * (1.0 + PULSE_BAND)


def badge_lines(version: str) -> tuple[str, str, str]:
    return (
        f"Density Brain CLI v{version}",
        "densitysystems.tech",
        "github.com/densitysystems/",
    )


def _fit(text: str, width: int) -> str:
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width <= 3:
        return text[:width]
    return text[:width - 3] + "..."


def _shade(amount: float, edge: bool, role: str) -> Style | None:
    if amount <= 0.04 and not edge:
        return None
    if edge or amount > 0.92:
        return Style(role, bold=True)
    if amount < 0.45:
        return Style(role, dim=True)
    return Style(role, bold=amount > 0.7)


def _new_drop(col: int, height: int) -> dict[str, Any]:
    length = 8 + (col * 5) % max(6, height // 3)
    return {
        "col": col,
        "row": (col * 11) % max(1, height),
        "length": length,
        "speed": 1 + (col % 3),
        "chars": [
            RAIN_ASCII[(col * 13 + index * 7) % len(RAIN_ASCII)]
            for index in range(height + length + 2)
        ],
    }


def _step_drop(drop: dict[str, Any], step: int, height: int) -> None:
    if step % drop["speed"] != 0:
        return
    drop["row"] += 1
    chars: list[str] = drop["chars"]
    chars[drop["row"] % len(chars)] = RAIN_ASCII[(step + drop["col"] * 3) % len(RAIN_ASCII)]
    if drop["row"] - drop["length"] > height:
        fresh = _new_drop(drop["col"], height)
        fresh["row"] = 0
        drop.clear()
        drop.update(fresh)


class Art:
    """Paints one frame. draw stays still; advance is what moves the rain."""

    def __init__(self) -> None:
        # Tick 0 is an empty fade. Open on the held picture so the brain is there at once.
        self.tick = SWEEP_FRAMES
        self.drops: list[dict[str, Any]] = []
        self.drop_cols = 0
        self.drop_rows = 0

    def advance(self) -> None:
        self.tick += 1
        if self.drops:
            for drop in self.drops:
                _step_drop(drop, self.tick, self.drop_rows)

    def paint(self, canvas: Canvas, *, motion: bool, version: str, bottom: int = 2) -> None:
        rows, cols = canvas.rows, canvas.cols
        room = max(0, rows - max(0, bottom))
        if room <= 0 or cols <= 0:
            return
        if motion:
            self._ensure(cols, room)
            phase, front = sweep(self.tick)
            ring = ring_front(self.tick)
            drops = self.drops
        else:
            phase, front = "on", 1.0 + BAND
            ring = HERO_RING
            drops = [_new_drop(col, room) for col in range(cols)]
        self._rain(canvas, drops, room)
        brain = _rows(BRAIN_RAW)
        word = _rows(WORD_RAW)
        if room < len(brain) or cols < max(len(line) for line in brain) + 2:
            self._title(canvas, room, cols, version)
            return
        self._picture(canvas, brain, word, cols, room, phase, front, ring)
        self._badge(canvas, brain, rows, cols, version)

    def _ensure(self, cols: int, room: int) -> None:
        if self.drops and self.drop_cols == cols and self.drop_rows == room:
            return
        self.drop_cols = cols
        self.drop_rows = room
        self.drops = [_new_drop(col, room) for col in range(cols)]

    def _rain(self, canvas: Canvas, drops: list[dict[str, Any]], room: int) -> None:
        for drop in drops:
            chars: list[str] = drop["chars"]
            for trail in range(drop["length"]):
                y = drop["row"] - trail
                if y < 0 or y >= room:
                    continue
                if trail == 0:
                    style = Style("brand", bold=True)
                else:
                    style = Style("brand", dim=trail > drop["length"] // 2)
                canvas.put(y, drop["col"], chars[y % len(chars)], style)

    def _title(self, canvas: Canvas, room: int, cols: int, version: str) -> None:
        lines = [badge_lines(version)[0], badge_lines(version)[1]]
        width = min(cols, max(len(line) for line in lines) + 4)
        top = max(0, (room - (len(lines) + 2)) // 2)
        left = max(0, (cols - width) // 2)
        style = Style("accent", bold=True, block=True)
        for offset in range(len(lines) + 2):
            y = top + offset
            if 0 <= y < room:
                canvas.put(y, left, " " * width, style)
        for index, line in enumerate(lines):
            y = top + 1 + index
            if 0 <= y < room:
                canvas.put(y, left + 2, _fit(line, max(0, width - 2)), style)

    def _picture(
        self,
        canvas: Canvas,
        brain: list[str],
        word: list[str],
        cols: int,
        room: int,
        phase: str,
        front: float,
        ring: float | None,
    ) -> None:
        self._glyph(canvas, brain, cols, room, phase, front, ring, on_brain=True)
        self._glyph(canvas, word, cols, room, phase, front, None, on_brain=False)

    def _glyph(
        self,
        canvas: Canvas,
        rows: list[str],
        cols: int,
        room: int,
        phase: str,
        front: float,
        ring: float | None,
        *,
        on_brain: bool,
    ) -> None:
        if not rows:
            return
        width = max(len(line) for line in rows)
        left = max(0, (cols - width) // 2)
        top = max(0, (room - len(rows)) // 2)
        if on_brain:
            self._brain(canvas, rows, left, top, room, phase, front, ring)
            return
        span = max(1, width - 1)
        for by, line in enumerate(rows):
            y = top + by
            if y < 0 or y >= room:
                continue
            for bx, ch in enumerate(line):
                if ch == " ":
                    continue
                pos = bx / span
                amount = level(pos, phase, front)
                edge = phase != "on" and abs(pos - front) < BAND * 0.35 and amount > 0
                style = _shade(amount, edge, "accent")
                if style is not None:
                    canvas.put(y, left + bx, ch, style)

    def _brain(
        self,
        canvas: Canvas,
        brain: list[str],
        left: int,
        top: int,
        room: int,
        phase: str,
        front: float,
        ring: float | None,
    ) -> None:
        width = max(len(line) for line in brain)
        height = len(brain)
        cx = (width - 1) / 2
        cy = (height - 1) / 2
        max_r = math.hypot(cx * 0.45, cy) or 1
        for by, line in enumerate(brain):
            y = top + by
            if y < 0 or y >= room:
                continue
            for bx, ch in enumerate(line):
                if ch == " ":
                    continue
                dist = math.hypot((bx - cx) * 0.45, by - cy)
                pos = dist / max_r
                amount = level(pos, phase, front)
                edge = phase != "on" and abs(pos - front) < BAND * 0.28 and amount > 0
                style = _shade(amount, edge, "brand")
                if ring is not None:
                    gap = abs(pos - ring)
                    if gap < PULSE_BAND:
                        glow = 1.0 - gap / PULSE_BAND
                        if glow > 0.12:
                            style = Style("link", bold=glow > 0.45)
                if style is None:
                    continue
                canvas.put(y, left + bx, ch, style)

    def _badge(self, canvas: Canvas, brain: list[str], rows: int, cols: int, version: str) -> None:
        lines = badge_lines(version)
        side = (cols - max(len(line) for line in brain)) // 2
        if rows - 3 < len(brain) or side < 0:
            return
        style = Style("accent", bold=True)
        inner = max(len(line) for line in lines)
        width, height = inner + 4, len(lines) + 2
        if side < width + 2:
            line = "   ".join(lines[:2])
            canvas.put(rows - 3, max(0, (cols - len(line)) // 2), _fit(line, cols), style)
            return
        left = (side - width) // 2
        top = rows - BADGE_GAP - height
        if top < 0 or top + height > rows:
            return
        bar = "+" + "-" * (width - 2) + "+"
        canvas.put(top, left, bar, style)
        canvas.put(top + height - 1, left, bar, style)
        for index, line in enumerate(lines):
            canvas.put(top + 1 + index, left, "| " + line.ljust(inner) + " |", style)
