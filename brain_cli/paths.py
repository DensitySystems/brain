"""Where Brain keeps its own files.

BRAIN_HOME wins. An old ~/.config/brain is kept on every system, including a
Mac, so an existing sign-in is not abandoned. Otherwise the system's own place.
"""

from __future__ import annotations

import os
import platform
from collections.abc import Mapping
from pathlib import Path

_PLACES = {
    "config": "config.toml",
    "device": "cli-device.json",
    "logs": "logs",
    "seeds": "seeds",
    "history": "history",
    "drafts": "drafts",
    "journal": "journal",
    "reports": "reports",
}


def app_home(
    env: Mapping[str, str] | None = None,
    *,
    system: str | None = None,
    home: Path | None = None,
) -> Path:
    """The folder for settings, threads and the sign-in."""
    environ = os.environ if env is None else env
    folder = Path.home() if home is None else home
    system_name = platform.system() if system is None else system
    chosen = environ.get("BRAIN_HOME", "").strip()
    if chosen:
        return _expand(chosen, folder)
    legacy = folder / ".config" / "brain"
    if legacy.is_dir():
        return legacy
    if system_name == "Windows":
        appdata = environ.get("APPDATA", "").strip()
        base = _expand(appdata, folder) if appdata else folder / "AppData" / "Roaming"
        return base / "brain"
    if system_name == "Darwin":
        return folder / "Library" / "Application Support" / "brain"
    xdg = environ.get("XDG_CONFIG_HOME", "").strip()
    base = _expand(xdg, folder) if xdg else folder / ".config"
    return base / "brain"


def config_file(home: Path) -> Path:
    """The person's settings file. Comments in it are kept."""
    return home / "config.toml"


def project_file(folder: Path) -> Path:
    """The open folder's own settings. It may not widen what Brain can do."""
    return folder / ".brain.toml"


def place(home: Path, name: str) -> Path:
    """A named path inside the app home. `name` is one of the on-disk names."""
    try:
        leaf = _PLACES[name]
    except KeyError:
        raise KeyError(name) from None
    return home / leaf


def _expand(raw: str, home: Path) -> Path:
    """Expand ~ against the home we were given, not the account running the tests."""
    if raw == "~":
        return home
    if raw.startswith("~/") or raw.startswith("~\\"):
        return home / raw[2:]
    return Path(raw).expanduser()
