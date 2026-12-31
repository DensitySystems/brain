"""Install a published archive over this one, or put the previous copy back.

Nothing here runs unless the person asks. Startup never looks for a release.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import inspect
import json
import os
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, cast

from brain_cli.contracts import OK, STOPPED, BrainError, Command, Context, Settings, Store

DEFAULT_RELEASE = "https://api.github.com/repos/DensitySystems/brain/releases/latest"
MAX_BYTES = 20 * 1024 * 1024
OFFLINE = "Could not reach the release. Check your connection. Nothing was changed."
BAD_SUM = "The download's checksum does not match. Nothing was changed."
CUT_SHORT = "The download stopped early. Nothing was changed."
TOO_BIG = "The download is too large. Nothing was changed."
BAD_INDEX = "The release index was not readable. Nothing was changed."
NO_ARCHIVE = "The release has no archive. Nothing was changed."
NO_SUM = "The release has no checksum. Nothing was changed."
BAD_VERSION = "The release version could not be read. Nothing was changed."
BAD_URL = "The release address is not one this will use. Nothing was changed."
REDIRECT = "The release moved to a place this will not follow. Nothing was changed."


class InstallError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class UpdateResult:
    def __init__(self, version: str, notes: str, changed: bool) -> None:
        self.version = version
        self.notes = notes
        self.changed = changed


def which_tool(prefix: str, argv0: str) -> str:
    """pipx and uv own their copies. Replacing the file would only be undone."""
    blob = prefix.replace("\\", "/").lower() + "\n" + argv0.replace("\\", "/").lower()
    if "/pipx/" in blob:
        return "pipx"
    if "/uv/tools/" in blob:
        return "uv"
    return ""


def tool_sentence(kind: str, action: str) -> str:
    if kind == "pipx" and action == "update":
        return "This copy was installed with pipx. Run pipx upgrade brain."
    if kind == "uv" and action == "update":
        return "This copy was installed with uv. Run uv tool upgrade brain."
    if kind == "pipx":
        return "This copy was installed with pipx. Run pipx uninstall brain."
    if kind == "uv":
        return "This copy was installed with uv. Run uv tool uninstall brain."
    return ""


def app_home() -> Path:
    raw = os.environ.get("BRAIN_HOME", "").strip()
    if raw:
        return Path(raw).expanduser()
    home = Path.home()
    legacy = home / ".config" / "brain"
    if legacy.exists():
        return legacy
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA", "").strip()
        return Path(appdata) / "brain" if appdata else home / "AppData" / "Roaming" / "brain"
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "brain"
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if xdg:
        return Path(xdg).expanduser() / "brain"
    return legacy


def _allowed(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == "https":
        return True
    host = parsed.hostname or ""
    return parsed.scheme == "http" and host in {"127.0.0.1", "localhost", "::1"}


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        if not _allowed(newurl):
            raise InstallError(REDIRECT)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(_Redirects)


def fetch_bytes(url: str, downloader: urllib.request.OpenerDirector | None = None, timeout: float = 30.0) -> bytes:
    if not _allowed(url):
        raise InstallError(BAD_URL)
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Density-Brain-CLI", "Accept": "application/octet-stream"},
    )
    handle = downloader or opener()
    try:
        with handle.open(request, timeout=timeout) as response:
            promised = response.headers.get("Content-Length")
            need = int(promised) if promised and promised.isdigit() else None
            if need is not None and need > MAX_BYTES:
                raise InstallError(TOO_BIG)
            chunks: list[bytes] = []
            total = 0
            while True:
                block = response.read(64 * 1024)
                if not block:
                    break
                total += len(block)
                if total > MAX_BYTES:
                    raise InstallError(TOO_BIG)
                chunks.append(block)
            data = b"".join(chunks)
            if need is not None and len(data) != need:
                raise InstallError(CUT_SHORT)
            return data
    except InstallError:
        raise
    except http.client.IncompleteRead as exc:
        raise InstallError(CUT_SHORT) from exc
    except urllib.error.HTTPError as exc:
        raise InstallError(OFFLINE) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise InstallError(OFFLINE) from exc


def _checksum(text: str, name: str) -> str:
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[-1].lstrip("*") == name and len(parts[0]) == 64:
            return parts[0].lower()
    raise InstallError(NO_SUM)


def _version_tuple(text: str) -> tuple[int, ...]:
    raw = text.strip()
    if raw[:1] in {"v", "V"}:
        raw = raw[1:]
    if not raw:
        raise InstallError(BAD_VERSION)
    numbers: list[int] = []
    for part in raw.split("."):
        if not part.isdigit():
            raise InstallError(BAD_VERSION)
        numbers.append(int(part))
    return tuple(numbers)


def _version_name(text: str) -> str:
    raw = text.strip()
    if raw[:1] in {"v", "V"}:
        raw = raw[1:]
    _version_tuple(raw)
    return raw


def load_index(source: str, downloader: urllib.request.OpenerDirector | None = None) -> dict[str, Any]:
    try:
        raw = fetch_bytes(source, downloader)
        data = json.loads(raw.decode("utf-8"))
    except InstallError:
        raise
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise InstallError(BAD_INDEX) from exc
    if not isinstance(data, dict):
        raise InstallError(BAD_INDEX)
    return data


def _asset(index: dict[str, Any], name: str) -> str:
    assets = index.get("assets")
    if not isinstance(assets, list):
        raise InstallError(NO_ARCHIVE)
    for item in assets:
        if isinstance(item, dict) and item.get("name") == name:
            url = item.get("browser_download_url")
            if isinstance(url, str) and url:
                return url
    raise InstallError(NO_ARCHIVE if name == "brain" else NO_SUM)


def place(dest: Path, data: bytes) -> None:
    """Write data onto dest. The old file stays until the new bytes are in place."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    incoming = dest.with_name(dest.name + ".new")
    incoming.write_bytes(data)
    try:
        os.chmod(incoming, 0o755)
    except OSError:
        pass
    os.replace(incoming, dest)


def replace_archive(archive: Path, data: bytes) -> None:
    """Swap in a new archive and keep the old bytes for rollback.

    Windows will not replace a file that this process still has open, so the
    current name is moved aside before the new file takes it.
    """
    folder = archive.parent
    folder.mkdir(parents=True, exist_ok=True)
    incoming = folder / (archive.name + ".new")
    previous = folder / (archive.name + ".previous")
    incoming.write_bytes(data)
    try:
        os.chmod(incoming, 0o755)
    except OSError:
        pass
    moved = False
    try:
        if archive.exists() or archive.is_symlink():
            if previous.exists() or previous.is_symlink():
                previous.unlink()
            archive.rename(previous)
            moved = True
            try:
                os.chmod(previous, 0o755)
            except OSError:
                pass
        os.replace(incoming, archive)
    except OSError:
        incoming.unlink(missing_ok=True)
        if moved and not archive.exists() and previous.exists():
            previous.rename(archive)
        raise
    try:
        os.chmod(archive, 0o755)
    except OSError:
        pass


def current_version() -> str:
    from brain_cli import __version__

    return str(__version__)


def apply_update(
    archive: Path,
    source: str,
    downloader: urllib.request.OpenerDirector | None = None,
) -> UpdateResult:
    index = load_index(source, downloader)
    tag = index.get("tag_name")
    if not isinstance(tag, str):
        raise InstallError(BAD_VERSION)
    remote = _version_tuple(tag)
    local = _version_tuple(current_version())
    if remote <= local:
        return UpdateResult(current_version(), "", False)
    blob = fetch_bytes(_asset(index, "brain"), downloader)
    sums = fetch_bytes(_asset(index, "SHA256SUMS"), downloader).decode("utf-8", "replace")
    if hashlib.sha256(blob).hexdigest() != _checksum(sums, "brain"):
        raise InstallError(BAD_SUM)
    replace_archive(archive, blob)
    notes = index.get("body")
    return UpdateResult(_version_name(tag), notes.strip() if isinstance(notes, str) else "", True)


def rollback(archive: Path) -> None:
    previous = archive.with_name(archive.name + ".previous")
    if not previous.is_file():
        raise InstallError("There is no previous copy to put back.")
    current = archive.read_bytes() if archive.is_file() else b""
    old = previous.read_bytes()
    # Swap, so a second rollback returns to the copy that was just replaced.
    place(previous, current)
    try:
        place(archive, old)
    except OSError:
        place(previous, old)
        raise


def installed_archive(argv0: str) -> Path | None:
    path = Path(argv0)
    if path.name.lower() == "brain.cmd":
        return path.with_name("brain")
    if not path.is_file():
        return None
    name = path.name.lower()
    if name in {"brain", "brain.exe"} or zipfile.is_zipfile(path):
        return path
    return None


def remove_install(archive: Path) -> None:
    folder = archive.parent
    names = {
        archive.name,
        "brain",
        "brain.cmd",
        "brain.exe",
        "brain.previous",
        "brain.new",
        archive.name + ".previous",
        archive.name + ".new",
    }
    for name in names:
        path = folder / name
        try:
            if path.is_file() or path.is_symlink():
                path.unlink()
        except OSError:
            pass
    try:
        folder.rmdir()
    except OSError:
        pass


def forget_home(home: Path) -> None:
    resolved = home.expanduser().resolve()
    # Never a person's whole home, and never the root of a disk.
    if resolved == Path.home().resolve() or resolved.parent == resolved:
        raise InstallError("The app home is not a folder this can remove. Nothing was changed.")
    if not resolved.exists():
        return
    if not resolved.is_dir():
        raise InstallError("The app home is not a folder this can remove. Nothing was changed.")
    shutil.rmtree(resolved)


class StdConsole:
    def __init__(self) -> None:
        self.tty = sys.stdout.isatty()
        self.err_tty = sys.stderr.isatty()
        self.in_tty = sys.stdin.isatty()
        self.width = 80

    def out(self, text: str, end: str = "\n") -> None:
        sys.stdout.write(text + end)
        sys.stdout.flush()

    def err(self, text: str) -> None:
        sys.stderr.write(f"brain: {text}\n")
        sys.stderr.flush()

    def json(self, value: Any) -> None:
        self.out(json.dumps(value, ensure_ascii=False))

    def status(self, text: str) -> None:
        return None

    def confirm(self, question: str) -> bool:
        if not self.in_tty:
            raise BrainError("usage", "Nobody is here to answer.", "Pass --forget, or run it again at a terminal.")
        self.out(question + " [y/N] ", end="")
        answer = sys.stdin.readline().strip().lower()
        return answer in {"y", "yes"}


def context_for(console: Any, home: Path) -> Context:
    def no_folder(raw: str) -> Any:
        raise BrainError("usage", "No folder is open.")

    return Context(
        console=console,
        settings=cast(Settings, None),
        store=cast(Store, None),
        auth=cast(Any, None),
        backend=cast(Any, None),
        turns=cast(Any, None),
        open_folder=no_folder,
        home=home,
        cwd=Path.cwd(),
        version=current_version(),
    )


def _source(args: Any) -> str:
    given = (getattr(args, "source", "") or "").strip()
    if given:
        return given
    return os.environ.get("BRAIN_RELEASE_URL", "").strip() or DEFAULT_RELEASE


def run(args: Any, context: Context) -> int:
    kind = which_tool(sys.prefix, sys.argv[0])
    if kind:
        context.console.out(tool_sentence(kind, "update"))
        return OK
    archive = installed_archive(sys.argv[0])
    if archive is None:
        context.console.err("No installed copy was found.")
        return 1
    if getattr(args, "rollback", False):
        try:
            rollback(archive)
        except InstallError as exc:
            context.console.err(exc.message)
            return 1
        context.console.out("Put the previous copy back.")
        return OK
    try:
        result = apply_update(archive, _source(args))
    except InstallError as exc:
        context.console.err(exc.message)
        return 1
    if not result.changed:
        context.console.out("This is already the latest.")
        return OK
    if result.notes:
        context.console.out(result.notes)
    context.console.out(f"Updated to {result.version}. The previous copy is kept for brain update --rollback.")
    return OK


def add_args(parser: Any) -> None:
    parser.add_argument("--rollback", action="store_true", help="put the previous copy back")
    parser.add_argument("--source", default="", help="release index to read instead of the public one")


COMMAND = Command(
    name="update",
    help="install the latest release, or put the previous copy back",
    run=run,
    add_args=add_args,
    order=80,
    examples=("brain update", "brain update --rollback"),
)


def _invoke(command: Command, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog=f"brain {command.name}")
    command.add_args(parser)
    try:
        parsed = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        return 2 if code is None else int(code)
    return int(command.run(parsed, context_for(StdConsole(), app_home())))


def delegate_cli(argv: list[str]) -> int | None:
    import importlib

    try:
        cli = importlib.import_module("brain_cli.cli")
    except ModuleNotFoundError as exc:
        if exc.name in {"brain_cli.cli", "brain_cli"}:
            return None
        raise
    main = getattr(cli, "main", None)
    if not callable(main):
        return None
    try:
        parameters = [
            item
            for item in inspect.signature(main).parameters.values()
            if item.default is inspect.Parameter.empty
            and item.kind in {inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD}
        ]
    except (TypeError, ValueError):
        parameters = []
    result = main(argv) if parameters else main()
    return OK if result is None else int(result)


def legacy_source() -> str | None:
    try:
        from importlib.resources import files

        packed = files("brain_cli").joinpath("legacy_brain.py")
        if packed.is_file():
            return packed.read_text(encoding="utf-8")
    except (FileNotFoundError, OSError, TypeError, ModuleNotFoundError):
        pass
    root = Path(__file__).resolve().parents[2] / "brain"
    if root.is_file():
        return root.read_text(encoding="utf-8")
    return None


def run_legacy(argv: list[str]) -> int:
    source = legacy_source()
    if source is None:
        sys.stderr.write("brain: This copy has no commands yet.\n")
        return 1
    old = sys.argv
    sys.argv = ["brain", *argv]
    try:
        exec(compile(source, "brain", "exec"), {"__name__": "__main__", "__file__": "brain"})  # noqa: S102
    except SystemExit as exc:
        code = exc.code
        if code is None or code == OK:
            return OK
        if isinstance(code, int):
            return code
        return 1
    except Exception:
        sys.stderr.write("brain: Something went wrong running that command.\n")
        return 1
    finally:
        sys.argv = old
    return OK


def _dispatch(args: list[str]) -> int:
    if args == ["--version"]:
        sys.stdout.write(f"brain {current_version()}\n")
        return OK
    delegated = delegate_cli(args)
    if delegated is not None:
        return delegated
    if args[:1] == ["update"]:
        return _invoke(COMMAND, args[1:])
    if args[:1] == ["uninstall"]:
        from brain_cli.commands.uninstall import COMMAND as uninstall

        return _invoke(uninstall, args[1:])
    return run_legacy(args)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        return _dispatch(args)
    except KeyboardInterrupt:
        sys.stderr.write("\n")
        return STOPPED
    except BrainError as exc:
        hint = f" {exc.hint}" if exc.hint else ""
        sys.stderr.write(f"brain: {exc.message}{hint}\n")
        return exc.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
