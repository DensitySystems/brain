"""TOOL write path. An existing file is replaced only after it was read whole."""

from __future__ import annotations

from brain_cli.contracts import BrainError, Change, Tool, ToolCall, ToolResult, Workspace

_FILE, _END = "<<<FILE>>>", "<<<END>>>"


def file_body(body: str) -> str | None:
    if _FILE not in body:
        text = body
    else:
        start = body.find(_FILE)
        stop = body.find(_END, start + len(_FILE))
        if stop < 0:
            return None
        text = body[start + len(_FILE) : stop]
        if text.startswith("\n"):
            text = text[1:]
    return text if text != "" else None


def run(call: ToolCall, workspace: Workspace) -> ToolResult:
    body = file_body(call.body)
    if body is None:
        return ToolResult("The reply had no file.", failed=True)
    raw = call.arg.strip()
    try:
        rel = workspace.place(raw, allow_missing=True)  # type: ignore[attr-defined]
    except BrainError as error:
        return ToolResult(error.message, failed=True)
    if not rel:
        return ToolResult("That path is a folder.", failed=True)
    existing = workspace.resolve(raw)
    if existing is None:
        return ToolResult(f"One new file {rel}.", change=Change(rel, None, body))
    if not workspace.saw_whole(rel):  # type: ignore[attr-defined]
        return ToolResult(f"Read {rel} all the way through before replacing it.", failed=True)
    try:
        old = workspace.exact(raw)  # type: ignore[attr-defined]
    except BrainError as error:
        return ToolResult(error.message, failed=True)
    return ToolResult(f"Replacing {rel}.", change=Change(rel, old, body))


TOOL = Tool(name="write", usage="TOOL write path  then <<<FILE>>> ... <<<END>>>", run=run)
