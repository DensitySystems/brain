"""Lines for --debug. Addresses, sizes, codes and times.

The prompt, the answer and the key are never written, even when a caller
hands them over by mistake. A person types those, and a log is not the place.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from urllib.parse import urlsplit

# The device key is "dcli_" plus 43 characters. Anything of that shape is a key.
_KEY = re.compile(r"dcli_[A-Za-z0-9_-]{20,}")
_FILE_SUFFIX = re.compile(r"\.(md|txt|py|json|toml|log|jsonl|key)$", re.IGNORECASE)


def scrub(text: str) -> str:
    """Take key-shaped text out of a line we are about to show or store."""
    return _KEY.sub("<key>", text)


def safe_address(address: str) -> str:
    """Scheme and host only. User, query, path and fragment can hold a secret."""
    parts = urlsplit(address)
    host = parts.hostname or ""
    if parts.scheme in {"http", "https"} and host:
        if _KEY.search(host) or _FILE_SUFFIX.search(host):
            return "redacted"
        port = f":{parts.port}" if parts.port else ""
        return scrub(f"{parts.scheme}://{host}{port}")
    token = address.strip()
    if not token or any(ch in token for ch in " /\\\n\t:?#") or _KEY.search(token) or _FILE_SUFFIX.search(token):
        return "local"
    if len(token) > 40:
        return "local"
    return scrub(token)


def log(
    address: str,
    size: int,
    seconds: float,
    code: int | None = None,
    *,
    write: Callable[[str], None] | None = None,
    **_ignored: object,
) -> str:
    """One debug line. Extra keyword arguments are ignored on purpose."""
    try:
        size_i = int(size)
    except (TypeError, ValueError):
        size_i = 0
    try:
        seconds_f = float(seconds)
    except (TypeError, ValueError):
        seconds_f = 0.0
    parts = [f"sent {safe_address(str(address))}", f"size={size_i}"]
    if code is not None:
        try:
            parts.append(f"code={int(code)}")
        except (TypeError, ValueError):
            pass
    parts.append(f"time={seconds_f:.3f}s")
    text = scrub(" ".join(parts))
    if write is not None:
        write(text)
    return text
