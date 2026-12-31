"""Fakes for building a part before the others exist. Tests use these too."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from .contracts import (
    Answer, BrainError, Cancel, Canvas, Change, Context, DoneEvent, FailedEvent, InputEvent, Key, Live, Message,
    Mode, Reply, SignOut, TextEvent, Thread,
)


class FakeTerminal:
    """Feed it events, read back the last painted text."""

    def __init__(self, rows: int = 24, cols: int = 80, events: list[InputEvent] | None = None) -> None:
        self.rows, self.cols = rows, cols
        self.events = list(events or [])
        self.shown = ""
        self.raw: list[str] = []
        self.running = False

    def start(self) -> None:
        self.running = True

    def stop(self) -> None:
        self.running = False

    def size(self) -> tuple[int, int]:
        return self.rows, self.cols

    def paint(self, canvas: Canvas) -> None:
        self.shown = canvas.text()

    def read(self, timeout: float) -> InputEvent | None:
        return self.events.pop(0) if self.events else None

    def write_raw(self, data: str) -> None:
        self.raw.append(data)

    def suspend(self, run: Callable[[], int]) -> int:
        return run()

    def type(self, text: str) -> None:
        self.events += [Key("enter" if ch == "\n" else "space" if ch == " " else ch) for ch in text]


class FakeStore:
    def __init__(self) -> None:
        self.threads: dict[str, Thread] = {}
        self.count = 0

    def new(self, folder: str = "") -> Thread:
        self.count += 1
        return Thread(id=f"t{self.count:03}", folder=folder, updated=float(self.count))

    def list(self, limit: int = 50, query: str = "") -> list[Thread]:
        found = [t for t in self.threads.values() if query.lower() in t.title.lower()]
        return sorted(found, key=lambda t: t.updated, reverse=True)[:limit]

    def load(self, thread_id: str) -> Thread:
        return self.threads[thread_id]

    def find(self, name: str) -> Thread:
        rows = self.list()
        close = rows[:1] if name == "last" else [t for t in rows if t.id.startswith(name)]
        if len(close) != 1:
            raise BrainError("usage", f"No single thread matches {name}.", "brain threads")
        return close[0]

    def append(self, thread: Thread, message: Message) -> None:
        if message.role == "you" and thread.title == "New thread":
            thread.title = message.text.splitlines()[0][:80]
        thread.messages.append(message)
        if message.role in ("you", "brain", "note"):
            self.threads[thread.id] = thread

    def rename(self, thread: Thread, title: str) -> None:
        thread.title = title

    def set_folder(self, thread: Thread, folder: str) -> None:
        thread.folder = folder

    def fork(self, thread: Thread, upto: int) -> Thread:
        copy = self.new(thread.folder)
        copy.title, copy.messages = thread.title, list(thread.messages[:upto])
        self.threads[copy.id] = copy
        return copy

    def delete(self, thread_id: str) -> None:
        del self.threads[thread_id]


class FakeBackend:
    """Answers from a list, in pieces. An exception in the list is raised."""

    def __init__(self, *answers: str | BrainError, piece: int = 5) -> None:
        self.answers = list(answers)
        self.piece = piece
        self.prompts: list[str] = []

    def prompt_limit(self) -> int:
        return 8000

    def chat(self, prompt: str, cancel: Cancel, on_text: Callable[[str], None]) -> Reply:
        self.prompts.append(prompt)
        answer = self.answers.pop(0) if self.answers else "ok"
        if isinstance(answer, BrainError):
            raise answer
        for at in range(0, len(answer), self.piece):
            if cancel.cancelled:
                raise BrainError("refused", "Stopped.")
            on_text(answer[at:at + self.piece])
        return Reply(answer, streamed=True)


class FakeAuth:
    def __init__(self, signed_in: bool = True) -> None:
        self.signed_in = signed_in

    def state(self, check: bool = False) -> str:
        return "signed_in" if self.signed_in else "signed_out"

    def key(self) -> str:
        if not self.signed_in:
            raise BrainError("signed_out", "Not signed in.", "brain login")
        return "not-a-real-key"

    def rejected(self) -> None:
        self.signed_in = False

    def sign_in_code(self, show: Callable[[str, str], None], cancel: Cancel) -> None:
        show("1234 5678", "https://example.test/sign-in")
        self.signed_in = True

    def sign_in_key(self, api_key: str) -> None:
        self.signed_in = True

    def sign_out(self) -> SignOut:
        had, self.signed_in = self.signed_in, False
        return SignOut(had, "cancelled")


class FakeTurns:
    """Sends the last message to a backend and nothing else."""

    def __init__(self, backend: FakeBackend) -> None:
        self.backend = backend

    def run(self, thread: Thread, workspace: Any, cancel: Cancel, emit: Callable[[Any], None],
            approve: Callable[[Change], Answer]) -> None:
        try:
            emit(DoneEvent(self.backend.chat(thread.messages[-1].text, cancel, lambda text: emit(TextEvent(text)))))
        except BrainError as error:
            emit(FailedEvent(error))


class FakeSettings:
    def __init__(self, **values: Any) -> None:
        self.values = {key.replace("__", "."): value for key, value in values.items()}

    def get(self, key: str) -> Any:
        return self.values.get(key)

    def origin(self, key: str) -> str:
        return "user file" if key in self.values else "default"

    def set(self, key: str, value: Any) -> None:
        self.values[key] = value


class FakeConsole:
    def __init__(self, tty: bool = False, answers: list[bool] | None = None) -> None:
        self.tty = self.err_tty = self.in_tty = tty
        self.width = 80
        self.stdout, self.stderr = "", ""
        self.statuses: list[str] = []
        self.answers = list(answers or [])

    def out(self, text: str, end: str = "\n") -> None:
        self.stdout += text + end

    def err(self, text: str) -> None:
        self.stderr += f"brain: {text}\n"

    def json(self, value: Any) -> None:
        import json

        self.out(json.dumps(value, ensure_ascii=False))

    def status(self, text: str) -> None:
        self.statuses.append(text)

    def confirm(self, question: str) -> bool:
        if not self.answers:
            raise BrainError("usage", "Nobody is here to answer.", "Add --yes.")
        return self.answers.pop(0)


def fake_context(*answers: str | BrainError, home: Path | None = None, tty: bool = False) -> Context:
    backend = FakeBackend(*answers)

    def no_folder(raw: str) -> Any:
        raise BrainError("usage", f"No folder {raw}.")

    return Context(
        console=FakeConsole(tty), settings=FakeSettings(), store=FakeStore(), auth=FakeAuth(), backend=backend,
        turns=FakeTurns(backend), open_folder=no_folder, home=home or Path("home"), cwd=Path.cwd(), version="0.0.0",
    )


class FakeApp:
    """An app for one screen or slash command. Records what was asked of it."""

    def __init__(self, context: Context | None = None) -> None:
        self.context = context or fake_context()
        self.thread = self.context.store.new()
        self.workspace: Any = None
        self.draft: Any = None
        self.busy = False
        self.live: Live | None = None
        self.queue: list[str] = []
        self.mode: Mode = "ask"
        self.message = ""
        self.calls: list[tuple[str, Any]] = []

    def push(self, screen: str, **kwargs: Any) -> None:
        self.calls.append(("push", (screen, kwargs)))

    def pop(self) -> None:
        self.calls.append(("pop", None))

    def quit(self, code: int = 0) -> None:
        self.calls.append(("quit", code))

    def send(self, text: str) -> None:
        self.calls.append(("send", text))

    def unqueue(self) -> str:
        return self.queue.pop() if self.queue else ""

    def add(self, message: Message) -> None:
        self.context.store.append(self.thread, message)
        self.calls.append(("add", message))

    def answer(self, answer: Answer) -> None:
        self.calls.append(("answer", answer))

    def stop(self) -> None:
        self.calls.append(("stop", None))

    def retry(self) -> None:
        self.calls.append(("retry", None))

    def open_thread(self, thread: Thread) -> None:
        self.thread = thread
        self.calls.append(("open_thread", thread.id))

    def open_folder(self, path: str) -> None:
        self.calls.append(("open_folder", path))

    def notify(self, text: str) -> None:
        self.message = text

    def call(self, work: Callable[[], Any], then: Callable[[Any], None]) -> None:
        then(work())


def show(screen: Any, app: FakeApp, rows: int = 24, cols: int = 80) -> str:
    """Draw a screen once and give back its text."""
    canvas = Canvas(rows, cols)
    screen.draw(canvas, app)
    return canvas.text()
