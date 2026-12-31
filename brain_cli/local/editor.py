"""Open a draft in the person's editor. A failed editor leaves the draft as it was."""

from __future__ import annotations

import os
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path

from . import _place


def edit(text: str, *, env: Mapping[str, str] | None = None) -> str:
    """Return the edited text. The same text comes back when the editor fails or is missing."""
    env_map = dict(os.environ if env is None else env)
    command = program(env_map)
    directory = env_map.get("TMPDIR")
    if not directory or not Path(directory).is_dir():
        directory = None
    fd, name = tempfile.mkstemp(prefix="brain-", suffix=".md", dir=directory)
    try:
        try:
            os.chmod(name, 0o600)
        except OSError:
            pass
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        try:
            done = subprocess.run(
                _place.argv_for([*command, name]), env=env_map, check=False,
            )
        except (OSError, ValueError):
            return text
        if done.returncode != 0:
            return text
        try:
            return Path(name).read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return text
    finally:
        try:
            os.unlink(name)
        except OSError:
            pass


def program(env: Mapping[str, str]) -> list[str]:
    """VISUAL, else EDITOR, else nano, vi, or notepad. The file name is added by edit."""
    for key in ("VISUAL", "EDITOR"):
        raw = (env.get(key) or "").strip()
        if raw:
            parts = _place.split_command(raw)
            if parts:
                return parts
    path = env.get("PATH", os.defpath)
    if os.name == "nt":
        return ["notepad"]
    for name in ("nano", "vi"):
        found = _place.which(name, path)
        if found:
            return [found]
    return ["vi"]
