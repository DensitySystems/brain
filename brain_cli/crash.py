"""Crash reports. One sentence for the person, a file for later, nothing sent.

The report has the version, the system, the terminal, the traceback and the
last 50 events by type. It does not have text anyone typed, a file name or a
key. Ten reports are kept.
"""

from __future__ import annotations

import os
import platform
import re
import sys
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from brain_cli.contracts import BrainError
from brain_cli.debug import scrub

# Modes a killed screen can leave on. This puts the terminal back without
# clearing it, so the sentence after a crash is still visible.
RESTORE = "\x1b[?1049l\x1b[?25h\x1b[?2004l\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1006l\x1b[?2026l\x1b[0m"
MARKER = "terminal.on"
KEEP = 10
EVENT_LIMIT = 50

_KINDS = {
    "text", "step", "change", "status", "reset", "prompt", "done", "failed",
    "key", "paste", "resize", "scroll", "command", "screen", "turn", "plugin", "other",
}
_WHERE = {"command", "screen", "turn", "plugin"}
_MODULE = re.compile(r"(brain_cli|commands|tests|__main__)([.][A-Za-z_][A-Za-z0-9_]*)*")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_TERM = re.compile(
    r"(xterm|screen|tmux|linux|vt[0-9]+|dumb|ansi|rxvt|alacritty|kitty|wezterm|contour|foot|konsole)"
    r"[A-Za-z0-9.+-]*"
)
_FILE_SUFFIX = re.compile(r"\.(md|txt|py|json|toml|log|jsonl|key)$", re.IGNORECASE)
_VERSION = re.compile(r"\d+\.\d+(\.\d+)?([.]?[A-Za-z0-9_+-]{0,20})?")

_lock = threading.Lock()
_events: list[str] = []
_broken: dict[str, str] = {}


def clear() -> None:
    """Drop remembered events and plug-in failures. Tests use this."""
    with _lock:
        _events.clear()
        _broken.clear()


def event(kind: object) -> None:
    """Remember an event's type, never its text."""
    if isinstance(kind, str):
        name = kind.strip().lower()
    else:
        name = type(kind).__name__
        if name.endswith("Event"):
            name = name[:-5]
        name = name.lower()
    if name not in _KINDS:
        name = "other"
    with _lock:
        _events.append(name)
        del _events[:-EVENT_LIMIT]


def recent_events() -> list[str]:
    with _lock:
        return list(_events)


def note(name: str, exc: BaseException) -> None:
    """A plug-in failed. Keep its module name and the error type, nothing else."""
    safe = "".join(ch for ch in name if ch.isalnum() or ch in "._")[:80] or "plugin"
    kind = type(exc).__name__
    if not _IDENT.fullmatch(kind):
        kind = "Error"
    with _lock:
        _broken[safe] = kind


def failures() -> dict[str, str]:
    with _lock:
        return dict(_broken)


def _safe_version(version: str) -> str:
    cleaned = scrub(version.strip())
    if _VERSION.fullmatch(cleaned):
        return cleaned
    return "unknown"


def _safe_where(where: str) -> str:
    return where if where in _WHERE else "command"


def _frame(module: object, func: object, line: int) -> str:
    module_s = module if isinstance(module, str) and _MODULE.fullmatch(module) else "unknown"
    func_s = func if isinstance(func, str) and _IDENT.fullmatch(func) else "unknown"
    return f"{module_s}.{func_s}:{line}"


def frames(exc: BaseException) -> list[str]:
    """Where it failed, without source lines or the exception text."""
    lines: list[str] = []
    tb = exc.__traceback__
    while tb is not None:
        frame = tb.tb_frame
        lines.append(_frame(frame.f_globals.get("__name__"), frame.f_code.co_name, tb.tb_lineno))
        tb = tb.tb_next
    return lines


def terminal_facts(given: Mapping[str, str] | None = None) -> tuple[str, str, str]:
    """TERM and the size, or unknown when the value is not one of those."""
    env = os.environ if given is None else given
    term = str(env.get("TERM", ""))
    if not _TERM.fullmatch(term) or _FILE_SUFFIX.search(term) or scrub(term) != term:
        term = "unknown"
    columns = str(env.get("COLUMNS", ""))
    rows = str(env.get("LINES", ""))
    if not re.fullmatch(r"[0-9]{1,4}", columns):
        columns = "unknown"
    if not re.fullmatch(r"[0-9]{1,4}", rows):
        rows = "unknown"
    return term, columns, rows


def error_name(exc: BaseException) -> str:
    name = type(exc).__name__
    return name if _IDENT.fullmatch(name) else "Error"


def _safe_events(events: list[str] | None) -> list[str]:
    source = recent_events() if events is None else events
    safe = [item if item in _KINDS else "other" for item in source]
    return safe[-EVENT_LIMIT:] or ["none"]


def report_text(
    exc: BaseException,
    *,
    version: str,
    where: str = "command",
    terminal: Mapping[str, str] | None = None,
    events: list[str] | None = None,
) -> str:
    term, columns, rows = terminal_facts(terminal)
    body = [
        f"version: {_safe_version(version)}",
        f"python: {platform.python_version()}",
        f"system: {platform.system()}",
        f"machine: {platform.machine()}",
        f"terminal: {term}",
        f"columns: {columns}",
        f"rows: {rows}",
        f"where: {_safe_where(where)}",
        f"error: {error_name(exc)}",
        "trace:",
        *(frames(exc) or ["unknown.unknown:0"]),
        "events:",
        *_safe_events(events),
        "",
    ]
    return scrub("\n".join(body))


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    if os.name != "nt":
        os.chmod(path.parent, 0o700)
        os.chmod(path, 0o600)


def _prune(directory: Path) -> None:
    files = [path for path in directory.glob("*.txt") if path.is_file()]
    files.sort(key=lambda path: (path.stat().st_mtime, path.name))
    while len(files) > KEEP:
        files.pop(0).unlink()


def write_report(
    exc: BaseException,
    *,
    home: Path,
    version: str,
    where: str = "command",
    terminal: Mapping[str, str] | None = None,
) -> Path:
    """Write the report and keep the newest ten. Sends nothing."""
    directory = home / "reports"
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    micros = f"{time.time_ns() % 1_000_000_000:09d}"
    path = directory / f"{stamp}-{micros}.txt"
    count = 2
    while path.exists():
        path = directory / f"{stamp}-{micros}-{count}.txt"
        count += 1
    _write_private(path, report_text(exc, version=version, where=where, terminal=terminal))
    _prune(directory)
    return path


def restore(write: Callable[[str], None] | None = None) -> None:
    """Put the terminal back. Safe to call twice."""
    if write is not None:
        write(RESTORE)


def clear_marker(home: Path) -> None:
    marker = home / MARKER
    try:
        marker.unlink()
    except OSError:
        pass


def sentence(path: Path) -> str:
    return f"Something went wrong. The report is {path}."


def _say(console: Any | None, text: str) -> None:
    if console is not None and hasattr(console, "err"):
        console.err(text)
        return
    sys.stderr.write(f"brain: {text}\n")


def handle(
    exc: BaseException,
    *,
    home: Path,
    version: str,
    console: Any | None = None,
    where: str = "command",
    terminal: Mapping[str, str] | None = None,
    write: Callable[[str], None] | None = None,
) -> Path:
    """Write the report, clean the terminal, and say where the report is."""
    path = write_report(exc, home=home, version=version, where=where, terminal=terminal)
    try:
        restore(write)
    finally:
        clear_marker(home)
        _say(console, sentence(path))
    return path


def wrap(work: Callable[[], Any], **kwargs: Any) -> Callable[[], Any]:
    """Run work. A crash becomes a report. A BrainError is still a BrainError."""

    def inner() -> Any:
        try:
            return work()
        except BrainError:
            raise
        except Exception as caught:
            handle(caught, **kwargs)
            return None

    return inner


def load(name: str, work: Callable[[], Any], **kwargs: Any) -> Any:
    """Run a plug-in. A crash is a report and a note, and brain keeps going."""
    try:
        return work()
    except BrainError:
        raise
    except Exception as caught:
        note(name, caught)
        handle(caught, where="plugin", **kwargs)
        return None


def install(
    home: Path,
    version: str,
    console: Any | None = None,
    *,
    write: Callable[[str], None] | None = None,
    terminal: Mapping[str, str] | None = None,
) -> None:
    """Catch a crash in a command or on a turn's thread. The caller puts the old hooks back."""

    def hook(kind: type[BaseException], value: BaseException | None, tb: Any) -> None:
        if value is None or issubclass(kind, (KeyboardInterrupt, SystemExit)):
            if value is not None and not issubclass(kind, KeyboardInterrupt):
                sys.__excepthook__(kind, value, tb)
            return
        if isinstance(value, BrainError):
            _say(console, value.message + (f" {value.hint}" if value.hint else ""))
            return
        value.__traceback__ = tb
        handle(value, home=home, version=version, console=console, where="command", terminal=terminal, write=write)

    def thread_hook(args: threading.ExceptHookArgs) -> None:
        value = args.exc_value
        if value is None or isinstance(value, (KeyboardInterrupt, SystemExit, BrainError)):
            return
        if args.exc_traceback is not None:
            value.__traceback__ = args.exc_traceback
        handle(value, home=home, version=version, console=console, where="turn", terminal=terminal, write=write)

    sys.excepthook = hook
    threading.excepthook = thread_hook
