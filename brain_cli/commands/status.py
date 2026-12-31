"""Say what is wrong with the sign-in, in words."""

from __future__ import annotations

from typing import Any

from ..contracts import FAILED, SIGNED_OUT, BrainError, Command, Context

_WORDS = {
    "signed_in": "Signed in.",
    "signed_out": "Not signed in.",
    "expired": "This sign-in expired.",
    "network": "No network.",
    "account": "Account Centre is down.",
    "hub": "The hub is down.",
}


def _look(auth: Any) -> tuple[str, str]:
    state = auth.state(True)
    issue = getattr(auth, "issue", "")
    if state == "unreachable" and issue == "network" and hasattr(auth, "hub_issue"):
        # A hub that answers means the network is there and Account Centre is the part that's down.
        if auth.hub_issue() == "":
            issue = "account"
    elif state == "signed_in" and hasattr(auth, "hub_issue") and auth.hub_issue() == "hub":
        issue = "hub"
    sentence = _WORDS.get(issue) or _WORDS.get(state) or "Not signed in."
    kind = issue or state
    return sentence, kind


def run(args: Any, context: Context) -> int:
    auth = context.auth
    try:
        sentence, kind = _look(auth)
    except BrainError as exc:
        context.console.err(f"{exc.message} {exc.hint}".strip())
        return exc.exit_code
    shown = "signed_in" if kind in ("signed_in", "hub") else kind
    if kind in ("network", "account"):
        shown = "unreachable"
    if getattr(args, "json", False):
        context.console.json({
            "state": shown,
            "sentence": sentence,
            "issue": kind,
            "account": getattr(auth, "origin", ""),
            "hub": getattr(auth, "hub_url", ""),
            "home": str(context.home),
            "version": context.version,
        })
    else:
        context.console.out(sentence)
    if kind in ("signed_out", "expired"):
        return SIGNED_OUT
    if kind in ("network", "account", "hub"):
        return FAILED
    return 0


def add_args(parser: Any) -> None:
    parser.add_argument("--json", action="store_true", help="print JSON")


COMMAND = Command(
    name="status",
    help="show whether this device is signed in",
    run=run,
    add_args=add_args,
    order=12,
    examples=("brain status",),
)
