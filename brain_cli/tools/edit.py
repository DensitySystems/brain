"""TOOL edit path. The same step as write; 0.3.1 called it edit."""

from __future__ import annotations

from brain_cli.contracts import Tool

from .write import run

TOOL = Tool(name="edit", usage="TOOL edit path  then <<<FILE>>> ... <<<END>>>", run=run)
