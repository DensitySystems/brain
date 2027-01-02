"""brain doctor. One line per check, and the command that fixes it.

--fix does what is safe: rights, a stale index, a terminal left in a bad
state, and a bad line in a thread. It never removes a thread.
"""

from __future__ import annotations

import os
import sys
import threading
import time
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from brain_cli.contracts import BrainError, Command, Context
from brain_cli.crash import MARKER, failures, restore
from brain_cli.debug import log, scrub
from brain_cli.settings import _toml_line
from brain_cli.trust import create_connection

INDEX = "index"
PROBE_TIMEOUT = 2.0
HUB = "https://mcp.densitylabs.tech/mcp"
ACCOUNT = "https://densitysystems.tech"

Probe = Callable[[], bool]


@dataclass(frozen=True)
class Check:
    name: str
    state: str  # pass, warn or fail
    detail: str
    fix: str = ""

    def line(self) -> str:
        text = f"{self.state} {self.name} {self.detail}".rstrip()
        if self.state != "pass" and self.fix:
            return f"{text} Fix: {self.fix}"
        return text


def exit_code(checks: Sequence[Check]) -> int:
    """1 when anything failed. A warning is not a failure."""
    return 1 if any(check.state == "fail" for check in checks) else 0


def _one(text: str) -> str:
    return " ".join(text.split())


def tcp_probe(url: str, timeout: float = PROBE_TIMEOUT) -> Probe:
    """True when a TCP connection opens. Nothing is sent, and the key never is."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.port:
        port = parts.port
    elif parts.scheme == "http":
        port = 80
    else:
        port = 443

    def run() -> bool:
        if not host:
            return False
        try:
            with create_connection((host, port), timeout):
                return True
        except OSError:
            return False

    return run


def run_probes(probes: dict[str, Probe], timeout: float = PROBE_TIMEOUT) -> dict[str, bool]:
    """Run the probes together. One that never returns is a failure, not a wait."""
    results: dict[str, bool] = {}
    lock = threading.Lock()

    def run(name: str, probe: Probe) -> None:
        try:
            ok = bool(probe())
        except Exception:
            ok = False
        with lock:
            results[name] = ok

    threads = [threading.Thread(target=run, args=(name, probe), daemon=True) for name, probe in probes.items()]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + timeout
    for thread in threads:
        thread.join(max(0.0, deadline - time.monotonic()))
    with lock:
        for name in probes:
            results.setdefault(name, False)
        return dict(results)


def probes_for(context: Context) -> dict[str, Probe]:
    hub, account = HUB, ACCOUNT
    try:
        value = context.settings.get("hub.url")
        if isinstance(value, str) and value:
            hub = value
    except Exception:
        pass
    try:
        value = context.settings.get("account.url")
        if isinstance(value, str) and value:
            account = value
    except Exception:
        pass
    return {"network": tcp_probe(hub), "account": tcp_probe(account), "hub": tcp_probe(hub)}


def index_stale(home: Path) -> bool:
    """An index is a cache. It is stale when it names a thread that is not there."""
    path = home / INDEX
    if not path.is_file():
        return False
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return True
    logs = home / "logs"
    for raw in text.splitlines():
        name = raw.strip()
        if not name:
            continue
        if "/" in name or "\\" in name or len(name) > 80:
            return True
        if not (logs / f"{name}.jsonl").is_file():
            return True
    return False


def _damaged(path: Path) -> bool:
    try:
        raw = path.read_bytes()
    except OSError:
        return True
    if b"\x00" in raw:
        return True
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return True
    for raw_line in text.splitlines():
        if not raw_line.strip():
            continue
        try:
            import json

            value = json.loads(raw_line)
        except json.JSONDecodeError:
            return True
        if not isinstance(value, dict):
            return True
    return False


def damaged_threads(home: Path) -> list[Path]:
    logs = home / "logs"
    if not logs.is_dir():
        return []
    return [path for path in sorted(logs.glob("*.jsonl")) if path.is_file() and _damaged(path)]


def repair_threads(home: Path) -> None:
    """Keep every line that parses. The file stays, even when nothing in it does."""
    import json

    for path in damaged_threads(home):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        kept: list[str] = []
        for raw_line in text.splitlines():
            if not raw_line.strip():
                continue
            try:
                value = json.loads(raw_line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                kept.append(json.dumps(value, ensure_ascii=False))
        path.write_text(("\n".join(kept) + "\n") if kept else "", encoding="utf-8")


def _raw_write(console: Any, text: str) -> None:
    raw = getattr(console, "write_raw", None)
    if callable(raw):
        raw(text)
        return
    # A command has no screen. The fake keeps stderr as text; a real run uses the stream.
    if isinstance(getattr(console, "stderr", None), str):
        console.stderr += text
        return
    sys.stderr.write(text)
    sys.stderr.flush()


def apply_fixes(home: Path, console: Any | None = None) -> None:
    """Rights, a stale index, a lost terminal, a bad thread line. Never deletes a thread."""
    if home.exists() and not home.is_dir():
        return
    home.mkdir(parents=True, mode=0o700, exist_ok=True)
    if os.name != "nt":
        os.chmod(home, 0o700)
        key = home / "cli-device.json"
        if key.is_file():
            os.chmod(key, 0o600)
        reports = home / "reports"
        if reports.is_dir():
            os.chmod(reports, 0o700)
            for report in reports.glob("*"):
                if report.is_file():
                    os.chmod(report, 0o600)
    if index_stale(home):
        try:
            (home / INDEX).unlink()
        except OSError:
            pass
    if (home / MARKER).exists() and console is not None:
        restore(lambda text: _raw_write(console, text))
        try:
            (home / MARKER).unlink()
        except OSError:
            pass
    repair_threads(home)


def _plugins(broken: dict[str, str] | None) -> dict[str, str]:
    if broken is not None:
        return broken
    found = failures()
    try:
        import importlib

        loader = importlib.import_module("brain_cli.loader")
        raw = loader.broken()
    except Exception:
        raw = None
    if isinstance(raw, dict):
        for key, value in raw.items():
            found.setdefault(str(key), str(value))
    return found


def collect(
    context: Context,
    *,
    probes: dict[str, Probe] | None = None,
    python: tuple[int, int, int] | None = None,
    program: Path | None = None,
    path: list[str] | None = None,
    clock: datetime | None = None,
    tty: bool | None = None,
    term: str | None = None,
    no_color: bool | None = None,
    broken: dict[str, str] | None = None,
    auth_state: str | None = None,
    timeout: float = PROBE_TIMEOUT,
) -> list[Check]:
    """Every check. One is broken at a time in the tests, so each stands alone."""
    home = context.home
    py = python or sys.version_info[:3]
    program = program if program is not None else Path(sys.argv[0])
    entries = path if path is not None else os.environ.get("PATH", "").split(os.pathsep)
    now = clock or datetime.now(timezone.utc)
    is_tty = context.console.tty if tty is None else tty
    term_name = os.environ.get("TERM", "") if term is None else term
    colour_off = bool(os.environ.get("NO_COLOR")) if no_color is None else no_color
    state = auth_state if auth_state is not None else _auth_state(context.auth)
    reached = run_probes(probes if probes is not None else probes_for(context), timeout)
    return [
        _python(py),
        _version(context.version),
        _program(program),
        _path(program, entries),
        _home(home),
        _settings(home, context.settings),
        _broken(home, _plugins(broken)),
        _terminal(home, is_tty, term_name),
        _colours(colour_off),
        _reach("network", reached.get("network", False), "Could not reach the network.", "Check your connection."),
        _reach("account", reached.get("account", False), "Could not reach the account site.", "brain status"),
        _reach("hub", reached.get("hub", False), "Could not reach the hub.", "Check your connection."),
        _key(home, state),
        _threads(home),
        _index(home),
        _clock(now),
    ]


def _python(py: tuple[int, int, int]) -> Check:
    shown = ".".join(str(part) for part in py)
    if py < (3, 11):
        return Check("python", "fail", f"Python {shown} is too old.", "Install Python 3.11 or newer.")
    return Check("python", "pass", shown)


def _version(version: str) -> Check:
    if version and version[0].isdigit():
        return Check("version", "pass", version)
    return Check("version", "fail", "The version is missing.", "Reinstall brain.")


def _program(program: Path) -> Check:
    if program.is_file():
        return Check("program", "pass", str(program))
    return Check("program", "fail", "The program file is missing.", "Reinstall brain.")


def _path(program: Path, entries: list[str]) -> Check:
    folder = program.parent
    try:
        wanted = folder.resolve()
    except OSError:
        wanted = folder
    for entry in entries:
        if not entry:
            continue
        try:
            same = Path(entry).resolve() == wanted
        except OSError:
            same = False
        if same:
            return Check("path", "pass", str(folder))
    return Check("path", "fail", f"{folder} is not on PATH.", f"Add {folder} to PATH.")


def _home(home: Path) -> Check:
    if not home.exists():
        return Check("home", "fail", "The app home is missing.", "brain doctor --fix")
    if not home.is_dir():
        return Check("home", "fail", "The app home is not a folder.", "Move that file aside, then brain doctor --fix.")
    if not os.access(home, os.W_OK):
        return Check("home", "fail", "The app home cannot be written.", "brain doctor --fix")
    if os.name != "nt":
        mode = home.stat().st_mode & 0o777
        if mode & 0o077:
            return Check("home", "fail", "The app home is readable by others.", "brain doctor --fix")
    return Check("home", "pass", "private")


def _settings(home: Path, settings: Any) -> Check:
    path = home / "config.toml"
    if path.is_file():
        try:
            tomllib.loads(path.read_text(encoding="utf-8"))
        except OSError:
            return Check("settings", "fail", "Settings could not be read.", "brain config")
        except tomllib.TOMLDecodeError as err:
            # 3.11 and 3.13 put the line in the message. 3.14 and later set lineno.
            return Check("settings", "fail", f"Settings could not be read, line {_toml_line(err)}.", "brain config")
    try:
        settings.get("hub.url")
        settings.origin("hub.url")
    except BrainError as err:
        return Check("settings", "fail", _one(err.message), err.hint or "brain config")
    except Exception:
        return Check("settings", "fail", "Settings could not be read.", "brain config")
    return Check("settings", "pass", "read")


def _plugin_name(name: str) -> str:
    shown = scrub(name.replace("\\", "/").rsplit("/", 1)[-1])
    shown = "".join(ch for ch in shown if ch.isalnum() or ch in "._-")[:80]
    return shown or "plugin"


def _broken(home: Path, broken: dict[str, str]) -> Check:
    del home
    if not broken:
        return Check("plugins", "pass", "loaded")
    names = ", ".join(_plugin_name(name) for name in sorted(broken))
    return Check("plugins", "fail", f"{names} did not load.", "Reinstall brain.")


def _terminal(home: Path, tty: bool, term: str) -> Check:
    if (home / MARKER).exists():
        return Check("terminal", "fail", "The terminal was left in a bad state.", "brain doctor --fix")
    if tty and term in {"", "dumb"}:
        return Check("terminal", "fail", "This terminal cannot draw a screen.", "Use another terminal, or brain chat.")
    if not tty:
        return Check("terminal", "warn", "No terminal. The screen needs one.", "brain chat")
    return Check("terminal", "pass", "ready")


def _colours(off: bool) -> Check:
    if off:
        return Check("colours", "warn", "Colour is off.", "Unset NO_COLOR.")
    return Check("colours", "pass", "on")


def _reach(name: str, ok: bool, detail: str, fix: str) -> Check:
    if ok:
        return Check(name, "pass", "reachable")
    return Check(name, "fail", detail, fix)


def _auth_state(auth: Any) -> str:
    try:
        state = auth.state(False)
    except Exception:
        return "unreachable"
    if state in {"signed_in", "signed_out", "expired", "unreachable"}:
        return str(state)
    return "unreachable"


def _key(home: Path, state: str) -> Check:
    key = home / "cli-device.json"
    if os.name != "nt" and key.is_file() and (key.stat().st_mode & 0o077):
        return Check("key", "fail", "The key file is readable by others.", "brain doctor --fix")
    if state == "signed_in":
        return Check("key", "pass", "signed in")
    if state == "expired":
        return Check("key", "fail", "The sign-in has expired.", "brain login")
    if state == "unreachable":
        return Check("key", "warn", "The key could not be checked.", "brain status")
    return Check("key", "fail", "Not signed in.", "brain login")


def _threads(home: Path) -> Check:
    found = damaged_threads(home)
    if not found:
        return Check("threads", "pass", "readable")
    noun = "thread" if len(found) == 1 else "threads"
    verb = "has" if len(found) == 1 else "have"
    return Check("threads", "fail", f"{len(found)} {noun} {verb} a bad line.", "brain doctor --fix")


def _index(home: Path) -> Check:
    if not (home / INDEX).exists():
        return Check("index", "pass", "none")
    if index_stale(home):
        return Check("index", "fail", "The index is stale.", "brain doctor --fix")
    return Check("index", "pass", "matches")


def _clock(now: datetime) -> Check:
    if now.year < 2024 or now.year > 2100:
        return Check("clock", "fail", f"The clock says {now.year}.", "Set the clock.")
    return Check("clock", "pass", now.date().isoformat())


def _json(checks: Sequence[Check]) -> dict[str, Any]:
    return {
        "ok": exit_code(checks) == 0,
        "checks": [
            {"name": check.name, "state": check.state, "detail": check.detail, "fix": check.fix} for check in checks
        ],
    }


def add_args(parser: Any) -> None:
    parser.add_argument("--fix", action="store_true", help="repair rights, a stale index and a lost terminal")
    parser.add_argument("--json", action="store_true", help="print the checks as json")


def run(args: Any, context: Context) -> int:
    started = time.monotonic()
    if getattr(args, "fix", False):
        apply_fixes(context.home, context.console)
    checks = collect(context)
    if getattr(args, "json", False):
        context.console.json(_json(checks))
    else:
        for check in checks:
            context.console.out(check.line())
    if getattr(args, "debug", False):
        debug_line = log("doctor", 0, time.monotonic() - started, exit_code(checks))
        context.console.err(debug_line)
    return exit_code(checks)


COMMAND = Command(
    name="doctor",
    help="what is wrong and how to fix it",
    run=run,
    add_args=add_args,
    order=80,
    examples=("brain doctor", "brain doctor --fix", "brain doctor --json"),
)
