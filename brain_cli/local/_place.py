"""Where this process is sitting: ssh, tmux, a tool on PATH. Not a plug-in."""

from __future__ import annotations

import os
import shlex
from collections.abc import Mapping, Sequence
from pathlib import Path

TEXT_BROWSERS = frozenset({"lynx", "w3m", "links", "elinks", "links2"})


def ssh_session(env: Mapping[str, str]) -> bool:
    """A remote shell. A tool here would copy on the wrong machine."""
    return any(env.get(key) for key in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"))


def multiplexer(env: Mapping[str, str]) -> str:
    """'tmux', 'screen', or '' so an OSC sequence can be wrapped."""
    term = env.get("TERM", "")
    if env.get("TMUX") or env.get("TMUX_PANE") or term.startswith("tmux"):
        return "tmux"
    if env.get("STY") or term.startswith("screen"):
        return "screen"
    return ""


def wsl(env: Mapping[str, str]) -> bool:
    return bool(env.get("WSL_DISTRO_NAME") or env.get("WSL_INTEROP"))


def which(name: str, path: str, *, pathext: str | None = None) -> str | None:
    """An executable on this PATH. Windows also finds PATHEXT suffixes."""
    if os.name != "nt":
        suffixes: Sequence[str] = ("",)
    else:
        raw = os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD") if pathext is None else pathext
        suffixes = tuple(part for part in raw.split(";") if part) or (".COM", ".EXE", ".BAT", ".CMD")
    for folder in path.split(os.pathsep):
        if not folder:
            continue
        base = Path(folder) / name
        candidates = [base] if os.name != "nt" else [Path(str(base) + suffix) for suffix in suffixes]
        for candidate in candidates:
            if candidate.is_file() and (os.name == "nt" or os.access(candidate, os.X_OK)):
                return str(candidate)
    return None


def split_command(value: str) -> list[str]:
    """Split an editor or browser value that may quote a path with spaces."""
    value = value.strip()
    if not value:
        return []
    if os.name == "nt":
        return split_windows(value)
    return shlex.split(value, posix=True)


def split_windows(value: str) -> list[str]:
    """Quote-aware split that keeps backslashes. shlex would eat them."""
    parts: list[str] = []
    buf: list[str] = []
    quoted = False
    for ch in value:
        if ch == '"':
            quoted = not quoted
            continue
        if ch == " " and not quoted:
            if buf:
                parts.append("".join(buf))
                buf = []
            continue
        buf.append(ch)
    if buf:
        parts.append("".join(buf))
    return parts


def _cmd_exe() -> str:
    """cmd.exe by full path. A test PATH often does not include System32."""
    spec = os.environ.get("COMSPEC", "")
    if spec and os.path.isfile(spec):
        return spec
    root = os.environ.get("SYSTEMROOT") or os.environ.get("SystemRoot") or r"C:\Windows"
    candidate = os.path.join(root, "System32", "cmd.exe")
    if os.path.isfile(candidate):
        return candidate
    return spec or "cmd.exe"


def argv_for(argv: list[str]) -> list[str]:
    """Run a batch file through cmd. CreateProcess will not start one itself."""
    if os.name == "nt" and argv and argv[0].lower().endswith((".cmd", ".bat")):
        return [_cmd_exe(), "/d", "/c", *argv]
    return argv


def no_window() -> dict[str, int]:
    """Hide the console a clipboard or browser helper would flash on Windows."""
    if os.name != "nt":
        return {}
    flag = getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0)
    return {"creationflags": flag} if flag else {}


def wrap_osc(body: str, env: Mapping[str, str]) -> str:
    """Pass an OSC sequence through tmux or screen. Elsewhere it is unchanged."""
    kind = multiplexer(env)
    if kind == "tmux":
        return "\x1bPtmux;\x1b" + body + "\x1b\\"
    if kind == "screen":
        return "\x1bP" + body + "\x1b\\"
    return body


def tool_name(path: str) -> str:
    name = Path(path).name.lower()
    for suffix in (".exe", ".cmd", ".bat"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def is_text_browser(path: str) -> bool:
    return tool_name(path) in TEXT_BROWSERS
