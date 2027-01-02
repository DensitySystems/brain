"""One question in, a stream of events out.

This is the only place that reads TOOL lines. A line can arrive split across
pieces, including the fence around it, and none of that line or a file body is
shown, not even for a moment. Talk before the first tool is cleared with a reset.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass

from .contracts import (
    Answer,
    Backend,
    BrainError,
    Cancel,
    Change,
    ChangeEvent,
    DoneEvent,
    FailedEvent,
    Reply,
    ResetEvent,
    StatusEvent,
    StepEvent,
    TextEvent,
    Thread,
    TurnEvent,
    Workspace,
    clean,
)
from .images import (
    FAILED, GENERATING, SLOW, ImageView, failed_line, image_messages, open_ask, open_line,
    picture_prompt, ready_line,
)
from .notes import first_open
from .prompt import build

MAX_STEPS = 12
_POLL_S = 0.25
_SLOW_S = 900.0

_READS = {"read", "list", "search"}
_CHANGES = {"write", "edit", "replace"}
_DENY = {"run_terminal_command", "run_terminal_cmd", "web_search", "web_fetch"}
_KINDS = _READS | _CHANGES | _DENY
_FILE = "<<<FILE>>>"
_OLD = "<<<OLD>>>"
_NEW = "<<<NEW>>>"
_END = "<<<END>>>"
_HEADS = ("TOOL", _FILE, _OLD, _NEW, _END, "```")
_KEY = re.compile(r"dcli_[A-Za-z0-9_-]{43}")
_RANGE = re.compile(r"^(.*)#(\d+)-(\d+)$")
_REFUSED = "That change was not allowed. "


@dataclass(frozen=True)
class _Call:
    kind: str
    arg: str
    body: str


@dataclass(frozen=True)
class _Prepared:
    label: str
    failed: bool
    result: str
    change: Change | None = None
    remember: tuple[str, str] | None = None


class Engine:
    """Turns.run. The backend is the hub; the workspace is the open folder, or none."""

    def __init__(
        self,
        backend: Backend,
        *,
        sleep: Callable[[float], None] | None = None,
        slow_after: float = _SLOW_S,
        poll_every: float = _POLL_S,
    ) -> None:
        self.backend = backend
        self._sleep = sleep or time.sleep
        self._slow_after = slow_after
        self._poll_every = poll_every
        self._auto = False
        self._closed = False
        self._shown: list[str] = []
        self._refused: set[tuple[str, str | None, str | None]] = set()

    def run(
        self,
        thread: Thread,
        workspace: Workspace | None,
        cancel: Cancel,
        emit: Callable[[TurnEvent], None],
        approve: Callable[[Change], Answer],
    ) -> None:
        self._auto = False
        self._closed = False
        self._shown = []
        self._refused = set()
        try:
            self._go(thread, workspace, cancel, emit, approve)
        except BrainError as error:
            self._fail(emit, _redact_error(error))

    def _go(
        self,
        thread: Thread,
        workspace: Workspace | None,
        cancel: Cancel,
        emit: Callable[[TurnEvent], None],
        approve: Callable[[Change], Answer],
    ) -> None:
        if workspace is not None:
            notice = first_open(workspace.root)
            if notice and not self._emit(emit, cancel, StatusEvent(notice)):
                return
        if self._open_saved(thread, emit):
            return
        if self._image(thread, cancel, emit):
            return
        steps: list[str] = []
        done_steps = 0
        read_full: dict[str, str] = {}
        while not self._closed:
            if self._stopped(emit, cancel):
                return
            limit = self.backend.prompt_limit()
            prompt = build(thread, workspace, steps, limit)
            gate = _Gate()
            streamed = False

            def on_text(piece: str, gate: _Gate = gate) -> None:
                nonlocal streamed
                streamed = True
                if self._closed or cancel.cancelled:
                    return
                for event in gate.feed(piece):
                    if not self._take(emit, cancel, event):
                        return

            try:
                reply = self.backend.chat(prompt.text, cancel, on_text)
            except BrainError as error:
                self._fail(emit, _redact_error(error))
                return
            if self._closed:
                return
            # A backend that does not stream still has to pass the same gate.
            if not streamed and reply.text:
                for event in gate.feed(reply.text):
                    if not self._take(emit, cancel, event):
                        return
            for event in gate.finish():
                if not self._take(emit, cancel, event):
                    return
            text = _redact(reply.text)
            calls = parse_calls(text)
            if not calls:
                shown = "".join(self._shown).strip()
                if not shown:
                    self._fail(emit, BrainError("empty", "Brain sent an empty reply.", "Try again."))
                    return
                self._done(emit, Reply(shown, reply.output_id, reply.seconds, reply.streamed))
                return
            for call in calls:
                if done_steps >= MAX_STEPS:
                    self._fail(emit, _steps_error())
                    return
                if self._stopped(emit, cancel):
                    return
                prepared = _prepare(call, workspace, read_full)
                if prepared.remember:
                    read_full[prepared.remember[0]] = prepared.remember[1]
                failed = prepared.failed
                result = prepared.result
                wrote = False
                if prepared.change is not None:
                    result, failed, wrote = self._decide(
                        prepared, workspace, cancel, emit, approve
                    )
                    if self._closed:
                        return
                if not self._emit(emit, cancel, StepEvent(prepared.label, failed)):
                    return
                steps.append(f"assistant: TOOL {call.kind} {call.arg}\nTool result:\n{result}")
                done_steps += 1
                if wrote:
                    # A later step in this batch must not run: a change ended it.
                    break
            if done_steps >= MAX_STEPS:
                self._fail(emit, _steps_error())
                return

    def _image(
        self,
        thread: Thread,
        cancel: Cancel,
        emit: Callable[[TurnEvent], None],
    ) -> bool:
        """True when this turn asked for a picture and the chat was kept open.

        A backend with no picture methods is left to ordinary chat.
        """
        latest = ""
        for message in thread.messages:
            if message.role == "you":
                latest = message.text
        prompt = picture_prompt(latest)
        if prompt is None:
            return False
        start = getattr(self.backend, "start_image", None)
        poll = getattr(self.backend, "poll_image", None)
        if not callable(start) or not callable(poll):
            return False
        if not self._emit(emit, cancel, StatusEvent(GENERATING)):
            return True
        try:
            job_id = start(prompt, image_messages(thread), cancel)
        except BrainError as error:
            self._image_line(emit, _image_problem(error))
            return True
        if not isinstance(job_id, str) or not job_id.strip():
            self._image_line(emit, FAILED)
            return True
        begun = time.monotonic()
        while not self._closed:
            if self._stopped(emit, cancel):
                return True
            try:
                view = poll(job_id.strip(), cancel)
            except BrainError as error:
                self._image_line(emit, _image_problem(error))
                return True
            if not isinstance(view, ImageView):
                self._image_line(emit, FAILED)
                return True
            if view.state == "generating":
                if time.monotonic() - begun >= self._slow_after:
                    self._image_line(emit, SLOW)
                    return True
                self._sleep(self._poll_every)
                continue
            if view.state == "ready":
                self._image_line(emit, ready_line(view))
                return True
            if view.state == "slow":
                self._image_line(emit, SLOW)
                return True
            self._image_line(emit, failed_line(view))
            return True
        return True

    def _open_saved(self, thread: Thread, emit: Callable[[TurnEvent], None]) -> bool:
        """True when this turn asked to open the file already saved in the chat."""
        latest = ""
        for message in thread.messages:
            if message.role == "you":
                latest = message.text
        if not open_ask(latest):
            return False
        self._image_line(emit, open_line(thread))
        return True

    def _image_line(self, emit: Callable[[TurnEvent], None], text: str) -> None:
        """Finish in the same thread. A picture problem is not a closed chat."""
        shown = text.strip() or FAILED
        self._done(emit, Reply(shown))

    def _decide(
        self,
        prepared: _Prepared,
        workspace: Workspace | None,
        cancel: Cancel,
        emit: Callable[[TurnEvent], None],
        approve: Callable[[Change], Answer],
    ) -> tuple[str, bool, bool]:
        change = prepared.change
        if change is None or self._stopped(emit, cancel):
            return prepared.result, True, False
        answer: Answer = "yes" if self._auto else approve(change)
        if answer == "always":
            self._auto = True
            answer = "yes"
        if self._stopped(emit, cancel):
            return prepared.result, True, False
        if answer != "yes":
            key = (change.path, change.old, change.new)
            second = key in self._refused
            self._refused.add(key)
            if not self._emit(emit, cancel, ChangeEvent(change, False)):
                return prepared.result, True, False
            if second:
                self._fail(
                    emit,
                    BrainError(
                        "refused",
                        f"Brain still wants to change {clean(change.path)[:80]}, and that was not allowed.",
                        "Allow that change, or ask for something else.",
                    ),
                )
            return (
                _REFUSED + change.path + " was not written. Do not try it again. Say in words what you would change.",
                True,
                False,
            )
        if workspace is None or self._closed or cancel.cancelled:
            self._fail(emit, BrainError("refused", "Stopped."))
            return prepared.result, True, False
        try:
            workspace.apply(change)
        except BrainError as error:
            if not self._emit(emit, cancel, ChangeEvent(change, False)):
                return error.message, True, False
            return error.message, True, False
        if not self._emit(emit, cancel, ChangeEvent(change, True)):
            return prepared.result, False, True
        return prepared.result, False, True

    def _take(self, emit: Callable[[TurnEvent], None], cancel: Cancel, event: TurnEvent) -> bool:
        if isinstance(event, ResetEvent):
            self._shown.clear()
        elif isinstance(event, TextEvent):
            self._shown.append(event.text)
        return self._emit(emit, cancel, event)

    def _emit(self, emit: Callable[[TurnEvent], None], cancel: Cancel, event: TurnEvent) -> bool:
        if self._closed:
            return False
        emit(event)
        if cancel.cancelled:
            self._fail(emit, BrainError("refused", "Stopped."))
            return False
        return True

    def _fail(self, emit: Callable[[TurnEvent], None], error: BrainError) -> None:
        if self._closed:
            return
        self._closed = True
        emit(FailedEvent(error))

    def _done(self, emit: Callable[[TurnEvent], None], reply: Reply) -> None:
        if self._closed:
            return
        self._closed = True
        emit(DoneEvent(reply))

    def _stopped(self, emit: Callable[[TurnEvent], None], cancel: Cancel) -> bool:
        if self._closed:
            return True
        if cancel.cancelled:
            self._fail(emit, BrainError("refused", "Stopped."))
            return True
        return False


def parse_calls(reply: str) -> list[_Call]:
    """Tool calls in one reply, in order. The first change ends the batch."""
    lines = reply.splitlines()
    calls: list[_Call] = []
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if stripped.startswith("```"):
            inner = stripped.strip("`").strip()
            if not inner.startswith("TOOL"):
                index += 1
                continue
            stripped = inner
        parts = stripped.split(None, 2)
        if len(parts) < 2 or parts[0] != "TOOL" or parts[1] not in _KINDS:
            index += 1
            continue
        kind = parts[1]
        arg = parts[2].strip() if len(parts) == 3 else ""
        index += 1
        body = ""
        if kind in _CHANGES:
            body, index = _take_body(lines, index)
            calls.append(_Call(kind, arg, body))
            break
        calls.append(_Call(kind, arg, ""))
    return calls


def _take_body(lines: list[str], index: int) -> tuple[str, int]:
    body: list[str] = []
    while index < len(lines):
        line = lines[index]
        if not body and line.strip().startswith("TOOL ") and _FILE not in line and _OLD not in line:
            break
        body.append(line)
        index += 1
        if _END in line:
            break
    return "\n".join(body), index


def _prepare(call: _Call, workspace: Workspace | None, read_full: dict[str, str]) -> _Prepared:
    label = _label(call.kind, call.arg)
    if call.kind in _DENY:
        return _Prepared(label, True, "That tool is denied.")
    if workspace is None:
        return _Prepared(label, True, "No folder is open, so that step did not run.")
    if call.kind == "list":
        return _list(call, workspace, label)
    if call.kind == "search":
        return _search(call, workspace, label)
    if call.kind == "read":
        return _read(call, workspace, label)
    return _change(call, workspace, read_full, label)


def _list(call: _Call, workspace: Workspace, label: str) -> _Prepared:
    raw = call.arg or "."
    if workspace.resolve(raw) is None:
        return _Prepared(label, True, "That path is outside the folder or hidden.")
    try:
        names = workspace.files()
    except BrainError as error:
        return _Prepared(label, True, error.message)
    return _Prepared(label, False, _children(names, raw) or "Empty.")


def _children(names: list[str], raw: str) -> str:
    prefix = "" if raw.strip() in ("", ".") else _norm(raw).strip("/") + "/"
    kids: dict[str, bool] = {}
    for rel in names:
        if prefix and not rel.startswith(prefix):
            continue
        rest = rel[len(prefix):]
        if not rest:
            continue
        name, _, deeper = rest.partition("/")
        kids[name] = kids.get(name, False) or bool(deeper)
    return "\n".join(f"{name}/" if folder else name for name, folder in sorted(kids.items()))


def _search(call: _Call, workspace: Workspace, label: str) -> _Prepared:
    word = call.arg.strip()
    if not word:
        return _Prepared(label, True, "Nothing to search for.")
    hits: list[str] = []
    try:
        names = workspace.files()
    except BrainError as error:
        return _Prepared(label, True, error.message)
    for rel in names:
        if rel.endswith("/"):
            continue
        try:
            text = workspace.read(rel)
        except BrainError:
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            if word.lower() in line.lower():
                hits.append(f"{rel}:{number}:{line.strip()[:200]}")
                if len(hits) >= 20:
                    return _Prepared(label, False, "\n".join(hits))
    return _Prepared(label, False, "\n".join(hits) or "No matches.")


def _read(call: _Call, workspace: Workspace, label: str) -> _Prepared:
    path, start, end = _split_range(call.arg)
    if not path:
        return _Prepared(label, True, "No file to read.")
    if workspace.resolve(path) is None:
        return _Prepared(label, True, "That path is outside the folder or hidden.")
    try:
        text = workspace.read(path)
    except BrainError as error:
        return _Prepared(label, True, error.message)
    if start is None:
        return _Prepared(label, False, text, remember=(_norm(path), text))
    lines = text.splitlines()
    lo, hi = (start, end or start) if start <= (end or start) else (end or start, start)
    chunk = "\n".join(lines[max(0, lo - 1) : hi])
    return _Prepared(label, False, chunk or "Those lines are not in the file.")


def _change(call: _Call, workspace: Workspace, read_full: dict[str, str], label: str) -> _Prepared:
    path = _norm(call.arg)
    if not path or path == ".":
        return _Prepared(label, True, "No file to write.")
    if workspace.resolve(path) is None:
        return _Prepared(label, True, "That path is outside the folder or hidden.")
    if call.kind == "replace":
        return _replace(call, workspace, path, label)
    body = _file_body(call.body)
    if body is None:
        return _Prepared(label, True, "The reply had no file.")
    target = workspace.resolve(path)
    exists = target is not None and target.exists()
    if exists and path not in read_full:
        return _Prepared(
            label,
            True,
            f"Read the whole of {path} before writing it. It was not changed.",
        )
    old = read_full.get(path) if exists else None
    change = Change(path, old, body)
    return _Prepared(label, False, f"Wrote {path}", change=change)


def _replace(call: _Call, workspace: Workspace, path: str, label: str) -> _Prepared:
    old = _between(call.body, _OLD, _NEW)
    new = _between(call.body, _NEW, _END)
    if old is None or new is None:
        return _Prepared(label, True, "The reply had no old and new text.")
    if old == "":
        return _Prepared(label, True, "Found 0 matches, so nothing was changed.")
    try:
        text = workspace.read(path)
    except BrainError as error:
        return _Prepared(label, True, error.message)
    count = text.count(old)
    if count != 1:
        return _Prepared(
            label,
            True,
            f"Found {count} matches, so nothing was changed.\nClosest:\n{_closest(text, old)}",
        )
    change = Change(path, text, text.replace(old, new, 1))
    return _Prepared(label, False, f"Replaced once in {path}", change=change)


def _file_body(body: str) -> str | None:
    text = _between(body, _FILE, _END)
    if text is None or text == "":
        return None
    return text


def _between(body: str, start: str, end: str) -> str | None:
    at = body.find(start)
    if at < 0:
        return None
    stop = body.find(end, at + len(start))
    if stop < 0:
        return None
    text = body[at + len(start) : stop]
    if text.startswith("\n"):
        text = text[1:]
    return text


def _closest(text: str, old: str) -> str:
    import difflib

    lines = text.splitlines() or [""]
    needle = (old.splitlines() or [""])[0][:200]
    ranked = sorted(lines, key=lambda line: difflib.SequenceMatcher(None, needle, line).ratio(), reverse=True)
    return "\n".join(ranked[:3])


def _split_range(raw: str) -> tuple[str, int | None, int | None]:
    match = _RANGE.match(raw.strip())
    if not match:
        return _norm(raw), None, None
    return _norm(match.group(1)), int(match.group(2)), int(match.group(3))


def _norm(raw: str) -> str:
    text = raw.strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text


def _label(kind: str, arg: str) -> str:
    label = clean(f"{kind} {arg}".strip()).split("\n", 1)[0]
    return label[:80] if label else kind


def _steps_error() -> BrainError:
    return BrainError(
        "steps",
        f"Brain used {MAX_STEPS} steps without an answer.",
        "Try a narrower question.",
    )


def _redact(text: str) -> str:
    return _KEY.sub("", text)


def _image_problem(error: BrainError) -> str:
    if error.code == "refused" and error.message == "Stopped.":
        return error.message
    if error.code == "timeout":
        return SLOW
    return FAILED


def _redact_error(error: BrainError) -> BrainError:
    message, hint = _redact(error.message), _redact(error.hint)
    if message == error.message and hint == error.hint:
        return error
    return BrainError(error.code, message, hint, retry=error.retry)


class _Redactor:
    """Drop a device key even when it is split across pieces."""

    def __init__(self) -> None:
        self.raw = ""
        self.sent = 0

    def feed(self, piece: str, final: bool = False) -> str:
        self.raw += piece
        red = _redact(self.raw)
        usable = red if final else red[: len(red) - _key_hold(red)]
        if len(usable) < self.sent:
            self.sent = len(usable)
            return ""
        new, self.sent = usable[self.sent :], len(usable)
        return new


def _key_hold(text: str) -> int:
    """How many trailing characters could still grow into a device key."""
    window = text[-(5 + 42) :] if len(text) > 5 + 42 else text
    for start in range(len(window)):
        if _key_prefix(window[start:]):
            return len(window) - start
    return 0


def _key_prefix(text: str) -> bool:
    if not text or len(text) > 5 + 42:
        return False
    if len(text) <= 5:
        return "dcli_".startswith(text)
    if not text.startswith("dcli_"):
        return False
    rest = text[5:]
    return len(rest) < 43 and re.fullmatch(r"[A-Za-z0-9_-]+", rest) is not None


class _Gate:
    """Turn stream pieces into events, holding back anything that might be a tool."""

    def __init__(self) -> None:
        self._red = _Redactor()
        self.buf = ""
        self.in_body = False
        self.talked = False
        self.reset = False
        self.hide = False
        self.after_tool = False
        self.fence: str | None = None

    def feed(self, piece: str) -> list[TurnEvent]:
        self.buf += self._red.feed(piece)
        return self._drain(False)

    def finish(self) -> list[TurnEvent]:
        self.buf += self._red.feed("", final=True)
        return self._drain(True)

    def _drain(self, final: bool) -> list[TurnEvent]:
        out: list[TurnEvent] = []
        while self.buf:
            if self.in_body:
                at = self.buf.find(_END)
                if at < 0:
                    if final:
                        self.buf = ""
                    else:
                        self.buf = self.buf[-_partial(self.buf, _END) :]
                    break
                self.buf = self.buf[at + len(_END) :]
                self.in_body = False
                continue
            new_line = self.buf.find("\n")
            if new_line < 0:
                if final:
                    out.extend(self._line(self.buf))
                    self.buf = ""
                else:
                    out.extend(self._partial_line())
                break
            line, self.buf = self.buf[: new_line + 1], self.buf[new_line + 1 :]
            out.extend(self._line(line))
        if final and self.fence is not None:
            out.extend(self._text(self.fence))
            self.fence = None
        return out

    def _partial_line(self) -> list[TurnEvent]:
        if _starts_risky(self.buf):
            return []
        cut = _hidden_from(self.buf)
        if cut is None:
            text, self.buf = self.buf, ""
            return self._text(text)
        if cut == 0:
            return []
        text, self.buf = self.buf[:cut], self.buf[cut:]
        return self._text(text)

    def _line(self, line: str) -> list[TurnEvent]:
        # A tool wins over a fence on the same line, so ```TOOL read x``` still runs.
        if _is_tool(line):
            self.fence = None
            self.after_tool = True
            self.hide = True
            return self._reset_if_talk()
        if _FILE in line or _OLD in line or _starts_body(line):
            self.fence = None
            self.after_tool = True
            self.hide = True
            self.in_body = _END not in line
            return self._reset_if_talk()
        if _is_fence(line):
            if self.after_tool or self.hide:
                self.after_tool = False
                return []
            events: list[TurnEvent] = []
            if self.fence is not None:
                events.extend(self._text(self.fence))
            self.fence = line
            return events
        self.after_tool = False
        events = []
        if self.fence is not None:
            events.extend(self._text(self.fence))
            self.fence = None
        events.extend(self._text(line))
        return events

    def _reset_if_talk(self) -> list[TurnEvent]:
        if self.talked and not self.reset:
            self.reset = True
            self.talked = False
            return [ResetEvent()]
        return []

    def _text(self, text: str) -> list[TurnEvent]:
        # Once a tool has started, the rest of this reply is for Brain, not the person.
        if self.hide or not text:
            return []
        self.talked = True
        return [TextEvent(text)]


def _starts_risky(line: str) -> bool:
    body = line.lstrip()
    if body == "":
        return True
    for head in _HEADS:
        if head.startswith(body) or body.startswith(head):
            return True
    return False


def _hidden_from(line: str) -> int | None:
    """Where a tool, a marker or a fence starts later in an otherwise safe line."""
    found: int | None = None
    for head in _HEADS:
        at = line.find(head)
        if at > 0:
            found = at if found is None else min(found, at)
    for index in range(1, len(line)):
        tail = line[index:]
        for head in _HEADS:
            if head.startswith(tail) and tail != head:
                found = index if found is None else min(found, index)
                break
    return found


def _is_fence(line: str) -> bool:
    return line.strip().startswith("```")


def _is_tool(line: str) -> bool:
    stripped = line.strip()
    if stripped.startswith("```"):
        stripped = stripped.strip("`").strip()
    parts = stripped.split(None, 2)
    return len(parts) >= 2 and parts[0] == "TOOL" and parts[1] in _KINDS


def _starts_body(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith(_FILE) or stripped.startswith(_OLD)


def _partial(text: str, marker: str) -> int:
    for size in range(len(marker) - 1, 0, -1):
        if text.endswith(marker[:size]):
            return size
    return 0
