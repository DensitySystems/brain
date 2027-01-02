"""The one loop every screen lives in.

A turn runs on its own thread and only posts events. The loop joins text that
arrives between frames and draws at most 60 times a second, so a fast answer
cannot flood the screen or block a key. The thread file is replaced whole, or
left to store.py once that lane has landed, so a kill cannot tear a line.
"""

from __future__ import annotations

import importlib.util
import json
import os
import threading
import time
import traceback
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .contracts import (
    Answer, BrainError, Cancel, Canvas, Change, Context, DoneEvent, FailedEvent, InputEvent, Key, Live,
    Message, Mode, Paste, PromptEvent, ResetEvent, Resize, StatusEvent, StepEvent, Terminal, TextEvent,
    Thread, TurnEvent, settled,
)

_BINARY = getattr(os, "O_BINARY", 0)
FRAME = 1 / 60
TICK = 0.1
AGAIN = 2.0  # A second Ctrl-C or Esc still counts inside this window.
REPORTS = 10
JOIN_AT = 32  # Pieces waiting to be drawn. Joined so a flood cannot pile up events.


def _utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _store_owns_log() -> bool:
    """Lane 05 writes the thread file. Until that module exists, the loop does."""
    return importlib.util.find_spec("brain_cli.store") is not None


def _mkdir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


def _replace_shared(src: Path, dst: Path) -> None:
    """Rename over a file another reader may still have open on Windows."""
    for attempt in range(40):
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            sharing = isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (5, 32)
            if not sharing or attempt == 39:
                raise
            time.sleep(0.02)


def atomic_write(path: Path, data: str, *, sync: bool = True) -> None:
    """Replace path with a finished file. A kill keeps the old one or the new one."""
    _mkdir(path.parent)
    temporary = path.with_name(path.name + ".tmp")
    blob = data.encode("utf-8")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _BINARY, 0o600)
    try:
        view = memoryview(blob)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError(f"could not write {path.name}")
            view = view[written:]
        if sync:
            os.fsync(fd)
    finally:
        os.close(fd)
    _replace_shared(temporary, path)


class Draft:
    """Enough of an editor for the loop until ui/editor.py lands."""

    def __init__(self) -> None:
        self.text = ""
        self.cursor = 0

    def set(self, text: str) -> None:
        self.text = text
        self.cursor = len(text)

    def insert(self, text: str) -> None:
        self.text = self.text[:self.cursor] + text + self.text[self.cursor:]
        self.cursor += len(text)

    def take(self) -> str:
        text, self.text, self.cursor = self.text, "", 0
        return text


def make_draft() -> Any:
    try:
        from .ui.editor import Editor
    except ImportError:
        return Draft()
    return Editor()


def screen_types() -> dict[str, Any]:
    try:
        from .loader import screens
    except ImportError:
        return {}
    try:
        found = screens()
    except Exception:
        return {}
    return dict(found)


class App:
    """Screen stack, keys, and turns. Screens call this only from the loop thread."""

    def __init__(
        self,
        context: Context,
        terminal: Terminal,
        *,
        screens: Mapping[str, Any] | None = None,
        folder: str = "",
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.context = context
        self.terminal = terminal
        self.thread = context.store.new(folder)
        self.workspace: Any = None
        self.draft = make_draft()
        self.busy = False
        self.live: Live | None = None
        self.queue: list[str] = []  # Sent while busy, oldest first. Up takes the newest back.
        raw_mode = context.settings.get("changes.mode")
        self.mode: Mode = raw_mode if raw_mode in ("ask", "write", "read-only") else "ask"
        self.message = ""
        self.history: list[str] = []  # Drafts cleared with Esc Esc. Newest last.
        self.sent: list[str] = []
        self.received = 0  # Characters posted by the turn, before they are drawn.
        self.pending_high_water = 0
        self._report_seq = 0
        self._screens = dict(screens) if screens is not None else screen_types()
        self._stack: list[Any] = []
        self._clock = clock or time.monotonic
        self._code = 0
        self._quit = False
        self._dirty = True
        self._cancel: Cancel | None = None
        self._worker: threading.Thread | None = None
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._chunks: list[str] = []
        self._incoming: list[TurnEvent] = []
        self._jobs: list[Callable[[], None]] = []
        self._ctrl_c_at: float | None = None
        self._esc_at: float | None = None
        self._saved_text: str | None = None
        self._generation = 0
        self._finished = -1
        self._partial_at = 0.0
        self._partial_due = False
        self._decision: tuple[dict[str, Answer], threading.Event] | None = None
        if folder:
            self.open_folder(folder)

    def run(self) -> int:
        self.terminal.start()
        try:
            self._resume_thread()
            self._load_unsent()
            self._recover_partial()
            if not self._stack and "home" in self._screens:
                self.push("home")
            self._loop()
        finally:
            self._shutdown()
            try:
                self.terminal.stop()
            except Exception:
                self._report("terminal", "stop", BrainError("terminal", "The terminal could not be restored."))
        return self._code

    def push(self, screen: str, **kwargs: Any) -> None:
        obj = self._open(screen, kwargs)
        if obj is None:
            return
        self._stack.append(obj)
        self._dirty = True

    def pop(self) -> None:
        if self._stack:
            self._stack.pop()
            self._dirty = True

    def replace(self, screen: str, **kwargs: Any) -> None:
        """Swap the top screen. The one under it stays if the new one cannot open."""
        obj = self._open(screen, kwargs)
        if obj is None:
            return
        if self._stack:
            self._stack.pop()
        self._stack.append(obj)
        self._dirty = True

    def quit(self, code: int = 0) -> None:
        self._code = code
        self._quit = True
        if self.busy:
            self.stop()
        self._wake.set()

    def send(self, text: str) -> None:
        if not str(text).strip():
            return
        if self.busy:
            self.queue.append(text)
            self._save_unsent()
            self._dirty = True
            return
        self._begin(text)

    def unqueue(self) -> str:
        """Take back the newest message waiting to be sent. Empty when nothing is waiting."""
        if not self.queue:
            return ""
        text = self.queue.pop()
        self.draft.set(text)
        self._save_unsent()
        self._dirty = True
        return text

    def add(self, message: Message) -> None:
        """Into the thread and its file, without asking Brain."""
        self._commit(message)
        self._dirty = True

    def stop(self) -> None:
        cancel = self._cancel
        if cancel is not None:
            cancel.cancel()

    def retry(self) -> None:
        if self.busy:
            return
        if not any(message.role == "you" for message in self.thread.messages):
            self.notify("Nothing to ask again.")
            return
        self._start_worker()

    def open_thread(self, thread: Thread) -> None:
        if self.busy:
            self.stop()
        self._save_unsent()
        self.thread = thread
        self.live = None
        self.queue.clear()
        self._load_unsent()
        self._recover_partial()
        self._dirty = True

    def open_folder(self, path: str) -> None:
        try:
            self.workspace = self.context.open_folder(path)
        except BrainError as error:
            self.notify(error.message)
            return
        folder = str(self.workspace.root)
        self.context.store.set_folder(self.thread, folder)
        self._dirty = True

    def notify(self, text: str) -> None:
        self.message = text
        self._dirty = True

    def call(self, work: Callable[[], Any], then: Callable[[Any], None]) -> None:
        """work on its own thread, then back on the loop. A failure is a report, not a traceback."""

        def runner() -> None:
            try:
                value = work()
            except Exception as exc:
                self._post(lambda: self._report("call", "work", exc))
                return
            self._post(lambda: then(value))

        threading.Thread(target=runner, daemon=True).start()

    def answer(self, answer: Answer) -> None:
        """The approval screen's answer. "always" allows the rest of this thread."""
        if answer == "always":
            self.mode = "write"
        pending = self._decision
        if pending is None:
            return
        box, done = pending
        box["answer"] = "yes" if answer == "always" else answer
        self._decision = None
        done.set()
        self._dirty = True

    def handle(self, event: InputEvent) -> None:
        self.message = ""
        self._dirty = True
        if isinstance(event, Resize):
            return
        screen = self._stack[-1] if self._stack else None
        if screen is not None:
            try:
                taken = bool(screen.key(event, self))
            except Exception as exc:
                self._fail_screen(screen, "key", exc)
                return
            if taken:
                self._ctrl_c_at = None
                self._esc_at = None
                return
        self._app_key(event)

    def _loop(self) -> None:
        next_tick = time.monotonic()
        next_draw = time.monotonic()
        while not self._quit:
            self._drain()
            if self._partial_due:
                self._write_partial()
            self._watch_draft()
            now = time.monotonic()
            if now >= next_tick:
                self._tick()
                next_tick = now + TICK
            if self._dirty and now >= next_draw:
                self._draw()
                next_draw = time.monotonic() + FRAME
            wait = next_tick - time.monotonic()
            if self._dirty:
                wait = min(wait, max(0.0, next_draw - time.monotonic()))
            self._read(max(0.0, min(wait, FRAME)))

    def _read(self, timeout: float) -> None:
        """Read one burst. A fake terminal returns at once, so wait out the rest here."""
        started = time.monotonic()
        try:
            event = self.terminal.read(timeout)
        except Exception as exc:
            self._report("terminal", "read", exc)
            return
        if event is None:
            left = timeout - (time.monotonic() - started)
            if left > 0.001:
                self._wake.wait(left)
                self._wake.clear()
                try:
                    event = self.terminal.read(0)
                except Exception as exc:
                    self._report("terminal", "read", exc)
                    return
        while event is not None and not self._quit:
            self.handle(event)
            try:
                event = self.terminal.read(0)
            except Exception as exc:
                self._report("terminal", "read", exc)
                return

    def _app_key(self, event: InputEvent) -> None:
        if isinstance(event, Paste):
            insert = getattr(self.draft, "insert", None)
            if insert is not None:
                insert(event.text)
            else:
                self.draft.set(self.draft.text + event.text)
            self._save_unsent()
            return
        if not isinstance(event, Key):
            return
        name = str(event)
        if name == "ctrl+c":
            self._ctrl_c()
            return
        if name == "esc":
            self._esc()
            return
        self._ctrl_c_at = None
        self._esc_at = None
        if name == "ctrl+d" and not self.draft.text:
            self.quit(0)
            return
        if name == "ctrl+l":
            self._dirty = True
            return
        if name == "ctrl+n":
            self._new_thread()
            return
        if name == "ctrl+g":
            self._open_editor()
            return
        if name == "enter":
            self._send_draft()
            return
        if name == "up" and self.queue:
            self.unqueue()

    def _open_editor(self) -> None:
        """Ctrl-G. The screen hands this key back so the app can give the terminal to the editor."""
        try:
            from brain_cli.local.editor import edit
        except ImportError:
            return
        current = self.draft.text if isinstance(getattr(self.draft, "text", None), str) else ""

        def work() -> int:
            try:
                edited = edit(current)
            except Exception:
                return 1
            if hasattr(self.draft, "set"):
                self.draft.set(edited)
            self._save_unsent()
            return 0

        try:
            self.terminal.suspend(work)
        except Exception:
            return

    def _ctrl_c(self) -> None:
        # Stop an answer, else clear the draft, else a second press inside the window quits.
        self._esc_at = None
        if self.busy:
            self._ctrl_c_at = None
            self.stop()
            return
        if self.draft.text:
            self._ctrl_c_at = None
            self.draft.set("")
            self._save_unsent()
            return
        now = self._clock()
        if self._ctrl_c_at is not None and now - self._ctrl_c_at <= AGAIN:
            self.quit(130)
            return
        self._ctrl_c_at = now
        self.notify("Press Ctrl-C again to quit.")

    def _esc(self) -> None:
        # Close the top screen, else stop an answer, else go home.
        # A second Esc on that home screen clears the draft or brings the last send back.
        self._ctrl_c_at = None
        if len(self._stack) > 1:
            self._esc_at = None
            self.pop()
            return
        if self.busy:
            self._esc_at = None
            self.stop()
            return
        top = self._stack[-1] if self._stack else None
        if top is not None and getattr(top, "name", "") != "home" and "home" in self._screens:
            self._esc_at = None
            self.replace("home")
            return
        now = self._clock()
        if self._esc_at is None or now - self._esc_at > AGAIN:
            self._esc_at = now
            return
        self._esc_at = None
        if self.draft.text:
            self.history.append(self.draft.text)
            self.draft.set("")
            self._save_unsent()
            return
        if not self.sent:
            self.notify("No earlier message.")
            return
        self.draft.set(self.sent[-1])
        self._save_unsent()

    def _send_draft(self) -> None:
        take = getattr(self.draft, "take", None)
        text = take() if take is not None else self.draft.text
        if take is None:
            self.draft.set("")
        self._save_unsent()
        self.send(text)

    def _new_thread(self) -> None:
        if self.busy:
            self.stop()
        self._save_unsent()
        folder = self.thread.folder
        self.thread = self.context.store.new(folder)
        self.draft.set("")
        self.queue.clear()
        self.live = None
        self._saved_text = ""
        self._load_unsent()
        self._dirty = True

    def _tick(self) -> None:
        screen = self._stack[-1] if self._stack else None
        if screen is None:
            return
        try:
            if screen.tick(self):
                self._dirty = True
        except Exception as exc:
            self._fail_screen(screen, "tick", exc)

    def _draw(self) -> None:
        try:
            rows, cols = self.terminal.size()
        except Exception as exc:
            self._report("terminal", "size", exc)
            return
        rows, cols = max(1, int(rows)), max(1, int(cols))
        while not self._quit:
            canvas = Canvas(rows, cols)
            screen = self._stack[-1] if self._stack else None
            if screen is None:
                self._paint(canvas)
                return
            try:
                screen.draw(canvas, self)
            except Exception as exc:
                self._fail_screen(screen, "draw", exc)
                continue
            self._paint(canvas)
            return

    def _paint(self, canvas: Canvas) -> None:
        try:
            self.terminal.paint(canvas)
        except Exception as exc:
            self._report("terminal", "paint", exc)
        self._dirty = False

    def _fail_screen(self, screen: Any, where: str, exc: BaseException) -> None:
        name = str(getattr(screen, "name", "screen"))
        if self._stack and self._stack[-1] is screen:
            self._stack.pop()
        self._report(name, where, exc)
        self.notify(f"{name} closed. A report was saved.")
        self._dirty = True

    def _open(self, screen: str, kwargs: dict[str, Any]) -> Any | None:
        found = self._screens.get(screen)
        if found is None:
            self.notify(f"No screen {screen}.")
            return None
        try:
            obj = self._spawn(found)
            obj.enter(self, **kwargs)
        except Exception as exc:
            self._report(str(getattr(found, "name", screen)), "enter", exc)
            return None
        return obj

    def _spawn(self, found: Any) -> Any:
        # A class or a zero-arg factory. An object that can already draw is used as-is.
        if isinstance(found, type) or (callable(found) and not hasattr(found, "enter")):
            return found()
        return found

    def _begin(self, text: str) -> None:
        self.sent.append(text)
        self._commit(Message("you", text, at=_utc()))
        self._start_worker()

    def _start_worker(self) -> None:
        self._generation += 1
        generation = self._generation
        self.busy = True
        self.live = Live(started=time.monotonic())
        with self._lock:
            self._chunks.clear()
        self._cancel = Cancel()
        self._dirty = True
        self._clear_partial()
        worker = threading.Thread(
            target=self._turn, args=(self._cancel, generation), daemon=True, name="brain-turn",
        )
        self._worker = worker
        worker.start()

    def _turn(self, cancel: Cancel, generation: int) -> None:
        def emit(event: TurnEvent) -> None:
            if generation != self._generation:
                return
            self._post_event(event)

        try:
            self.context.turns.run(self.thread, self.workspace, cancel, emit, self._approve)
        except Exception as exc:
            self._report("turn", "run", exc)
            emit(FailedEvent(BrainError("internal", "Something went wrong in the client.")))

    def _approve(self, change: Change) -> Answer:
        # A stopped turn does not ask. A mode that is already settled does not ask either.
        if self._quit or (self._cancel is not None and self._cancel.cancelled):
            return "no"
        chosen = settled(self.mode)
        if chosen is not None:
            return chosen
        if "approve" not in self._screens:
            return "no"
        box: dict[str, Answer] = {}
        done = threading.Event()

        def ask() -> None:
            self._decision = (box, done)
            self.push("approve", change=change)

        self._post(ask)
        while not done.wait(0.05):
            if self._quit or (self._cancel is not None and self._cancel.cancelled):
                return "no"
        return box.get("answer", "no")

    def _post_event(self, event: TurnEvent) -> None:
        with self._lock:
            if isinstance(event, TextEvent):
                self._chunks.append(event.text)
                self.received += len(event.text)
                self.pending_high_water = max(self.pending_high_water, len(self._chunks))
                # One string, not one object per piece. The frame joins whatever landed.
                if len(self._chunks) >= JOIN_AT:
                    self._chunks = ["".join(self._chunks)]
            else:
                if self._chunks:
                    self._incoming.append(TextEvent("".join(self._chunks)))
                    self._chunks = []
                self._incoming.append(event)
        self._wake.set()

    def _post(self, job: Callable[[], None]) -> None:
        with self._lock:
            self._jobs.append(job)
        self._wake.set()

    def _drain(self) -> None:
        with self._lock:
            chunks, self._chunks = self._chunks, []
            events, self._incoming = self._incoming, []
            jobs, self._jobs = self._jobs, []
        if chunks:
            self._grow("".join(chunks))
        for event in events:
            self._apply(event)
        for job in jobs:
            try:
                job()
            except Exception as exc:
                self._report("app", "job", exc)

    def _apply(self, event: TurnEvent) -> None:
        if isinstance(event, TextEvent):
            self._grow(event.text)
            return
        if isinstance(event, StatusEvent):
            self._ensure_live().status = event.text
            self._dirty = True
            return
        if isinstance(event, StepEvent):
            self._ensure_live().steps.append(Message("step", event.text, at=_utc()))
            self._dirty = True
            return
        if isinstance(event, PromptEvent):
            self._ensure_live().prompt = event
            self._dirty = True
            return
        if isinstance(event, ResetEvent):
            if self.live is not None:
                self.live.text = ""
            self._clear_partial()
            self._dirty = True
            return
        if isinstance(event, DoneEvent):
            self._finish_ok(event)
            return
        if isinstance(event, FailedEvent):
            self._finish_bad(event)

    def _already_finished(self) -> bool:
        return not self.busy and self._finished == self._generation

    def _finish_ok(self, event: DoneEvent) -> None:
        if self._already_finished():
            return
        self.busy = False
        self._finished = self._generation
        self._land_steps()
        self.live = None
        self._clear_partial()
        if event.reply.text:
            self._commit(Message("brain", event.reply.text, at=_utc()))
        self._dirty = True
        self._next_queued()

    def _finish_bad(self, event: FailedEvent) -> None:
        if self._already_finished():
            return
        self.busy = False
        self._finished = self._generation
        error = event.error
        stopped = self._quit or (error.code == "refused" and error.message == "Stopped.")
        if stopped:
            self._keep_stopped()
        else:
            self._land_steps()
            self.live = None
            self._clear_partial()
            self.context.store.append(self.thread, Message("error", error.message, at=_utc()))
            self.notify(error.message)
            self._save_unsent()
        self._dirty = True

    def _ensure_live(self) -> Live:
        if self.live is None:
            self.live = Live(started=time.monotonic())
        return self.live

    def _grow(self, text: str) -> None:
        self._ensure_live().text += text
        self._dirty = True
        self._save_partial()

    def _land_steps(self) -> None:
        """Steps stay in the thread so they can be unfolded. They are not written."""
        if self.live is None:
            return
        for step in self.live.steps:
            self.context.store.append(self.thread, step)

    def _keep_stopped(self) -> None:
        """What already arrived stays, with a note that the turn was stopped."""
        text = self.live.text if self.live is not None else ""
        self._land_steps()
        self.live = None
        self._clear_partial()
        if text:
            self._commit(Message("brain", text, at=_utc()))
        self._commit(Message("note", "Stopped.", at=_utc()))

    def _next_queued(self) -> None:
        if self._quit or not self.queue:
            self._save_unsent()
            return
        self._begin(self.queue.pop(0))

    def _commit(self, message: Message) -> None:
        self.context.store.append(self.thread, message)
        self._remember_open()
        if not _store_owns_log():
            self._snapshot()

    def _log_path(self) -> Path:
        return self.context.home / "logs" / f"{self.thread.id}.jsonl"

    def _snapshot(self) -> None:
        lines = [
            json.dumps({"role": message.role, "text": message.text, "at": message.at}, ensure_ascii=False)
            for message in self.thread.messages
            if message.role not in ("step", "error")
        ]
        try:
            atomic_write(self._log_path(), ("\n".join(lines) + "\n") if lines else "")
        except OSError as exc:
            self.notify("This thread could not be saved.")
            self._report("thread", "save", exc)

    def _read_log(self, thread_id: str) -> Thread | None:
        path = self.context.home / "logs" / f"{thread_id}.jsonl"
        if not path.is_file():
            return None
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            return None
        messages: list[Message] = []
        for line in raw.splitlines():
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            role = item.get("role")
            if role not in ("you", "brain", "note", "title", "fork"):
                continue
            messages.append(Message(role, str(item.get("text") or ""), str(item.get("at") or "")))
        thread = Thread(id=thread_id, messages=messages)
        first = next((message.text for message in messages if message.role == "you"), "")
        if first:
            thread.title = first.splitlines()[0][:80]
        return thread

    def _resume_thread(self) -> None:
        marker = self.context.home / "open-thread"
        if not marker.is_file():
            return
        try:
            thread_id = marker.read_text(encoding="utf-8").strip()
        except OSError:
            return
        if not thread_id:
            return
        loaded: Thread | None = None
        try:
            loaded = self.context.store.load(thread_id)
        except Exception:
            loaded = None
        if loaded is not None and loaded.messages:
            self.thread = loaded
            return
        if not _store_owns_log():
            from_disk = self._read_log(thread_id)
            if from_disk is not None:
                self.thread = from_disk
                return
        if loaded is not None:
            self.thread = loaded

    def _partial_path(self) -> Path:
        return self.context.home / "logs" / f"{self.thread.id}.partial"

    def _save_partial(self) -> None:
        now = time.monotonic()
        if self._partial_at and now - self._partial_at < 0.05:
            self._partial_due = True
            return
        self._write_partial()

    def _write_partial(self) -> None:
        # Beside the thread, never inside it, so a kill cannot tear a saved line.
        self._partial_at = time.monotonic()
        self._partial_due = False
        text = self.live.text if self.live is not None else ""
        if not text:
            self._clear_partial()
            return
        try:
            # No fsync: this is rewritten many times a second and must not delay a key.
            atomic_write(
                self._partial_path(),
                json.dumps({"text": text}, ensure_ascii=False),
                sync=False,
            )
        except OSError:
            pass

    def _clear_partial(self) -> None:
        try:
            self._partial_path().unlink(missing_ok=True)
        except OSError:
            pass

    def _recover_partial(self) -> None:
        path = self._partial_path()
        if not path.is_file():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        text = data.get("text") if isinstance(data, dict) else ""
        self._clear_partial()
        if text:
            self._commit(Message("brain", str(text), at=_utc()))
        self._commit(Message("note", "Stopped.", at=_utc()))

    def _remember_open(self) -> None:
        path = self.context.home / "open-thread"
        try:
            if path.is_file() and path.read_text(encoding="utf-8").strip() == self.thread.id:
                return
            atomic_write(path, self.thread.id + "\n")
        except OSError:
            pass

    def _unsent_path(self) -> Path:
        return self.context.home / "drafts" / self.thread.id

    def _save_unsent(self) -> None:
        text = str(getattr(self.draft, "text", "") or "")
        self._saved_text = text
        path = self._unsent_path()
        if not text and not self.queue:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            return
        try:
            atomic_write(
                path,
                json.dumps({"text": text, "queue": list(self.queue)}, ensure_ascii=False),
            )
            self._remember_open()
        except OSError:
            self.notify("The draft could not be saved.")

    def _load_unsent(self) -> None:
        path = self._unsent_path()
        self._saved_text = str(getattr(self.draft, "text", "") or "")
        if not path.is_file():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(data, dict):
            return
        self.draft.set(str(data.get("text") or ""))
        waiting = data.get("queue", data.get("queued")) or []
        self.queue = [item for item in waiting if isinstance(item, str)]
        self._saved_text = str(self.draft.text)

    def _watch_draft(self) -> None:
        text = str(getattr(self.draft, "text", "") or "")
        if text != self._saved_text:
            self._save_unsent()

    def _shutdown(self) -> None:
        if self.busy:
            self.stop()
        worker = self._worker
        if worker is not None:
            worker.join(timeout=1.0)
        self._drain()
        if self.busy or (self.live is not None and self.live.text):
            self._keep_stopped()
            self.busy = False
        self._save_unsent()

    def _report(self, name: str, where: str, exc: BaseException) -> None:
        folder = self.context.home / "reports"
        try:
            _mkdir(folder)
            self._report_seq += 1
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            body = f"{name} {where}\n{type(exc).__name__}: {exc}\n{traceback.format_exc()}"
            atomic_write(folder / f"{stamp}-{self._report_seq}-{name}-{where}.txt", body)
            files = sorted(item for item in folder.iterdir() if item.is_file() and not item.name.endswith(".tmp"))
            while len(files) > REPORTS:
                files.pop(0).unlink()
        except OSError:
            pass


def run(context: Context, terminal: Terminal, **kwargs: Any) -> int:
    return App(context, terminal, **kwargs).run()
