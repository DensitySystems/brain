"""brain config: show a setting and where it came from, or change the user file."""

from __future__ import annotations

import os
import shlex
import subprocess
from typing import Any

from brain_cli.contracts import FAILED, OK, USAGE, BrainError, Command, Context
from brain_cli.paths import config_file


def _say(context: Context, error: BrainError) -> int:
    text = error.message if not error.hint else f"{error.message} {error.hint}"
    context.console.err(text)
    return error.exit_code


def _show(value: Any) -> str:
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def add_args(parser: Any) -> None:
    parser.set_defaults(config_action="list")
    commands = parser.add_subparsers(dest="config_action")
    get = commands.add_parser("get", help="print one setting and where it came from")
    get.add_argument("key")
    get.add_argument("--json", action="store_true")
    change = commands.add_parser("set", help="change one setting in the user file")
    change.add_argument("key")
    change.add_argument("value")
    listing = commands.add_parser("list", help="print every setting")
    listing.add_argument("--json", action="store_true")
    path = commands.add_parser("path", help="print the settings file")
    path.add_argument("--json", action="store_true")
    commands.add_parser("edit", help="open the settings file in $EDITOR")


def run(args: Any, context: Context) -> int:
    settings = context.settings
    failure = getattr(settings, "failure", None)
    if isinstance(failure, BrainError):
        return _say(context, failure)
    for warning in getattr(settings, "warnings", ()):
        context.console.err(warning)
    action = getattr(args, "config_action", None) or "list"
    try:
        if action == "get":
            return _get(args, context)
        if action == "set":
            return _set(args, context)
        if action == "path":
            return _path(args, context)
        if action == "edit":
            return _edit(context)
        return _list(args, context)
    except BrainError as error:
        return _say(context, error)


def _record(settings: Any, key: str) -> dict[str, Any]:
    for row in settings.rows():
        if row["key"] == key:
            return row
    value = settings.get(key)
    return {
        "key": key,
        "value": value,
        "origin": settings.origin(key),
        "default": None,
        "help": "",
    }


def _get(args: Any, context: Context) -> int:
    key = args.key
    if getattr(args, "json", False):
        context.console.json(_record(context.settings, key))
        return OK
    context.console.out(f"{key} = {_show(context.settings.get(key))} ({context.settings.origin(key)})")
    return OK


def _set(args: Any, context: Context) -> int:
    context.settings.set(args.key, args.value)
    context.console.out(f"{args.key} = {_show(context.settings.get(args.key))} ({context.settings.origin(args.key)})")
    return OK


def _list(args: Any, context: Context) -> int:
    rows = context.settings.rows()
    if getattr(args, "json", False):
        context.console.json(rows)
        return OK
    for row in rows:
        context.console.out(f"{row['key']} = {_show(row['value'])} ({row['origin']})")
    return OK


def _path(args: Any, context: Context) -> int:
    path = config_file(context.home)
    if getattr(args, "json", False):
        context.console.json({"path": str(path)})
        return OK
    context.console.out(str(path))
    return OK


def _edit(context: Context) -> int:
    editor = os.environ.get("VISUAL", "").strip() or os.environ.get("EDITOR", "").strip()
    if not editor:
        context.console.err("Set EDITOR to open the settings file.")
        return USAGE
    path = config_file(context.home)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text("", encoding="utf-8")
    try:
        completed = subprocess.run(
            shlex.split(editor, posix=(os.name != "nt")) + [str(path)], check=False,
        )
    except OSError:
        context.console.err("Could not start the editor.")
        return FAILED
    if completed.returncode != 0:
        context.console.err("The editor did not save the settings file.")
        return FAILED
    return OK


COMMAND = Command(
    name="config",
    help="show or change settings",
    run=run,
    add_args=add_args,
    order=40,
    examples=(
        "brain config list",
        "brain config get hub.url",
        "brain config set screen.art false",
    ),
)
