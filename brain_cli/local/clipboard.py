"""Copy text with the system tool, or with OSC 52 when that tool is not the person's."""

from __future__ import annotations

import base64
import os
import platform
import subprocess
import threading
from collections.abc import Mapping

from ..contracts import Terminal
from . import _place

_TOOLS = ("pbcopy", "wl-copy", "xclip", "clip.exe")


def copy(text: str, term: Terminal, *, env: Mapping[str, str] | None = None) -> str:
    """Copy text. Returns pbcopy, wl-copy, xclip, clip.exe or osc52."""
    env_map = dict(os.environ if env is None else env)
    if not _place.ssh_session(env_map):
        tool = _choose(env_map)
        if tool and _send(tool, text, env_map):
            return tool
    term.write_raw(_place.wrap_osc(_osc52(text), env_map))
    return "osc52"


def _choose(env: Mapping[str, str]) -> str | None:
    path = env.get("PATH", "")
    system = platform.system()
    if _place.wsl(env) and _place.which("clip.exe", path):
        return "clip.exe"
    if system == "Darwin" and _place.which("pbcopy", path):
        return "pbcopy"
    if system == "Windows" and _place.which("clip.exe", path):
        return "clip.exe"
    if env.get("WAYLAND_DISPLAY") and _place.which("wl-copy", path):
        return "wl-copy"
    if env.get("DISPLAY") and _place.which("xclip", path):
        return "xclip"
    for name in _TOOLS:
        if _place.which(name, path):
            return name
    return None


def _send(name: str, text: str, env: Mapping[str, str]) -> bool:
    found = _place.which(name, env.get("PATH", ""))
    if not found:
        return False
    argv = [found, "-selection", "clipboard", "-in"] if name == "xclip" else [found]
    data = _bytes(name, text)
    proc = subprocess.Popen(
        _place.argv_for(argv), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, env=dict(env), **_place.no_window(),
    )

    def feed() -> None:
        # A full pipe and a child that reads until end-of-file would deadlock on one thread.
        try:
            assert proc.stdin is not None
            proc.stdin.write(data)
            proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass

    threading.Thread(target=feed, daemon=True).start()
    try:
        code = proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        # xclip stays running so the selection survives. Anything else is a failure.
        if name == "xclip":
            return True
        proc.kill()
        proc.wait(timeout=2)
        return False
    return code == 0


def _bytes(name: str, text: str) -> bytes:
    # clip.exe reads a pipe as UTF-16. The others take UTF-8.
    if name == "clip.exe":
        return b"\xff\xfe" + text.encode("utf-16le")
    return text.encode("utf-8")


def _osc52(text: str) -> str:
    payload = base64.b64encode(text.encode("utf-8")).decode("ascii")
    return f"\x1b]52;c;{payload}\x07"
