"""TOOL replace path. The old text must match once, or the file is left alone."""

from __future__ import annotations

import difflib

from brain_cli.contracts import BrainError, Change, Tool, ToolCall, ToolResult, Workspace

_OLD, _NEW, _END = "<<<OLD>>>", "<<<NEW>>>", "<<<END>>>"


def _parts(body: str) -> tuple[str, str] | None:
    start = body.find(_OLD)
    if start < 0:
        return None
    mid = body.find(_NEW, start + len(_OLD))
    if mid < 0:
        return None
    stop = body.find(_END, mid + len(_NEW))
    if stop < 0:
        return None
    old, new = body[start + len(_OLD) : mid], body[mid + len(_NEW) : stop]
    if old.startswith("\n"):
        old = old[1:]
    if new.startswith("\n"):
        new = new[1:]
    return old, new


def _where(text: str, old: str) -> list[int]:
    found: list[int] = []
    start = 0
    step = max(1, len(old))
    while True:
        at = text.find(old, start)
        if at < 0:
            return found
        found.append(text.count("\n", 0, at) + 1)
        start = at + step


def _closest(text: str, old: str) -> str:
    target = old.splitlines()[0] if old else old
    scored: list[tuple[float, int, str]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        ratio = difflib.SequenceMatcher(a=target, b=line).ratio()
        if ratio > 0:
            scored.append((ratio, number, line.strip()[:120]))
    scored.sort(key=lambda item: (-item[0], item[1]))
    shown = [f"{number}: {line}" for _ratio, number, line in scored[:3]]
    return "; ".join(shown) if shown else "none"


def run(call: ToolCall, workspace: Workspace) -> ToolResult:
    pair = _parts(call.body)
    if pair is None or pair[0] == "":
        return ToolResult("The reply had no old text, so nothing was changed.", failed=True)
    old, new = pair
    try:
        rel = workspace.place(call.arg.strip())  # type: ignore[attr-defined]
        text = workspace.exact(call.arg.strip())  # type: ignore[attr-defined]
    except BrainError as error:
        return ToolResult(error.message, failed=True)
    count = text.count(old)
    if count != 1:
        if count == 0:
            return ToolResult(
                f"No match in {rel}. Closest lines: {_closest(text, old)}. It was not changed.",
                failed=True,
            )
        lines = ", ".join(str(number) for number in _where(text, old)[:8])
        return ToolResult(f"Found {count} matches in {rel}, at lines {lines}. It was not changed.", failed=True)
    updated = text.replace(old, new, 1)
    change = Change(rel, text, updated)
    return ToolResult(f"One match in {rel}.", change=change)


TOOL = Tool(
    name="replace",
    usage="TOOL replace path  then <<<OLD>>> ... <<<NEW>>> ... <<<END>>>",
    run=run,
)
