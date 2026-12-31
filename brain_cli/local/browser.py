"""Open an https link in a graphical browser. Never over ssh, never a text browser."""

from __future__ import annotations

import errno
import os
import subprocess
import unicodedata
import urllib.parse
from collections.abc import Mapping

from ..contracts import BrainError
from . import _place


def open(url: str, *, env: Mapping[str, str] | None = None) -> str:
    """Open url. Returns the program that was used."""
    env_map = dict(os.environ if env is None else env)
    if _place.ssh_session(env_map):
        raise BrainError("refused", "A browser is not opened over ssh.", "Copy the link instead.")
    _check(url)
    argv = _argv(env_map)
    if argv is None:
        if os.name == "nt":
            try:
                os.startfile(url)  # type: ignore[attr-defined]
            except OSError:
                raise BrainError("config", "No graphical browser is installed.", "Copy the link instead.") from None
            return "startfile"
        raise BrainError("config", "No graphical browser is installed.", "Copy the link instead.")
    try:
        done = subprocess.run(
            _place.argv_for([*argv, url]), env=env_map, timeout=10, check=False,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **_place.no_window(),
        )
    except subprocess.TimeoutExpired:
        raise BrainError("config", "The browser did not start.", "Copy the link instead.") from None
    except OSError as error:
        # One argument cannot be a megabyte on Linux. Say so instead of a traceback.
        if error.errno == errno.E2BIG:
            raise BrainError("usage", "That link is too long to open.", "Copy the link instead.") from None
        raise BrainError("config", "No graphical browser is installed.", "Copy the link instead.") from None
    if done.returncode != 0:
        raise BrainError("config", "The browser did not open the link.", "Copy the link instead.")
    return _place.tool_name(argv[0])


def _check(url: str) -> None:
    if not url or any(unicodedata.category(ch) == "Cc" for ch in url):
        raise BrainError("usage", "Only an https link can be opened.", "Copy the link instead.")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme.lower() != "https" or not parts.netloc:
        raise BrainError("usage", "Only an https link can be opened.", "Copy the link instead.")


def _argv(env: Mapping[str, str]) -> list[str] | None:
    custom = (env.get("BROWSER") or "").strip()
    if custom:
        parts = _place.split_command(custom)
        if not parts:
            return None
        if _place.is_text_browser(parts[0]):
            raise BrainError("refused", "That browser only shows text.", "Copy the link instead.")
        return parts
    path = env.get("PATH", "")
    if _place.wsl(env):
        for name in ("wslview", "explorer.exe"):
            found = _place.which(name, path)
            if found:
                return [found]
    if _system() == "Darwin":
        found = _place.which("open", path)
        if found:
            return [found]
    for name in ("xdg-open", "open"):
        found = _place.which(name, path)
        if found and not _place.is_text_browser(found):
            return [found]
    return None


def _system() -> str:
    if os.name == "nt":
        return "Windows"
    return os.uname().sysname
