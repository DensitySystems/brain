"""TOOL list path. Sizes and folder counts, so a short prompt can still choose."""

from __future__ import annotations

from brain_cli.contracts import BrainError, Tool, ToolCall, ToolResult, Workspace


def run(call: ToolCall, workspace: Workspace) -> ToolResult:
    try:
        text = workspace.list_text(call.arg.strip() or ".")  # type: ignore[attr-defined]
    except BrainError as error:
        return ToolResult(error.message, failed=True)
    return ToolResult(text)


TOOL = Tool(name="list", usage="TOOL list path", run=run)
