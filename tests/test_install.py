"""Install, update, roll back, and remove. No test talks to the public release."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from argparse import Namespace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from install.build import build  # noqa: E402
from brain_cli import __version__  # noqa: E402
from brain_cli.commands import uninstall  # noqa: E402
from brain_cli.commands import update  # noqa: E402
from brain_cli.testing import fake_context  # noqa: E402

NEED_PYTHON = "Python 3.11 or newer is required."
NOTES = "Faster to the first word."
POSIX = sys.platform != "win32"


def _serve(server: ThreadingHTTPServer) -> None:
    try:
        server.serve_forever()
    except OSError:
        return


def bump(version: str) -> str:
    parts = version.split(".")
    parts[-1] = str(int(parts[-1]) + 1)
    return ".".join(parts)


def closed_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        owner = self.server.owner  # type: ignore[attr-defined]
        if path == "/release":
            self._send(self._index(), "application/json", cut=False)
        elif path == "/brain":
            self._send(owner.blob, "application/octet-stream", cut=owner.mode == "cut")
        elif path == "/SHA256SUMS":
            digest = "0" * 64 if owner.mode == "badsum" else hashlib.sha256(owner.blob).hexdigest()
            self._send(f"{digest}  brain\n".encode(), "text/plain", cut=False)
        else:
            self.send_error(404)

    def _index(self) -> bytes:
        owner = self.server.owner  # type: ignore[attr-defined]
        port = int(self.server.server_address[1])
        base = f"http://127.0.0.1:{port}"
        body = {
            "tag_name": owner.tag,
            "body": owner.notes,
            "assets": [
                {"name": "brain", "browser_download_url": base + "/brain"},
                {"name": "SHA256SUMS", "browser_download_url": base + "/SHA256SUMS"},
            ],
        }
        return json.dumps(body).encode()

    def _send(self, body: bytes, content_type: str, cut: bool) -> None:
        payload = body[: max(1, len(body) // 2)] if cut else body
        length = len(body) + 40 if cut else len(body)
        self.send_response(200)
        self.send_header("Content-Length", str(length))
        self.send_header("Content-Type", content_type)
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(payload)
        self.wfile.flush()
        self.close_connection = True
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def log_message(self, fmt: str, *args: object) -> None:
        return None


class Release:
    def __init__(self, blob: bytes, mode: str = "ok", tag: str = "", notes: str = NOTES) -> None:
        self.blob = blob
        self.mode = mode
        self.tag = tag or "v" + bump(__version__)
        self.notes = notes
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.httpd.owner = self  # type: ignore[attr-defined]
        self.thread = threading.Thread(target=_serve, args=(self.httpd,), daemon=True)

    def __enter__(self) -> "Release":
        self.thread.start()
        return self

    def __exit__(self, *args: object) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}/release"


class ArchiveTests(unittest.TestCase):
    def test_two_builds_match_byte_for_byte(self) -> None:
        first = build(ROOT)
        second = build(ROOT)
        self.assertEqual(first, second)
        self.assertTrue(first.startswith(b"#!/usr/bin/env python3\n"))
        with tempfile.TemporaryDirectory() as raw:
            copy = Path(raw) / "src"
            shutil.copytree(ROOT / "brain_cli", copy / "brain_cli", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            shutil.copy2(ROOT / "brain", copy / "brain")
            for path in copy.rglob("*"):
                if path.is_file():
                    os.utime(path, (1_700_000_000, 1_700_000_100))
            self.assertEqual(build(copy), first)
        with zipfile.ZipFile(io.BytesIO(first.split(b"\n", 1)[1])) as archive:
            names = archive.namelist()
            self.assertEqual(names, sorted(names))
            for info in archive.infolist():
                self.assertNotIn("..", info.filename)
                self.assertFalse(info.filename.startswith("/"))
                self.assertEqual(info.date_time, (1980, 1, 1, 0, 0, 0))
            self.assertIn("brain_cli/__init__.py", names)
            self.assertIn("brain_cli/legacy_brain.py", names)
            self.assertIn("__main__.py", names)

    def test_archive_version_bogus_and_no_release_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "Jane O'Neil" / "brain"
            path.parent.mkdir()
            path.write_bytes(build(ROOT))
            path.chmod(0o755)
            version = run(path, "--version")
            self.assertEqual(version.returncode, 0)
            self.assertRegex(version.stdout, r"^brain \d+\.\d+\.\d+\n$")
            self.assertNotIn("Traceback", version.stderr)
            bogus = run(path, "bogus")
            self.assertEqual(bogus.returncode, 2)
            self.assertNotIn("Traceback", bogus.stderr + bogus.stdout)
        called: list[str] = []
        original = update.fetch_bytes

        def boom(url: str, *args: object, **kwargs: object) -> bytes:
            called.append(url)
            raise AssertionError(url)

        update.fetch_bytes = boom  # type: ignore[assignment]
        try:
            from contextlib import redirect_stdout
            from io import StringIO

            with redirect_stdout(StringIO()) as caught:
                self.assertEqual(update.main(["--version"]), 0)
            self.assertRegex(caught.getvalue(), r"^brain \d+\.\d+\.\d+\n$")
        finally:
            update.fetch_bytes = original
        self.assertEqual(called, [])

    def test_version_is_only_in_the_package_init(self) -> None:
        text = (ROOT / "brain_cli" / "__init__.py").read_text(encoding="utf-8")
        found = re.findall(r'(?m)^__version__ = "([^"]+)"\s*$', text)
        self.assertEqual(len(found), 1)
        version = found[0]
        owned = [ROOT / "pyproject.toml", ROOT / "install", ROOT / "brain_cli" / "commands", ROOT / ".github" / "workflows" / "release.yml"]
        for item in owned:
            paths = [item] if item.is_file() else [path for path in item.rglob("*") if path.is_file()]
            for path in paths:
                if "__pycache__" in path.parts or path.suffix == ".pyc":
                    continue
                body = path.read_text(encoding="utf-8", errors="replace")
                self.assertNotIn(version, body, path)
        project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        data_line = 'brain = "brain_cli.commands.update:main"'
        self.assertIn(data_line, project)
        self.assertIn('dynamic = ["version"]', project)
        self.assertNotIn("pypi", project.lower())

    def test_release_workflow_builds_a_github_release_only(self) -> None:
        text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        self.assertIn('tags: ["v*"]', text)
        self.assertIn("sha256sum", text)
        self.assertIn("gh release create", text)
        self.assertNotIn("pypi.org", text.lower())
        self.assertNotIn("twine", text.lower())
        self.assertNotIn("git tag", text)
        self.assertNotIn("git push", text)


class ScriptTests(unittest.TestCase):
    def setUp(self) -> None:
        self._old = os.environ.get("BRAIN_RELEASE_URL")
        os.environ.pop("BRAIN_RELEASE_URL", None)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("BRAIN_RELEASE_URL", None)
        else:
            os.environ["BRAIN_RELEASE_URL"] = self._old

    @unittest.skipUnless(POSIX, "the shell installer is run on Linux and macOS")
    def test_clone_install_spaces_and_uninstall_keeps_the_app_home(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            home = root / "Jane O'Neil"
            prefix = home / ".local"
            env = dict(os.environ, HOME=str(home), PREFIX=str(prefix))
            env.pop("BRAIN_RELEASE_URL", None)
            done = sh(env, ROOT / "install" / "install.sh")
            self.assertEqual(done.returncode, 0, done.stderr)
            binary = prefix / "bin" / "brain"
            self.assertTrue(binary.is_file())
            self.assertIn("Add ", done.stdout)
            self.assertIn(str(prefix / "bin"), done.stdout)
            version = run(binary, "--version", env=env)
            self.assertEqual(version.returncode, 0)
            self.assertRegex(version.stdout, r"^brain \d+\.\d+\.\d+\n$")
            bogus = run(binary, "bogus", env=env)
            self.assertEqual(bogus.returncode, 2)
            self.assertNotIn("Traceback", bogus.stderr)
            app = home / ".config" / "brain"
            (app / "logs").mkdir(parents=True)
            (app / "logs" / "one.jsonl").write_text("{}\n", encoding="utf-8")
            (app / "cli-device.json").write_text("{}\n", encoding="utf-8")
            gone = sh(env, ROOT / "install" / "install.sh", "--uninstall")
            self.assertEqual(gone.returncode, 0, gone.stderr)
            self.assertFalse(binary.exists())
            self.assertTrue((app / "logs" / "one.jsonl").is_file())
            self.assertTrue((app / "cli-device.json").is_file())

    @unittest.skipUnless(POSIX, "the shell installer is run on Linux and macOS")
    def test_no_python_and_python_3_10_change_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            for label, make in (("none", False), ("old", True)):
                tools = root / label
                tools.mkdir()
                if make:
                    for name in ("python3", "python", "python3.11", "python3.12", "python3.13", "python3.14"):
                        path = tools / name
                        path.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
                        path.chmod(0o755)
                dest = root / label / "Jane O'Neil" / "bin" / "brain"
                env = dict(os.environ, PATH=str(tools), HOME=str(root / label / "home"), PREFIX=str(dest.parent.parent))
                done = sh(env, ROOT / "install" / "install.sh")
                self.assertEqual(done.returncode, 1, label)
                self.assertEqual(done.stderr, NEED_PYTHON + "\n", label)
                self.assertFalse(dest.parent.exists(), label)

    @unittest.skipUnless(POSIX, "the shell installer is run on Linux and macOS")
    def test_release_script_failures_change_nothing(self) -> None:
        blob = build(ROOT)
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            script = root / "alone" / "install.sh"
            script.parent.mkdir()
            shutil.copy(ROOT / "install" / "install.sh", script)
            cases = (
                ("badsum", update.BAD_SUM),
                ("cut", update.CUT_SHORT),
            )
            for mode, sentence in cases:
                dest = root / mode / "Jane O'Neil" / "bin" / "brain"
                dest.parent.mkdir(parents=True)
                dest.write_bytes(b"keep")
                with Release(blob, mode=mode) as release:
                    env = dict(os.environ, HOME=str(root / mode / "home"), PREFIX=str(dest.parent.parent), BRAIN_RELEASE_URL=release.url)
                    done = sh(env, script)
                self.assertEqual(done.returncode, 1, mode)
                self.assertIn(sentence, done.stderr, mode)
                self.assertEqual(dest.read_bytes(), b"keep", mode)
            missing = root / "offline" / "Jane O'Neil" / "bin" / "brain"
            env = dict(
                os.environ,
                HOME=str(root / "offline" / "home"),
                PREFIX=str(missing.parent.parent),
                BRAIN_RELEASE_URL=f"http://127.0.0.1:{closed_port()}/release",
            )
            done = sh(env, script, "--release")
            self.assertEqual(done.returncode, 1)
            self.assertIn(update.OFFLINE, done.stderr)
            self.assertFalse(missing.parent.exists())

    @unittest.skipUnless(POSIX, "the shell installer is run on Linux and macOS")
    def test_standalone_install_from_a_stand_in(self) -> None:
        blob = build(ROOT)
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            script = root / "alone" / "install.sh"
            script.parent.mkdir()
            shutil.copy(ROOT / "install" / "install.sh", script)
            prefix = root / "Jane O'Neil" / ".local"
            with Release(blob, tag="v" + __version__) as release:
                env = dict(os.environ, HOME=str(root / "Jane O'Neil"), PREFIX=str(prefix), BRAIN_RELEASE_URL=release.url)
                done = sh(env, script)
            self.assertEqual(done.returncode, 0, done.stderr)
            binary = prefix / "bin" / "brain"
            self.assertEqual(binary.read_bytes(), blob)
            version = run(binary, "--version", env=env)
            self.assertEqual(version.returncode, 0, version.stderr)


class UpdateTests(unittest.TestCase):
    def test_update_rollback_and_sentences(self) -> None:
        newer = bump(__version__)
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            current = build(ROOT)
            staged = root / "src"
            shutil.copytree(ROOT / "brain_cli", staged / "brain_cli", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            shutil.copy2(ROOT / "brain", staged / "brain")
            init = staged / "brain_cli" / "__init__.py"
            swapped, count = re.subn(
                r'(?m)^__version__ = "[^"]+"\s*$',
                f'__version__ = "{newer}"\n',
                init.read_text(encoding="utf-8"),
                count=1,
            )
            self.assertEqual(count, 1)
            init.write_text(swapped, encoding="utf-8")
            nxt = build(staged)
            self.assertNotEqual(nxt, current)
            archive = root / "Jane O'Neil" / "bin" / "brain"
            archive.parent.mkdir(parents=True)
            archive.write_bytes(current)
            archive.chmod(0o755)
            with Release(nxt, tag="v" + newer, notes=NOTES) as release:
                done = run(archive, "update", "--source", release.url)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn(NOTES, done.stdout)
            self.assertIn(newer, done.stdout)
            self.assertIn("brain update --rollback", done.stdout)
            self.assertEqual(archive.read_bytes(), nxt)
            self.assertEqual((archive.parent / "brain.previous").read_bytes(), current)
            shown = run(archive, "--version")
            self.assertEqual(shown.stdout, f"brain {newer}\n")
            back = run(archive, "update", "--rollback", "--source", "http://127.0.0.1:1/unused")
            self.assertEqual(back.returncode, 0, back.stderr)
            self.assertIn("previous", back.stdout)
            self.assertEqual(archive.read_bytes(), current)
            self.assertEqual(run(archive, "--version").stdout, f"brain {__version__}\n")
            again = run(archive, "update", "--rollback")
            self.assertEqual(again.returncode, 0, again.stderr)
            self.assertEqual(archive.read_bytes(), nxt)

    def test_failures_raise_and_leave_bytes(self) -> None:
        current = build(ROOT)
        with tempfile.TemporaryDirectory() as raw:
            archive = Path(raw) / "brain"
            archive.write_bytes(current)
            for mode, sentence in (("badsum", update.BAD_SUM), ("cut", update.CUT_SHORT)):
                with Release(b"not-the-installed-bytes", mode=mode, tag="v" + bump(__version__)) as release:
                    with self.assertRaises(update.InstallError) as caught:
                        update.apply_update(archive, release.url)
                self.assertEqual(caught.exception.message, sentence)
                self.assertEqual(archive.read_bytes(), current)
                self.assertFalse((archive.parent / "brain.previous").exists())
            with self.assertRaises(update.InstallError) as caught:
                update.apply_update(archive, f"http://127.0.0.1:{closed_port()}/release")
            self.assertEqual(caught.exception.message, update.OFFLINE)
            self.assertEqual(archive.read_bytes(), current)

    def test_already_the_latest_does_not_download(self) -> None:
        current = build(ROOT)
        with tempfile.TemporaryDirectory() as raw:
            archive = Path(raw) / "brain"
            archive.write_bytes(current)
            with Release(b"different", tag="v" + __version__, notes="should not show") as release:
                result = update.apply_update(archive, release.url)
                self.assertFalse(result.changed)
                self.assertEqual(archive.read_bytes(), current)
                ctx = fake_context()
                old = sys.argv[0]
                sys.argv[0] = str(archive)
                try:
                    code = update.COMMAND.run(Namespace(rollback=False, source=release.url), ctx)
                finally:
                    sys.argv[0] = old
            self.assertEqual(code, 0)
            self.assertIn("already the latest", ctx.console.stdout)
            self.assertNotIn("should not show", ctx.console.stdout)

    def test_pipx_and_uv_name_the_other_command(self) -> None:
        self.assertEqual(update.which_tool("/home/a/.local/pipx/venvs/brain", "/home/a/.local/bin/brain"), "pipx")
        self.assertEqual(update.which_tool("/home/a/.local/share/uv/tools/brain", "/home/a/.local/bin/brain"), "uv")
        self.assertEqual(update.which_tool("/usr", "/home/a/.local/bin/brain"), "")
        self.assertIn("pipx upgrade brain", update.tool_sentence("pipx", "update"))
        self.assertIn("uv tool upgrade brain", update.tool_sentence("uv", "update"))
        self.assertIn("pipx uninstall brain", update.tool_sentence("pipx", "uninstall"))
        self.assertIn("uv tool uninstall brain", update.tool_sentence("uv", "uninstall"))
        with tempfile.TemporaryDirectory() as raw:
            archive = Path(raw) / "brain"
            archive.write_bytes(b"stay")
            ctx = fake_context()
            old_argv = sys.argv[0]
            old_tool = update.which_tool
            sys.argv[0] = str(archive)
            update.which_tool = lambda prefix, argv0: "pipx"  # type: ignore[assignment]
            try:
                code = update.COMMAND.run(Namespace(rollback=False, source="http://127.0.0.1:1/nope"), ctx)
            finally:
                sys.argv[0] = old_argv
                update.which_tool = old_tool
            self.assertEqual(code, 0)
            self.assertIn("pipx upgrade brain", ctx.console.stdout)
            self.assertEqual(archive.read_bytes(), b"stay")

    def test_commands_are_plug_ins(self) -> None:
        for command in (update.COMMAND, uninstall.COMMAND):
            self.assertEqual(command.help, command.help.lower())
            self.assertFalse(command.help.endswith("."))
            self.assertNotIn("!", command.help)
            parser = __import__("argparse").ArgumentParser()
            command.add_args(parser)


class UninstallTests(unittest.TestCase):
    def archive(self, root: Path) -> Path:
        path = root / "Jane O'Neil" / "bin" / "brain"
        path.parent.mkdir(parents=True)
        path.write_bytes(build(ROOT))
        path.chmod(0o755)
        return path

    def home_with(self, root: Path) -> Path:
        home = root / "app home"
        (home / "logs").mkdir(parents=True)
        (home / "logs" / "one.jsonl").write_text("{}\n", encoding="utf-8")
        (home / "cli-device.json").write_text('{"key":"local"}\n', encoding="utf-8")
        return home

    def test_asks_and_keeps_threads_unless_told(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            archive = self.archive(root)
            home = self.home_with(root)
            ctx = fake_context(home=home)
            asked: list[str] = []

            def confirm(question: str) -> bool:
                asked.append(question)
                return False

            ctx.console.in_tty = True
            ctx.console.confirm = confirm  # type: ignore[method-assign]
            old = sys.argv[0]
            sys.argv[0] = str(archive)
            try:
                code = uninstall.COMMAND.run(Namespace(forget=False), ctx)
            finally:
                sys.argv[0] = old
            self.assertEqual(code, 0)
            self.assertEqual(asked, ["Remove threads and the sign-in?"])
            self.assertIn("kept", ctx.console.stdout)
            self.assertFalse(archive.exists())
            self.assertTrue((home / "cli-device.json").is_file())
            self.assertTrue((home / "logs" / "one.jsonl").is_file())

    def test_forget_removes_threads_and_the_sign_in(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            archive = self.archive(root)
            home = self.home_with(root)
            env = dict(os.environ, BRAIN_HOME=str(home))
            done = run(archive, "uninstall", "--forget", env=env)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("removed", done.stdout.lower())
            self.assertFalse(archive.exists())
            self.assertFalse(home.exists())

    def test_script_keeps_them_when_nobody_can_answer(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            archive = self.archive(root)
            home = self.home_with(root)
            env = dict(os.environ, BRAIN_HOME=str(home))
            done = run(archive, "uninstall", env=env)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("kept", done.stdout.lower())
            self.assertFalse(archive.exists())
            self.assertTrue((home / "cli-device.json").is_file())

    def test_forget_refuses_the_real_home(self) -> None:
        calls: list[Path] = []
        original = update.shutil.rmtree

        def trap(path: Path) -> None:
            calls.append(Path(path))

        update.shutil.rmtree = trap  # type: ignore[assignment]
        try:
            with self.assertRaises(update.InstallError):
                update.forget_home(Path.home())
            with self.assertRaises(update.InstallError):
                update.forget_home(Path(Path.home().anchor))
        finally:
            update.shutil.rmtree = original
        self.assertEqual(calls, [])


@unittest.skipUnless(sys.platform == "win32", "the PowerShell installer is run on Windows")
class WindowsInstall(unittest.TestCase):
    def test_install_run_and_uninstall(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            appdata = root / "Jane O'Neil" / "AppData"
            home = root / "Jane O'Neil" / "config"
            appdata.mkdir(parents=True)
            (home / "logs").mkdir(parents=True)
            (home / "logs" / "one.jsonl").write_text("{}\n", encoding="utf-8")
            env = dict(os.environ, LOCALAPPDATA=str(appdata), BRAIN_HOME=str(home))
            done = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "install" / "install.ps1")],
                env=env, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(done.returncode, 0, done.stderr)
            cmd = appdata / "Brain" / "brain.cmd"
            self.assertTrue(cmd.is_file())
            version = subprocess.run(["cmd", "/c", str(cmd), "--version"], env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(version.returncode, 0, version.stderr)
            self.assertRegex(version.stdout, r"^brain \d+\.\d+\.\d+")
            bogus = subprocess.run(["cmd", "/c", str(cmd), "bogus"], env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(bogus.returncode, 2)
            self.assertNotIn("Traceback", bogus.stderr)
            gone = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "install" / "install.ps1"), "-Uninstall"],
                env=env, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(gone.returncode, 0, gone.stderr)
            self.assertFalse(cmd.exists())
            self.assertTrue((home / "logs" / "one.jsonl").is_file())


@unittest.skipUnless(os.environ.get("BRAIN_INSTALL_CONTAINERS") == "1", "clean images are checked on purpose, not on every push")
class ContainerProof(unittest.TestCase):
    def test_debian_fedora_alpine(self) -> None:
        images = (
            "docker.io/library/debian:bookworm-slim",
            "docker.io/library/fedora:latest",
            "docker.io/library/alpine:3.21",
        )
        script = """
set -eu
if command -v apt-get >/dev/null 2>&1; then
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3 ca-certificates
elif command -v dnf >/dev/null 2>&1; then
  dnf install -y python3 ca-certificates
elif command -v apk >/dev/null 2>&1; then
  apk add --no-cache python3
fi
python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'
cd /src
python3 -B -m unittest tests.test_install.ArchiveTests tests.test_install.ScriptTests tests.test_install.UpdateTests tests.test_install.UninstallTests
"""
        for image in images:
            with tempfile.TemporaryDirectory() as raw:
                copy = Path(raw) / "src"
                shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc", "dist"))
                done = subprocess.run(
                    ["podman", "run", "--rm", "-v", f"{copy}:/src:ro,Z", "-w", "/src", image, "sh", "-c", script],
                    capture_output=True, text=True, timeout=600,
                )
            self.assertEqual(done.returncode, 0, image + "\n" + done.stdout + done.stderr)


def run(binary: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(binary), *args],
        env=env or os.environ.copy(),
        capture_output=True, text=True, timeout=30,
    )


def sh(env: dict[str, str], script: Path, *args: str) -> subprocess.CompletedProcess[str]:
    # Absolute path so a test PATH with no Python still finds the shell.
    return subprocess.run(
        ["/bin/sh", str(script), *args],
        env=env, capture_output=True, text=True, timeout=60,
    )


if __name__ == "__main__":
    unittest.main()
