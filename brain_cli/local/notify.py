"""Ring when a long answer finishes and this window is not the one in front."""

from __future__ import annotations

import os
from collections.abc import Mapping

from ..contracts import Setting, Terminal, clean
from . import _place

SETTINGS = [
    Setting(
        key="chat.notify",
        default=20,
        help="Seconds before a finished answer rings, 0 is never.",
        kind="int",
    ),
]


def done(
    title: str,
    term: Terminal,
    seconds: float = 0,
    *,
    limit: float = 20,
    focused: bool | None = None,
    env: Mapping[str, str] | None = None,
) -> str:
    """Ring and return osc9, osc777 or bell. Return '' when this answer should stay quiet.

    `seconds` is how long the answer took. `limit` is `chat.notify`; 0 never rings.
    `focused` True means the window is in front. None means the terminal could not say,
    so a long answer still rings.
    """
    if limit <= 0 or seconds <= limit or focused is True:
        return ""
    env_map = dict(os.environ if env is None else env)
    kind = _kind(env_map)
    text = " ".join(clean(title).split()) or "Done"
    term.write_raw(_place.wrap_osc(_sequence(kind, text), env_map))
    return kind


def _kind(env: Mapping[str, str]) -> str:
    program = env.get("TERM_PROGRAM", "")
    term = env.get("TERM", "")
    if program in {"iTerm.app", "WezTerm", "ghostty", "Hyper"} or env.get("WT_SESSION"):
        return "osc9"
    if program == "kitty" or "kitty" in term:
        return "osc9"
    if env.get("VTE_VERSION"):
        return "osc777"
    return "bell"


def _sequence(kind: str, title: str) -> str:
    if kind == "osc9":
        return f"\x1b]9;{title}\x07"
    if kind == "osc777":
        safe = title.replace(";", ",")
        return f"\x1b]777;notify;{safe};{safe}\x07"
    return "\a"
