"""Open an https link in a graphical browser. Never over ssh, never a text browser."""

from __future__ import annotations

import errno
import os
import subprocess
import tempfile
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
        # startfile ignores PATH and would open the system browser. A caller that
        # passed env is choosing the tools, so a missing one stays an error.
        if os.name == "nt" and env is None:
            try:
                os.startfile(url)  # type: ignore[attr-defined]
            except OSError:
                raise BrainError("config", "No graphical browser is installed.", "Copy the link instead.") from None
            return "startfile"
        raise BrainError("config", "No graphical browser is installed.", "Copy the link instead.")
    spilled = ""
    run_env = dict(env_map)
    wrapped = _place.argv_for([*argv, url])
    # CreateProcess refuses a command line of 32767 characters or more.
    if os.name == "nt" and len(subprocess.list2cmdline(wrapped)) >= 32767:
        try:
            spilled = _url_file(url)
        except OSError:
            raise BrainError("usage", "That link is too long to open.", "Copy the link instead.") from None
        run_env["BRAIN_URL_FILE"] = spilled
        wrapped = _place.argv_for([*argv, spilled])
    try:
        try:
            done = subprocess.run(
                wrapped, env=run_env, timeout=10, check=False,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **_place.no_window(),
            )
        except subprocess.TimeoutExpired:
            raise BrainError("config", "The browser did not start.", "Copy the link instead.") from None
        except OSError as error:
            # One argument cannot be a megabyte on Linux. Windows has its own limit.
            winerror = getattr(error, "winerror", None)
            if error.errno == errno.E2BIG or winerror == 206:
                raise BrainError("usage", "That link is too long to open.", "Copy the link instead.") from None
            raise BrainError("config", "No graphical browser is installed.", "Copy the link instead.") from None
        if done.returncode != 0:
            raise BrainError("config", "The browser did not open the link.", "Copy the link instead.")
        return _place.tool_name(argv[0])
    finally:
        if spilled:
            try:
                os.unlink(spilled)
            except OSError:
                pass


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
            found = _place.which(name, path, pathext=env.get("PATHEXT"))
            if found:
                return [found]
    if _system() == "Darwin":
        found = _place.which("open", path, pathext=env.get("PATHEXT"))
        if found:
            return [found]
    for name in ("xdg-open", "open"):
        found = _place.which(name, path, pathext=env.get("PATHEXT"))
        if found and not _place.is_text_browser(found):
            return [found]
    return None


def _url_file(url: str) -> str:
    """A short path whose bytes are the link. The command line cannot hold it."""
    fd, name = tempfile.mkstemp(prefix="brain-url-")
    try:
        os.write(fd, url.encode("utf-8"))
    except OSError:
        os.close(fd)
        try:
            os.unlink(name)
        except OSError:
            pass
        raise
    os.close(fd)
    return name


def _system() -> str:
    if os.name == "nt":
        return "Windows"
    return os.uname().sysname
