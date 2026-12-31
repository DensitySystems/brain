"""TOOL read path, or path#120-240 for a line range."""

from __future__ import annotations

from brain_cli.contracts import BrainError, Tool, ToolCall, ToolResult, Workspace


def split_range(raw: str) -> tuple[str, int | None, int | None]:
    path, mark, span = raw.rpartition("#")
    if not mark or not path:
        return raw, None, None
    if span.isdigit():
        line = int(span)
        return path, line, line
    start, dash, end = span.partition("-")
    if not dash or not start.isdigit() or (end and not end.isdigit()):
        return raw, None, None
    return path, int(start), int(end) if end else None


def run(call: ToolCall, workspace: Workspace) -> ToolResult:
    path, start, end = split_range(call.arg.strip())
    try:
        text, _whole = workspace.read_span(path, start, end)  # type: ignore[attr-defined]
    except BrainError as error:
        return ToolResult(error.message, failed=True)
    return ToolResult(text)


TOOL = Tool(name="read", usage="TOOL read path[#start-end]", run=run)
