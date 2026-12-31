"""TOOL search words. Ignored and hidden files are not searched."""

from __future__ import annotations

from brain_cli.contracts import BrainError, Tool, ToolCall, ToolResult, Workspace


def run(call: ToolCall, workspace: Workspace) -> ToolResult:
    try:
        text = workspace.search_text(call.arg)  # type: ignore[attr-defined]
    except BrainError as error:
        return ToolResult(error.message, failed=True)
    return ToolResult(text)


TOOL = Tool(name="search", usage="TOOL search words", run=run)
