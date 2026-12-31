#!/usr/bin/env python3
"""Build one archive that Python can run. Two builds of one tree match byte for byte."""

from __future__ import annotations

import argparse
import io
import os
import re
import sys
import zipfile
from pathlib import Path

# Fixed so the archive does not depend on the clock or the machine.
ZIP_TIME = (1980, 1, 1, 0, 0, 0)
SHEBANG = b"#!/usr/bin/env python3\n"
ROOT_MAIN = '''"""Start the installed archive."""
import sys

from brain_cli.commands.update import main

raise SystemExit(main(sys.argv[1:]))
'''


def version_text(root: Path) -> str:
    """The version lives in brain_cli/__init__.py and nowhere else."""
    text = (root / "brain_cli" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'(?m)^__version__ = "([^"]+)"\s*$', text)
    if not match:
        raise SystemExit("The version is not in brain_cli/__init__.py.")
    return match.group(1)


def _text(path: Path) -> bytes:
    return path.read_bytes().replace(b"\r\n", b"\n")


def collect(root: Path) -> dict[str, bytes]:
    version_text(root)
    files: dict[str, bytes] = {}
    package = root / "brain_cli"
    for path in sorted(package.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        files[path.relative_to(root).as_posix()] = _text(path)
    legacy = root / "brain"
    if not legacy.is_file():
        raise SystemExit("The brain program was not found next to brain_cli.")
    files.setdefault("brain_cli/legacy_brain.py", _text(legacy))
    files["__main__.py"] = ROOT_MAIN.encode("utf-8")
    return files


def _add(archive: zipfile.ZipFile, name: str, data: bytes) -> None:
    info = zipfile.ZipInfo(filename=name, date_time=ZIP_TIME)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3
    info.create_version = 20
    info.extract_version = 20
    info.flag_bits = 0x800
    info.external_attr = (0o644 & 0xFFFF) << 16
    info.extra = b""
    archive.writestr(info, data)


def build(root: Path) -> bytes:
    if sys.version_info < (3, 11):
        raise SystemExit("Python 3.11 or newer is required.")
    files = collect(root)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in sorted(files):
            _add(archive, name, files[name])
    return SHEBANG + buf.getvalue()


def write_output(path: Path, blob: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".new")
    tmp.write_bytes(blob)
    try:
        os.chmod(tmp, 0o755)
    except OSError:
        pass
    os.replace(tmp, path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="build.py", description="Build the brain archive.")
    parser.add_argument("-o", "--output", required=True)
    parser.add_argument("--root", default="")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parents[1]
    write_output(Path(args.output), build(root))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
