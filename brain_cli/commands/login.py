"""An 8-digit code, or a key from stdin. One glance, then wait."""

from __future__ import annotations

import os
import sys
import webbrowser
from typing import Any

from ..contracts import STOPPED, BrainError, Cancel, Command, Context


def _over_ssh(env: object) -> bool:
    getter = getattr(env, "get", None)
    if getter is None:
        return False
    return any(getter(name) for name in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"))


def _browser_here(env: object) -> bool:
    if _over_ssh(env):
        return False
    getter = getattr(env, "get", None)
    if getter is None:
        return False
    if os.name == "nt":
        return True
    return bool(getter("BROWSER") or getter("DISPLAY") or getter("WAYLAND_DISPLAY"))


def _offer(console: Any, url: str) -> None:
    if not console.tty or not _browser_here(os.environ):
        return
    try:
        open_it = console.confirm("Open the page in your browser?")
    except BrainError:
        return
    if open_it:
        webbrowser.open(url)


def _read_api_key(console: Any) -> str:
    if console.in_tty:
        import getpass

        return getpass.getpass("API key: ")
    return sys.stdin.readline()


def _fail(console: Any, exc: BrainError) -> int:
    console.status("")
    if exc.message == "Stopped.":
        return STOPPED
    console.err(f"{exc.message} {exc.hint}".strip())
    return exc.exit_code


def run(args: Any, context: Context) -> int:
    auth = context.auth
    try:
        if not getattr(args, "force", False) and auth.state(True) == "signed_in":
            context.console.out("Already signed in.")
            return 0
        if getattr(args, "api_key", False):
            auth.sign_in_key(_read_api_key(context.console))
        else:
            shown = False

            def show(code: str, url: str) -> None:
                nonlocal shown
                if not shown:
                    context.console.out(code)
                    context.console.out(url)
                    shown = True
                    _offer(context.console, url)
                left = getattr(auth, "minutes_left", 10)
                noun = "minute" if left == 1 else "minutes"
                context.console.status(f"{left} {noun} left.")

            auth.sign_in_code(show, Cancel())
    except BrainError as exc:
        return _fail(context.console, exc)
    except KeyboardInterrupt:
        context.console.status("")
        return STOPPED
    context.console.status("")
    context.console.out("Signed in.")
    return 0


def add_args(parser: Any) -> None:
    parser.add_argument("--api-key", action="store_true", help="sign in with an API key, typed or piped in")
    parser.add_argument("--force", action="store_true", help="sign in again")


COMMAND = Command(
    name="login",
    help="sign in on this device",
    run=run,
    add_args=add_args,
    order=10,
    examples=("brain login", "brain login --api-key"),
)
