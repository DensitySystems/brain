"""Line-by-line chat for a dumb terminal.

No raw mode and no cursor control: a screen reader, a log, or TERM=dumb
can read every line. Pieces of an answer are not printed as they arrive,
because clearing a tool line would need the screen, and the final text wins.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from ..contracts import (
    FAILED,
    OK,
    STOPPED,
    Answer,
    BrainError,
    Cancel,
    Change,
    ChangeEvent,
    Command,
    Context,
    DoneEvent,
    FailedEvent,
    Message,
    MessageRole,
    Reply,
    ResetEvent,
    StatusEvent,
    StepEvent,
    TextEvent,
    TurnEvent,
    clean,
)

# A whole line. A newline would be a second line of the message, not a command.
_SLASH = re.compile(r"/([a-z]+)(?:\s+(.*))?\Z")
_WELCOME = "Type a line. /quit ends."
_HELP = (
    "Type a line and press enter.\n"
    "/quit ends this chat.\n"
    "// sends a line that starts with a slash."
)


def _plain(text: str) -> str:
    """Text that cannot move the cursor. Newlines inside it stay."""
    return clean(text).strip("\n")


def _one_line(text: str) -> str:
    return " ".join(_plain(text).split())


def _error_body(error: BrainError) -> dict[str, Any]:
    return {
        "type": "error",
        "code": error.code,
        "message": error.message,
        "hint": error.hint,
        "retry": error.retry,
    }


def _report(context: Context, args: Any, error: BrainError) -> None:
    # One line, and no control character, so an error cannot redraw the terminal.
    text = error.message if not error.hint else f"{error.message} {error.hint}"
    context.console.err(_one_line(text))
    if getattr(args, "json", False):
        context.console.json(_error_body(error))


def _stamp() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")


class _Chat:
    def __init__(self, args: Any, context: Context) -> None:
        self.args = args
        self.context = context
        self.json = bool(getattr(args, "json", False))
        self.yes = bool(getattr(args, "yes", False))
        self.quiet = bool(getattr(args, "quiet", False))
        self.no_input = bool(getattr(args, "no_input", False))
        self.file: Any = None
        self.workspace: Any = None
        self.thread: Any = None
        self.limit_chars = 8000
        raw_limit = getattr(args, "limit", None)
        self.max_turns = raw_limit if isinstance(raw_limit, int) and raw_limit > 0 else None
        self.sent = 0

    def close(self) -> None:
        if self.file is not None:
            self.file.close()
            self.file = None

    def go(self) -> int:
        # Touch the key so a missing sign-in stops here. The value is never shown.
        self.context.auth.key()
        self.limit_chars = self._limit()
        folder = getattr(self.args, "folder", None)
        if folder:
            self.workspace = self.context.open_folder(folder)
        self.thread = self._thread()
        if self.workspace is not None:
            self.context.store.set_folder(self.thread, str(self.workspace.root))
        self.file = self._open_output()
        self._greet()
        saw_line = False
        for text in _join_lines(_input_chunks(self.args)):
            saw_line = True
            code = self._handle(text)
            if code is not None:
                return code
        if self.no_input and not saw_line:
            raise BrainError("usage", "Nothing to say.", "Pass the words, or run without --no-input.")
        return OK

    def _limit(self) -> int:
        try:
            limit = self.context.backend.prompt_limit()
        except BrainError:
            return 8000
        if isinstance(limit, int) and limit > 0:
            return limit
        return 8000

    def _thread(self) -> Any:
        name = getattr(self.args, "thread", None) or ""
        resume = bool(getattr(self.args, "resume", False) or getattr(self.args, "continue_", False))
        if name or resume:
            return self.context.store.find(name or "last")
        folder = str(self.workspace.root) if self.workspace is not None else ""
        return self.context.store.new(folder)

    def _open_output(self) -> Any:
        path = getattr(self.args, "output", None)
        if not path or path == "-":
            return None
        dest = Path(path).expanduser()
        if not dest.is_absolute():
            dest = self.context.cwd / dest
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(dest, os.O_CREAT | os.O_TRUNC | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
            return os.fdopen(fd, "w", encoding="utf-8", newline="\n")
        except OSError:
            raise BrainError(
                "storage", "The output file could not be written.", "Check the path and try again."
            ) from None

    def _continuing(self) -> bool:
        name = getattr(self.args, "thread", None) or ""
        resume = bool(getattr(self.args, "resume", False) or getattr(self.args, "continue_", False))
        return bool(name or resume)

    def _greet(self) -> None:
        if self.json:
            folder = str(self.workspace.root) if self.workspace is not None else self.thread.folder
            self._json({"type": "start", "thread": self.thread.id, "folder": folder})
            return
        console = self.context.console
        if console.tty and self._continuing() and not self.quiet:
            blocks = [
                f"{message.role}: {_plain(message.text)}"
                for message in self.thread.messages
                if message.role in ("you", "brain", "note") and message.text
            ]
            if blocks:
                self._text("\n\n".join(blocks))
        if console.in_tty and not self.quiet and not self.no_input:
            console.err(_WELCOME)

    def _handle(self, text: str) -> int | None:
        body = _plain(text.strip())
        if not body:
            return None
        if body.startswith("//"):
            sent = _plain(body[1:])
            if not sent:
                return None
            return self._send(sent)
        found = _SLASH.fullmatch(body)
        if found:
            return self._slash(found.group(1))
        return self._send(body)

    def _slash(self, name: str) -> int | None:
        if name in ("quit", "exit"):
            return OK
        if name == "help":
            if self.json:
                self._json({"type": "help", "text": _HELP})
            else:
                self._text(_HELP)
            return None
        error = BrainError("usage", f"No command /{name}.", "Type /help.")
        return self._stop_or_tell(error)

    def _send(self, body: str) -> int | None:
        if self.max_turns is not None and self.sent >= self.max_turns:
            return OK
        if len(body) > self.limit_chars:
            error = BrainError(
                "too_long",
                f"That is {len(body):,} characters. Brain takes {self.limit_chars:,} here.",
                "Send a file with -f, or a part of it.",
            )
            return self._stop_or_tell(error)
        self.sent += 1
        return self._turn(body)

    def _turn(self, body: str) -> int | None:
        self._remember("you", body)
        cancel = Cancel()
        outcome: dict[str, Any] = {}

        def emit(event: TurnEvent) -> None:
            self._on_event(event, outcome)

        try:
            self.context.turns.run(self.thread, self.workspace, cancel, emit, self._approve)
        except KeyboardInterrupt:
            cancel.cancel()
            self._mark_stopped()
            return STOPPED
        except BrainError as error:
            return self._stop_or_tell(error)
        if "failed" in outcome:
            return self._stop_or_tell(outcome["failed"])
        if "done" not in outcome:
            return self._stop_or_tell(BrainError(
                "internal", "The turn ended without an answer.", "Try again."
            ))
        reply: Reply = outcome["done"]
        plain = _plain(reply.text)
        self._remember("brain", plain)
        if self.json:
            self._json({
                "type": "done",
                "thread": self.thread.id,
                "text": plain,
                "seconds": reply.seconds,
                "output_id": reply.output_id,
            })
        else:
            self._text(plain)
        return None

    def _on_event(self, event: TurnEvent, outcome: dict[str, Any]) -> None:
        # TextEvent is held back: it can be talk just before a tool line.
        if isinstance(event, (TextEvent, ResetEvent)):
            return
        if isinstance(event, StepEvent):
            line = _one_line(event.text)
            if not line:
                return
            if self.json:
                self._json({"type": "step", "text": line, "failed": event.failed})
            elif not self.quiet:
                self._text(f"step: {line}")
            return
        if isinstance(event, StatusEvent):
            line = _one_line(event.text)
            if not line:
                return
            if self.json:
                self._json({"type": "status", "text": line})
            elif self.context.console.in_tty and not self.quiet:
                self.context.console.err(line)
            return
        if isinstance(event, ChangeEvent):
            path = _one_line(event.change.path)
            if self.json:
                self._json({"type": "change", "path": path, "written": event.written})
            elif event.written and not self.quiet:
                self._text(f"change: {path}")
            return
        if isinstance(event, DoneEvent):
            outcome["done"] = event.reply
            return
        if isinstance(event, FailedEvent):
            outcome["failed"] = event.error

    def _approve(self, change: Change) -> Answer:
        path = _one_line(change.path) or "that file"
        if self.yes:
            return "yes"
        if not self.context.console.in_tty:
            self._tell(BrainError("refused", f"{path} not changed.", "Add --yes to allow it."))
            return "no"
        try:
            verb = "Remove" if change.new is None else "Write"
            allowed = self.context.console.confirm(f"{verb} {path}?")
        except BrainError as error:
            self._tell(error)
            return "no"
        return "yes" if allowed else "no"

    def _remember(self, role: MessageRole, text: str) -> None:
        try:
            self.context.store.append(self.thread, Message(role, text, _stamp()))
        except OSError:
            raise BrainError(
                "storage", "This thread could not be saved.", "Check the disk and try again."
            ) from None

    def _mark_stopped(self) -> None:
        try:
            self._remember("note", "Stopped.")
        except BrainError as error:
            self._tell(error)

    def _tell(self, error: BrainError) -> None:
        _report(self.context, self.args, error)
        if self.file is not None and self.json:
            self.file.write(json.dumps(_error_body(error), ensure_ascii=False) + "\n")
            self.file.flush()

    def _stop_or_tell(self, error: BrainError) -> int | None:
        self._tell(error)
        if error.code == "signed_out" or not self.context.console.in_tty or self.no_input:
            return error.exit_code
        return None

    def _text(self, text: str) -> None:
        if self.json:
            return
        plain = _plain(text)
        self.context.console.out(plain)
        if self.file is not None:
            self.file.write(plain + "\n")
            self.file.flush()

    def _json(self, value: dict[str, Any]) -> None:
        self.context.console.json(value)
        if self.file is not None:
            self.file.write(json.dumps(value, ensure_ascii=False) + "\n")
            self.file.flush()


def _join_lines(chunks: Any) -> Any:
    """Join lines a person ended with a backslash. The backslash is not sent."""
    pending: str | None = None
    for raw in chunks:
        line = raw[:-1] if raw.endswith("\n") else raw
        if line.endswith("\r"):
            line = line[:-1]
        if line.endswith("\\"):
            chunk = line[:-1]
            pending = chunk if pending is None else pending + "\n" + chunk
            continue
        yield line if pending is None else pending + "\n" + line
        pending = None
    if pending:
        yield pending


def _input_chunks(args: Any) -> Any:
    words = list(getattr(args, "words", None) or [])
    if words:
        yield " ".join(words)
    if bool(getattr(args, "no_input", False)):
        return
    supplied = getattr(args, "lines", None)
    if supplied is None:
        while True:
            line = sys.stdin.readline()
            if line == "":
                return
            yield line
    yield from supplied


def run(args: Any, context: Context) -> int:
    session = _Chat(args, context)
    try:
        try:
            return session.go()
        except KeyboardInterrupt:
            return STOPPED
        except BrainError as error:
            _report(context, args, error)
            return error.exit_code
        except Exception:
            _report(context, args, BrainError(
                "internal", "Something broke in the client.", "Try again."
            ))
            return FAILED
    finally:
        session.close()


def add_args(parser: Any) -> None:
    parser.add_argument("words", nargs="*", help="one first line, then read more from stdin")


COMMAND = Command(
    name="chat",
    help="talk line by line, with no screen control",
    run=run,
    add_args=add_args,
    order=23,
    examples=("brain chat", "brain chat -c", "brain chat --json"),
)
