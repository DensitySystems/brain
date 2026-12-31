"""Sign out here, and cancel the key on the server when the server can do that."""

from __future__ import annotations

from typing import Any

from ..contracts import STOPPED, BrainError, Command, Context, SignOut


def words(result: SignOut) -> str:
    if not result.had_key:
        return "Not signed in."
    if result.server == "cancelled":
        return "Signed out. The key is cancelled on the server."
    if result.server == "not_supported":
        return "Signed out here. This server cannot cancel the key yet."
    return "Signed out here. The key could not be cancelled on the server."


def run(args: Any, context: Context) -> int:
    try:
        result = context.auth.sign_out()
    except BrainError as exc:
        if exc.message == "Stopped.":
            return STOPPED
        context.console.err(f"{exc.message} {exc.hint}".strip())
        return exc.exit_code
    except KeyboardInterrupt:
        return STOPPED
    if getattr(args, "json", False):
        context.console.json({"had_key": result.had_key, "server": result.server, "sentence": words(result)})
    else:
        context.console.out(words(result))
    return 0


COMMAND = Command(
    name="logout",
    help="sign out on this device",
    run=run,
    order=11,
    examples=("brain logout",),
)
