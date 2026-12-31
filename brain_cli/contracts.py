"""The shared contracts. Every part of the client is built against this file.

Nothing here talks to a network, a disk or a terminal. A part imports from
here, from its own files, and from the libraries PLAN.md section 6 names, and
from nothing else in the package. Changing a name or a meaning here is a
change to every part.
"""

from __future__ import annotations

import threading
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

# ---------------------------------------------------------------- exit codes

OK, FAILED, USAGE, SIGNED_OUT, REFUSED, STOPPED = 0, 1, 2, 3, 4, 130


# -------------------------------------------------------------------- errors

ErrorCode = Literal[
    "usage", "signed_out", "offline", "timeout", "busy", "down", "refused",
    "protocol", "too_long", "empty", "steps", "storage", "config", "terminal", "internal",
]


class BrainError(Exception):
    """A failure in words the person can act on. Never shown as a traceback."""

    def __init__(self, code: ErrorCode, message: str, hint: str = "", *, retry: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message  # What happened, one sentence.
        self.hint = hint  # What to do, one sentence or a command.
        self.retry = retry  # True when the same request may work if sent again.

    @property
    def exit_code(self) -> int:
        return {"usage": USAGE, "too_long": USAGE, "signed_out": SIGNED_OUT, "refused": REFUSED}.get(self.code, FAILED)


class Cancel:
    """One stop signal for one turn. Safe from any thread."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._hooks: list[Callable[[], None]] = []

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def cancel(self) -> None:
        with self._lock:
            if self._event.is_set():
                return
            self._event.set()
            hooks, self._hooks = self._hooks, []
        for hook in hooks:
            hook()

    def on_cancel(self, hook: Callable[[], None]) -> None:
        """Run hook on cancel, or now if it already happened. For closing a socket."""
        with self._lock:
            if not self._event.is_set():
                self._hooks.append(hook)
                return
        hook()

    def wait(self, seconds: float) -> bool:
        return self._event.wait(seconds)


# ------------------------------------------------------------ text and canvas

Role = Literal[
    "text", "hint", "accent", "brand", "you", "brain", "code", "head", "link",
    "add", "remove", "error", "warn", "ok", "select",
]


@dataclass(frozen=True)
class Style:
    """What the text means. The theme decides the colour."""

    role: Role = "text"
    bold: bool = False
    dim: bool = False
    italic: bool = False
    underline: bool = False
    reverse: bool = False
    link: str = ""  # A URL. Drawn with OSC 8 where the terminal has it.
    block: bool = False  # Fill with the role's background.


PLAIN = Style()
Span = tuple[str, Style]
Line = tuple[Span, ...]


def clean(text: str) -> str:
    """Drop control characters, so a reply or a file cannot drive the terminal."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").expandtabs(4)
    return "".join(ch for ch in text if ch == "\n" or unicodedata.category(ch) != "Cc")


def char_cells(ch: str) -> int:
    """Columns one character takes: 0 for marks that join, 2 for wide, else 1."""
    if ch.isascii():
        return 1
    if unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in "WF" else 1


def cells(text: str) -> int:
    return len(text) if text.isascii() else sum(map(char_cells, text))


class Canvas:
    """A grid of cells. Screens draw on it, the terminal paints what changed."""

    def __init__(self, rows: int, cols: int) -> None:
        self.rows, self.cols = rows, cols
        self.grid: list[list[Span]] = [[(" ", PLAIN)] * cols for _ in range(rows)]
        self.cursor: tuple[int, int] | None = None  # Where the real cursor goes. None hides it.

    def put(self, y: int, x: int, text: str, style: Style = PLAIN) -> int:
        """Draw one line of text, cut at the edges. Returns the column after it."""
        for ch in text:
            width = char_cells(ch)
            if width == 0:
                if 0 <= y < self.rows and 0 < x <= self.cols and self.grid[y][x - 1][0]:
                    old, kept = self.grid[y][x - 1]
                    self.grid[y][x - 1] = (old + ch, kept)
                continue
            if 0 <= y < self.rows and x >= 0 and x + width <= self.cols:
                self.grid[y][x] = (ch, style)
                if width == 2:
                    self.grid[y][x + 1] = ("", style)  # The right half of a wide one.
            x += width
        return x

    def put_line(self, y: int, x: int, line: Iterable[Span]) -> int:
        for text, style in line:
            x = self.put(y, x, text, style)
        return x

    def fill(self, y: int, x: int, rows: int, cols: int, style: Style = PLAIN, ch: str = " ") -> None:
        for row in range(y, y + rows):
            self.put(row, x, ch * cols, style)

    def text(self) -> str:
        """The grid as plain text. What tests read."""
        return "\n".join("".join(ch for ch, _style in row).rstrip() for row in self.grid)


# --------------------------------------------------------------------- input


@dataclass(frozen=True)
class Key:
    """One key. name is a character, or: enter tab esc backspace delete up down
    left right home end pageup pagedown space f1 to f12."""

    name: str
    ctrl: bool = False
    alt: bool = False
    shift: bool = False

    def __str__(self) -> str:
        parts = [word for word, on in (("ctrl", self.ctrl), ("alt", self.alt), ("shift", self.shift)) if on]
        return "+".join([*parts, self.name])

    @classmethod
    def parse(cls, text: str) -> Key:
        """The other way round: Key.parse("ctrl+g")."""
        *mods, name = text.split("+") if text != "+" else ["+"]
        if not name or set(mods) - {"ctrl", "alt", "shift"}:
            raise ValueError(f"not a key: {text}")
        return cls(name, "ctrl" in mods, "alt" in mods, "shift" in mods)


@dataclass(frozen=True)
class Paste:
    text: str  # Cleaned, with \n line ends. Never sent by itself.


@dataclass(frozen=True)
class Resize:
    rows: int
    cols: int


@dataclass(frozen=True)
class Scroll:
    lines: int  # Negative is up. From a wheel, where the terminal reports one.


InputEvent = Key | Paste | Resize | Scroll


class Terminal(Protocol):
    """The real screen, or a fake one. Only app.py holds it."""

    def start(self) -> None: ...
    def stop(self) -> None: ...  # Restores everything. Safe to call twice.
    def size(self) -> tuple[int, int]: ...
    def paint(self, canvas: Canvas) -> None: ...  # Writes only what changed.
    def read(self, timeout: float) -> InputEvent | None: ...
    def write_raw(self, data: str) -> None: ...  # For OSC 52, a title, a bell.
    def suspend(self, run: Callable[[], int]) -> int: ...  # Give the terminal to $EDITOR and take it back.


# ------------------------------------------------------------------- threads

MessageRole = Literal["you", "brain", "step", "note", "error"]


@dataclass(frozen=True)
class Message:
    role: MessageRole
    text: str
    at: str = ""  # ISO 8601, UTC. Empty in threads from 0.3.0 and older.


@dataclass
class Thread:
    id: str
    title: str = "New thread"
    folder: str = ""  # Absolute path, or empty.
    updated: float = 0.0  # Seconds since the epoch.
    messages: list[Message] = field(default_factory=list)


class Store(Protocol):
    """Threads on this computer. "step" and "error" are shown, never kept."""

    def new(self, folder: str = "") -> Thread: ...  # Nothing on disk until the first append.
    def list(self, limit: int = 50, query: str = "") -> list[Thread]: ...  # Newest first, no messages.
    def load(self, thread_id: str) -> Thread: ...
    def find(self, name: str) -> Thread: ...  # An id, the start of one, or "last". BrainError "usage".
    def append(self, thread: Thread, message: Message) -> None: ...
    def rename(self, thread: Thread, title: str) -> None: ...
    def set_folder(self, thread: Thread, folder: str) -> None: ...
    def fork(self, thread: Thread, upto: int) -> Thread: ...  # A copy of the first upto messages.
    def delete(self, thread_id: str) -> None: ...


# --------------------------------------------------------- the hub and sign-in


@dataclass(frozen=True)
class Reply:
    text: str
    output_id: str = ""
    seconds: float = 0.0
    streamed: bool = False


class Backend(Protocol):
    def prompt_limit(self) -> int: ...  # Characters one prompt may hold. 8000 unless the hub says more.

    def chat(self, prompt: str, cancel: Cancel, on_text: Callable[[str], None]) -> Reply:
        """One answer. on_text gets each new piece, in order, when the hub streams.

        "".join(pieces) == Reply.text when streamed. Raises BrainError. On cancel
        the connection is closed and BrainError("refused", "Stopped.") is raised.
        """
        ...


AuthState = Literal["signed_in", "signed_out", "expired", "unreachable"]


@dataclass(frozen=True)
class SignOut:
    had_key: bool
    server: Literal["cancelled", "not_cancelled", "not_supported"]  # Of the key on the server.


class Auth(Protocol):
    def state(self, check: bool = False) -> AuthState: ...  # check asks the server.
    def key(self) -> str: ...  # BrainError "signed_out".
    def rejected(self) -> None: ...  # The server refused the key: forget it.
    def sign_in_code(self, show: Callable[[str, str], None], cancel: Cancel) -> None: ...  # show(code, url)
    def sign_in_key(self, api_key: str) -> None: ...
    def sign_out(self) -> SignOut: ...  # The local key goes whatever the server says.


# --------------------------------------------------------- folder and file steps


@dataclass(frozen=True)
class Change:
    """A file as it was and as it would be. None means it does not exist."""

    path: str  # Relative to the folder, with forward slashes.
    old: str | None
    new: str | None


@dataclass(frozen=True)
class ToolCall:
    name: str
    arg: str = ""
    body: str = ""


@dataclass(frozen=True)
class ToolResult:
    text: str  # What Brain reads next.
    change: Change | None = None  # Proposed, not done. The permission gate decides.
    failed: bool = False


class Workspace(Protocol):
    """The open folder. Nothing outside it, nothing hidden, never the app home."""

    root: Path

    def resolve(self, raw: str) -> Path | None: ...  # None when it is off limits.
    def files(self) -> list[str]: ...  # Relative paths, .gitignore honoured, capped.
    def read(self, raw: str) -> str: ...  # BrainError "usage" with a plain reason.
    def apply(self, change: Change) -> None: ...  # Atomic. Refuses if the file changed since change.old.
    def undo(self) -> list[Change]: ...  # Takes back the last turn's changes. Refuses the same way.
    def redo(self) -> list[Change]: ...  # Puts back what undo took, until the next apply.


@dataclass(frozen=True)
class Tool:
    name: str
    usage: str  # One line, as Brain is told it.
    run: Callable[[ToolCall, Workspace], ToolResult]


Answer = Literal["yes", "no", "always"]  # "always" turns the mode to "write" for this thread.
Mode = Literal["ask", "write", "read-only"]  # How changes are allowed. The setting changes.mode.


def settled(mode: Mode) -> Answer | None:
    """The answer when nobody needs asking. None means ask the person."""
    return {"write": "yes", "read-only": "no"}.get(mode)  # type: ignore[return-value]


# --------------------------------------------------------------------- turns


@dataclass(frozen=True)
class TextEvent:
    text: str  # A new piece of the answer.


@dataclass(frozen=True)
class StepEvent:
    text: str  # "read app.py". One line, for people.
    failed: bool = False


@dataclass(frozen=True)
class ChangeEvent:
    change: Change
    written: bool


@dataclass(frozen=True)
class StatusEvent:
    text: str  # "queued, 2 ahead". Replaces the last one.


@dataclass(frozen=True)
class ResetEvent:
    """The text so far was talk before a file step. Clear it; the answer follows."""


@dataclass(frozen=True)
class PromptEvent:
    """Sent before each call to the hub, so the person can see what Brain was given."""

    used: int  # Characters.
    limit: int
    left_out: int = 0  # Earlier messages that did not fit.


@dataclass(frozen=True)
class DoneEvent:
    reply: Reply


@dataclass(frozen=True)
class FailedEvent:
    error: BrainError


TurnEvent = TextEvent | StepEvent | ChangeEvent | StatusEvent | ResetEvent | PromptEvent | DoneEvent | FailedEvent


class Turns(Protocol):
    def run(
        self,
        thread: Thread,
        workspace: Workspace | None,
        cancel: Cancel,
        emit: Callable[[TurnEvent], None],
        approve: Callable[[Change], Answer],
    ) -> None:
        """Answer the last "you" message. Ends with exactly one Done or Failed."""
        ...


# ------------------------------------------------------------------ settings


@dataclass(frozen=True)
class Setting:
    key: str  # "screen.art"
    default: Any
    help: str
    kind: Literal["bool", "int", "str", "choice"] = "str"
    choices: tuple[str, ...] = ()
    env: str = ""  # "BRAIN_NO_ART"
    project: bool = False  # May a folder's own .brain.toml set it? Never for anything that widens access.


class Settings(Protocol):
    def get(self, key: str) -> Any: ...
    def origin(self, key: str) -> str: ...  # "default", "user file", "project file", "BRAIN_HUB", "flag"
    def set(self, key: str, value: Any) -> None: ...  # The user file. Keeps comments and unknown keys.


# ------------------------------------------------ what a part plugs in with


class Console(Protocol):
    """stdout and stderr for commands. The only way a command prints."""

    tty: bool  # stdout is a terminal.
    err_tty: bool
    in_tty: bool
    width: int

    def out(self, text: str, end: str = "\n") -> None: ...
    def err(self, text: str) -> None: ...  # "brain: " in front, on stderr.
    def json(self, value: Any) -> None: ...  # One line of JSON on stdout.
    def status(self, text: str) -> None: ...  # A live line on stderr. "" clears it. Nothing when not a tty.
    def confirm(self, question: str) -> bool: ...  # BrainError "usage" when nobody can answer.


@dataclass
class Context:
    """What a command gets. Built once by cli.py."""

    console: Console
    settings: Settings
    store: Store
    auth: Auth
    backend: Backend
    turns: Turns
    open_folder: Callable[[str], Workspace]  # BrainError "usage" when it is not a folder.
    home: Path
    cwd: Path
    version: str


@dataclass(frozen=True)
class Command:
    """brain_cli/commands/<name>.py has COMMAND = Command(...)."""

    name: str
    help: str  # Lower case, no full stop: "sign in on this device".
    run: Callable[[Any, Context], int]  # (parsed args, context) -> exit code
    add_args: Callable[[Any], None] = lambda parser: None
    order: int = 50
    examples: Sequence[str] = ()


@runtime_checkable
class Screen(Protocol):
    """brain_cli/screens/<name>.py has SCREEN = a class with these."""

    name: str

    def enter(self, app: App, **kwargs: Any) -> None: ...
    def draw(self, canvas: Canvas, app: App) -> None: ...  # The whole canvas. No side effects.
    def key(self, event: InputEvent, app: App) -> bool: ...  # False lets the app's own keys have it.
    def tick(self, app: App) -> bool: ...  # About ten times a second. True asks for a redraw.
    def hints(self, app: App) -> list[tuple[str, str]]: ...  # [("enter", "send")] for the bottom line.


@dataclass
class Live:
    """The turn under way, as a screen draws it. The app keeps it up to date."""

    text: str = ""  # The answer so far.
    steps: list[Message] = field(default_factory=list)  # Moves into the thread, in memory, when the turn ends.
    status: str = ""
    started: float = 0.0  # time.monotonic()
    prompt: PromptEvent | None = None


class App(Protocol):
    """What screens and slash commands may do. Everything runs on one thread."""

    context: Context
    thread: Thread
    workspace: Workspace | None
    draft: Any  # ui/editor.py's Editor.
    busy: bool  # A turn is running.
    live: Live | None  # Set while busy.
    queue: list[str]  # Sent during the turn, oldest first. Screens read it; unqueue() takes from it.
    mode: Mode  # For the open thread. Starts as changes.mode.
    message: str  # The bottom line, until the next key.

    def push(self, screen: str, **kwargs: Any) -> None: ...
    def pop(self) -> None: ...
    def quit(self, code: int = 0) -> None: ...
    def send(self, text: str) -> None: ...  # Queued when busy.
    def unqueue(self) -> str: ...  # Takes back the newest. "" when there is none.
    def add(self, message: Message) -> None: ...  # Into the thread and its file, without asking Brain.
    def answer(self, answer: Answer) -> None: ...  # To the change on screen. The "approve" screen calls it.
    def stop(self) -> None: ...
    def retry(self) -> None: ...
    def open_thread(self, thread: Thread) -> None: ...
    def open_folder(self, path: str) -> None: ...
    def notify(self, text: str) -> None: ...
    def call(self, work: Callable[[], Any], then: Callable[[Any], None]) -> None: ...  # work off the thread, then on it.


@dataclass(frozen=True)
class Slash:
    """brain_cli/slash/<name>.py has SLASH = Slash(...)."""

    name: str
    help: str
    run: Callable[[App, str], None]
    complete: Callable[[App, str], list[str]] = lambda app, prefix: []
    order: int = 50
