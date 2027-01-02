"""Run a command the person typed. Nothing Brain says can start one."""

from __future__ import annotations

import codecs
import contextvars
import os
import queue
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path

from ..contracts import BrainError, Cancel, Key
from . import _place

# What is kept for the chat: the start of the output and the end of it.
HEAD = 30_000
TAIL = 30_000
CUT = "\nThe middle of the output was cut.\n"

# Set only while a key press is inside from_key. run refuses otherwise.
_from_key: contextvars.ContextVar[bool] = contextvars.ContextVar("brain_shell_from_key", default=False)


def from_key(
    key: Key,
    typed: str,
    cwd: Path | str,
    on_output: Callable[[str], None],
    cancel: Cancel,
    *,
    env: Mapping[str, str] | None = None,
) -> int | None:
    """Run `typed` when it is a ! line and the key is Enter. None when it is not that."""
    if key.name != "enter" or key.ctrl or key.alt or key.shift:
        return None
    if not typed.startswith("!") or not typed[1:].strip():
        return None
    token = _from_key.set(True)
    try:
        return run(typed[1:], cwd, on_output, cancel, env=env)
    finally:
        _from_key.reset(token)


def run(
    command: str,
    cwd: Path | str,
    on_output: Callable[[str], None],
    cancel: Cancel,
    *,
    env: Mapping[str, str] | None = None,
) -> int:
    """Run command in the person's shell. Output is delivered as it arrives.

    The first HEAD characters and the last TAIL characters are what on_output
    receives when the output is longer than both. Children are stopped on cancel.
    """
    if not _from_key.get():
        raise BrainError(
            "refused",
            "A command runs only when you press enter on it.",
            "Type ! and the command.",
        )
    folder = Path(cwd)
    if not folder.is_dir():
        raise BrainError("usage", "That folder is not here.", "Open a folder and try again.")
    if cancel.cancelled:
        return 130
    env_map = dict(os.environ if env is None else env)
    program = _shell(env_map)
    # A command is a file the shell reads. Linux refuses one argument longer than 128 KB.
    # On Windows, /s strips one pair of quotes from the raw command line. A list would
    # escape the quotes inside the command, so cmd would not run it.
    script = "" if os.name == "nt" else _command_file(command)
    if script:
        launched: str | list[str] = _place.argv_for([program, script])
    else:
        shown = f'"{program}"' if " " in program else program
        launched = f'{shown} /d /s /c "{command}"'
    try:
        try:
            proc = subprocess.Popen(
                launched,
                cwd=os.fspath(folder),
                env=env_map,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                bufsize=0,
                **_place.no_window(),
            )
        except OSError as error:
            raise BrainError("config", "The shell could not be started.", str(error) or "Check SHELL.") from None
        cancel.on_cancel(lambda: _stop(proc))
        try:
            _read(proc, on_output, cancel)
        finally:
            code = _reap(proc, cancel)
        return code
    finally:
        if script:
            try:
                os.unlink(script)
            except OSError:
                pass


def _command_file(command: str) -> str:
    try:
        fd, name = tempfile.mkstemp(prefix="brain-cmd-", suffix=".sh")
    except OSError:
        raise BrainError("storage", "The command could not be saved.", "Free some space and try again.") from None
    try:
        try:
            os.chmod(name, 0o600)
        except OSError:
            pass
        with os.fdopen(fd, "wb") as handle:
            handle.write(command.encode("utf-8"))
    except OSError:
        try:
            os.unlink(name)
        except OSError:
            pass
        raise BrainError("storage", "The command could not be saved.", "Free some space and try again.") from None
    return name


def _shell(env: Mapping[str, str]) -> str:
    if os.name == "nt":
        return env.get("SHELL") or env.get("COMSPEC") or "cmd.exe"
    return env.get("SHELL") or "/bin/sh"


def _read(proc: subprocess.Popen[bytes], on_output: Callable[[str], None], cancel: Cancel) -> None:
    stream = proc.stdout
    if stream is None:
        return
    pieces: queue.Queue[bytes | None] = queue.Queue()

    def pump() -> None:
        try:
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                pieces.put(chunk)
        except (OSError, ValueError):
            # The pipe is closed once the command is stopped.
            pass
        finally:
            pieces.put(None)

    threading.Thread(target=pump, daemon=True).start()
    decoder = codecs.getincrementaldecoder("utf-8")("surrogateescape")
    head_left = HEAD
    tail = ""
    total = 0
    quiet = 0
    while True:
        try:
            chunk = pieces.get(timeout=0.05)
        except queue.Empty:
            # A child that ignores the stop can keep the pipe open after the shell exits.
            if proc.poll() is not None and pieces.empty():
                quiet += 1
                if cancel.cancelled or quiet >= 6:
                    break
            else:
                quiet = 0
            continue
        quiet = 0
        if chunk is None:
            break
        total, head_left, tail = _take(decoder.decode(chunk), total, head_left, tail, on_output)
    total, head_left, tail = _take(decoder.decode(b"", True), total, head_left, tail, on_output)
    sent = HEAD - head_left
    if total > HEAD + TAIL:
        on_output(CUT)
        if tail:
            on_output(tail)
    elif total > sent and tail:
        on_output(tail[-(total - sent):])


def _take(
    text: str,
    total: int,
    head_left: int,
    tail: str,
    on_output: Callable[[str], None],
) -> tuple[int, int, str]:
    if not text:
        return total, head_left, tail
    total += len(text)
    if head_left:
        take = text[:head_left]
        on_output(take)
        head_left -= len(take)
        text = text[len(take):]
    if text:
        tail = (tail + text)[-TAIL:]
    return total, head_left, tail


# Pids captured when cancel starts. A later snapshot misses children reparented to init.
_families: dict[int, list[int]] = {}


def _stop(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None and os.name != "posix":
        return
    if os.name != "posix":
        _taskkill(proc)
        return
    pid = proc.pid
    if not pid:
        return
    members = _families.get(pid)
    if members is None:
        members = _family(pid)
        _families[pid] = members
    threading.Thread(target=_escalate, args=(pid, members), daemon=True).start()


def _escalate(pid: int, members: list[int]) -> None:
    # SIGINT is not enough: the command is allowed to ignore it, and so are its children.
    for sig, delay in ((signal.SIGINT, 0.1), (signal.SIGTERM, 0.1), (signal.SIGKILL, 0)):
        _signal_members(pid, members, sig)
        if delay and _members_gone(members, delay):
            return


def _signal_members(pid: int, members: list[int], sig: int) -> None:
    # killpg stops when the leader has exited. macOS then leaves children that
    # ignored the first signal in their own group. Signal those pids too.
    try:
        os.killpg(pid, sig)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    for member in members:
        try:
            os.kill(member, sig)
        except (ProcessLookupError, PermissionError, OSError):
            pass


def _members_gone(members: list[int], seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not any(_pid_alive(item) for item in members):
            return True
        time.sleep(0.02)
    return not any(_pid_alive(item) for item in members)


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return not _zombie(pid)


def _zombie(pid: int) -> bool:
    if Path("/proc").is_dir():
        try:
            text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        except OSError:
            return False
        fields = text.rsplit(")", 1)[-1].split()
        return bool(fields) and fields[0] == "Z"
    try:
        done = subprocess.run(
            ["ps", "-p", str(pid), "-o", "state="],
            capture_output=True, text=True, timeout=2, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.stdout.strip().startswith("Z")


def _family(pid: int) -> list[int]:
    """The shell and every descendant, including one the shell put in a new group."""
    children: dict[int, list[int]] = {}
    for child, parent in _parent_map().items():
        children.setdefault(parent, []).append(child)
    found = [pid]
    seen = {pid}
    queue = [pid]
    while queue:
        parent = queue.pop()
        for child in children.get(parent, ()):
            if child in seen or child <= 0:
                continue
            seen.add(child)
            found.append(child)
            queue.append(child)
    return found


def _parent_map() -> dict[int, int]:
    if Path("/proc").is_dir():
        return _parents_proc()
    return _parents_ps()


def _parents_proc() -> dict[int, int]:
    parents: dict[int, int] = {}
    try:
        entries = list(Path("/proc").iterdir())
    except OSError:
        return parents
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            text = (entry / "stat").read_text(encoding="utf-8")
        except OSError:
            continue
        fields = text.rsplit(")", 1)[-1].split()
        if len(fields) < 2:
            continue
        try:
            parents[int(entry.name)] = int(fields[1])
        except ValueError:
            continue
    return parents


def _parents_ps() -> dict[int, int]:
    parents: dict[int, int] = {}
    try:
        done = subprocess.run(
            ["ps", "-ax", "-o", "pid=", "-o", "ppid="],
            capture_output=True, text=True, timeout=2, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return parents
    for line in done.stdout.splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        try:
            child, parent = int(parts[0]), int(parts[1])
        except ValueError:
            continue
        parents[child] = parent
    return parents


def _taskkill(proc: subprocess.Popen[bytes]) -> None:
    try:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            capture_output=True, timeout=5, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        try:
            proc.kill()
        except OSError:
            pass


def _reap(proc: subprocess.Popen[bytes], cancel: Cancel) -> int:
    if proc.stdout is not None:
        try:
            proc.stdout.close()
        except OSError:
            pass
    try:
        if cancel.cancelled and os.name == "posix" and proc.pid:
            # The shell can exit on the first signal while a child that ignores it is still alive.
            members = _families.get(proc.pid) or _family(proc.pid)
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and any(_pid_alive(item) for item in members):
                time.sleep(0.02)
            if any(_pid_alive(item) for item in members):
                _signal_members(proc.pid, members, signal.SIGKILL)
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            _stop(proc)
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                return 1
        if proc.returncode is None:
            return 1
        return proc.returncode
    finally:
        if proc.pid:
            _families.pop(proc.pid, None)
