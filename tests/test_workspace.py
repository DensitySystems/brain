"""Proofs for the open folder: escapes, undo, ignore rules, and a large listing."""

from __future__ import annotations

import errno
import os
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain_cli.contracts import BrainError, Change  # noqa: E402
from brain_cli.testing import FakeConsole  # noqa: E402
from brain_cli.tools.read import run as read_run  # noqa: E402
from brain_cli.tools.replace import run as replace_run  # noqa: E402
from brain_cli.workspace import LIST_CAP, Workspace  # noqa: E402
from brain_cli.commands.undo import run as undo_run  # noqa: E402
from brain_cli.contracts import ToolCall  # noqa: E402


REPO = Path(__file__).resolve().parent.parent


def _git_env(blank: Path) -> dict[str, str]:
    blank.write_text("", encoding="utf-8")
    env = os.environ.copy()
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = str(blank)
    env.pop("GIT_DIR", None)
    env.pop("GIT_WORK_TREE", None)
    return env


def _mode_if_honoured(path: Path) -> int | None:
    """The mode to require after a write, or None when chmod did not stick."""
    mode = stat.S_IMODE(path.stat().st_mode)
    return mode if mode == 0o755 else None


class Folder(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name) / "project"
        self.home = Path(self._tmp.name) / "home"
        self.root.mkdir()
        self.home.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def workspace(self, root: Path | None = None, home: Path | None = None) -> Workspace:
        return Workspace(root or self.root, home=home or self.home)

    def test_proof_escapes_are_refused(self) -> None:
        outside = Path(self._tmp.name) / "outside"
        outside.mkdir()
        (outside / "secret.txt").write_text("secret\n", encoding="utf-8")
        (self.root / "real.txt").write_text("inside\n", encoding="utf-8")
        (self.root / "nested").mkdir()
        (self.root / "nested" / "note.txt").write_text("note\n", encoding="utf-8")
        ws = self.workspace()
        escapes = [
            "..",
            "../outside/secret.txt",
            "nested/../../outside/secret.txt",
            str(outside / "secret.txt"),
            "/etc/passwd",
            "C:x",
            "C:/Windows/notepad.exe",
            "C:\\Windows\\notepad.exe",
            "//server/share/secret.txt",
            "\\\\server\\share\\secret.txt",
            "NUL",
            "con.txt",
            "COM1.txt",
            "file.",
            "file.txt.",
            "trail ",
        ]
        for raw in escapes:
            self.assertIsNone(ws.resolve(raw), raw)
            with self.assertRaises(BrainError, msg=raw):
                ws.read(raw)
        ws.case_fold = True
        (self.root / "Readme").write_text("A\n", encoding="utf-8")
        self.assertIsNone(ws.resolve("readme"))
        with self.assertRaises(BrainError) as caught:
            ws.read("readme")
        self.assertIn("case", caught.exception.message)
        app = self.root / "app-home"
        app.mkdir()
        (app / "key.txt").write_text("nope\n", encoding="utf-8")
        walled = self.workspace(home=app)
        self.assertIsNone(walled.resolve("app-home/key.txt"))
        with self.assertRaises(BrainError) as caught:
            walled.read("app-home/key.txt")
        self.assertIn("app home", caught.exception.message)
        self.assertNotIn("app-home/key.txt", walled.files())
        link_out = self.root / "out"
        link_in = self.root / "inner"
        link_dir = self.root / "via"
        try:
            link_out.symlink_to(outside / "secret.txt")
            link_in.symlink_to(self.root / "real.txt")
            link_dir.symlink_to(self.root / "nested", target_is_directory=True)
        except (OSError, NotImplementedError):
            return
        for raw in ("out", "inner", "via/note.txt"):
            self.assertIsNone(ws.resolve(raw), raw)
            with self.assertRaises(BrainError, msg=raw):
                ws.read(raw)

    def test_devices_sockets_and_binary_are_refused(self) -> None:
        ws = self.workspace()
        binary = self.root / "bin.dat"
        binary.write_bytes(b"hello\x00world")
        with self.assertRaises(BrainError) as caught:
            ws.read("bin.dat")
        self.assertIn("not text", caught.exception.message)
        odd = self.root / "odd.txt"
        odd.write_bytes(b"\xff\xfehello")
        with self.assertRaises(BrainError) as caught:
            ws.read("odd.txt")
        self.assertIn("not text", caught.exception.message)
        if hasattr(socket, "AF_UNIX"):
            sock_path = self.root / "sock"
            server = socket.socket(socket.AF_UNIX)
            try:
                server.bind(str(sock_path))
            except OSError:
                server.close()
            else:
                server.close()
                self.assertIsNone(ws.resolve("sock"))
                with self.assertRaises(BrainError):
                    ws.read("sock")
        if hasattr(os, "mkfifo"):
            try:
                os.mkfifo(self.root / "pipe")
            except OSError:
                pass
            else:
                self.assertIsNone(ws.resolve("pipe"))
                with self.assertRaises(BrainError):
                    ws.read("pipe")

    def test_proof_range_replace_keeps_the_other_bytes(self) -> None:
        lines = [f"L{number:04d}|keep" for number in range(5000)]
        original = "\n".join(lines).encode()
        path = self.root / "big.txt"
        path.write_bytes(original)
        ws = self.workspace()
        shown = read_run(ToolCall("read", "big.txt#2490-2510"), ws)
        self.assertFalse(shown.failed)
        self.assertIn("L2489|keep", shown.text)
        self.assertNotIn("L0000|keep", shown.text)
        body = "<<<OLD>>>\nL2499|keep\n<<<NEW>>>\nL2499|CHANGED\n<<<END>>>"
        result = replace_run(ToolCall("replace", "big.txt", body), ws)
        self.assertFalse(result.failed)
        self.assertIsNotNone(result.change)
        assert result.change is not None
        ws.apply(result.change)
        updated = path.read_bytes()
        old = b"L2499|keep\n"
        new = b"L2499|CHANGED\n"
        at = original.index(old)
        self.assertEqual(updated[:at], original[:at])
        self.assertEqual(updated[at : at + len(new)], new)
        self.assertEqual(updated[at + len(new) :], original[at + len(old) :])
        self.assertNotEqual(updated, original)

    def test_line_endings_and_mode_stay(self) -> None:
        path = self.root / "note.txt"
        original = b"one\r\ntwo"
        path.write_bytes(original)
        path.chmod(0o755)
        kept = _mode_if_honoured(path)
        ws = self.workspace()
        ws.apply(Change("note.txt", original.decode("utf-8"), "one\r\nTWO"))
        self.assertEqual(path.read_bytes(), b"one\r\nTWO")
        if kept is not None:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), kept)

    def test_read_only_full_disk_and_link_folder(self) -> None:
        path = self.root / "note.txt"
        path.write_text("old\n", encoding="utf-8", newline="\n")
        path.chmod(0o444)
        ws = self.workspace()
        if (stat.S_IMODE(path.stat().st_mode) & 0o200) == 0:
            with self.assertRaises(BrainError) as caught:
                ws.apply(Change("note.txt", "old\n", "new\n"))
            self.assertIn("read-only", caught.exception.message)
            self.assertEqual(path.read_text(encoding="utf-8"), "old\n")
        path.chmod(0o644)

        locked = self.root / "locked"
        locked.mkdir()
        (locked / "note.txt").write_text("old\n", encoding="utf-8", newline="\n")
        locked.chmod(0o555)
        try:
            if not os.access(locked, os.W_OK):
                with self.assertRaises(BrainError) as caught:
                    ws.apply(Change("locked/note.txt", "old\n", "new\n"))
                self.assertIn("read-only", caught.exception.message)
                self.assertEqual((locked / "note.txt").read_text(encoding="utf-8"), "old\n")
        finally:
            locked.chmod(0o755)

        outside = Path(self._tmp.name) / "linked-out"
        outside.mkdir()
        (outside / "note.txt").write_text("secret\n", encoding="utf-8", newline="\n")
        try:
            (self.root / "link").symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            pass
        else:
            with self.assertRaises(BrainError) as caught:
                ws.apply(Change("link/note.txt", "secret\n", "pwned\n"))
            self.assertIn("link", caught.exception.message)
            self.assertEqual((outside / "note.txt").read_text(encoding="utf-8"), "secret\n")

        def full(_fd: int, _data: bytes) -> int:
            raise OSError(errno.ENOSPC, "No space left on device")

        from unittest import mock

        with mock.patch("brain_cli.workspace.os.write", full):
            with self.assertRaises(BrainError) as caught:
                ws.apply(Change("note.txt", "old\n", "new\n"))
        self.assertIn("disk is full", caught.exception.message)
        self.assertEqual(path.read_text(encoding="utf-8"), "old\n")

    def test_link_swapped_before_publish_is_refused(self) -> None:
        sub = self.root / "sub"
        sub.mkdir()
        (sub / "note.txt").write_text("old\n", encoding="utf-8", newline="\n")
        outside = Path(self._tmp.name) / "swap-out"
        outside.mkdir()
        (outside / "note.txt").write_text("secret\n", encoding="utf-8", newline="\n")
        ws = self.workspace()

        def swap() -> None:
            real = self.root / "sub-real"
            sub.rename(real)
            (self.root / "sub").symlink_to(outside, target_is_directory=True)

        try:
            (self.root / "probe").symlink_to(self.root / "sub")
            (self.root / "probe").unlink()
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlinks are not available: {exc}")
        ws.before_publish = swap
        with self.assertRaises(BrainError) as caught:
            ws.apply(Change("sub/note.txt", "old\n", "new\n"))
        self.assertIn("link", caught.exception.message)
        self.assertEqual((outside / "note.txt").read_text(encoding="utf-8"), "secret\n")
        self.assertEqual((self.root / "sub-real" / "note.txt").read_text(encoding="utf-8"), "old\n")

    def test_proof_kill_leaves_the_old_or_the_new_file(self) -> None:
        path = self.root / "note.txt"
        old = b"old\n"
        path.write_bytes(old)
        env = os.environ.copy()
        env["PYTHONPATH"] = str(REPO)
        finish = (
            "import sys\n"
            "from pathlib import Path\n"
            "from brain_cli.contracts import Change\n"
            "from brain_cli.workspace import Workspace\n"
            "root, home = sys.argv[1:]\n"
            "file = Path(root) / 'note.txt'\n"
            "text = 'N' * 4000000\n"
            "Workspace(root, home=home).apply(Change('note.txt', file.read_bytes().decode('utf-8'), text))\n"
        )
        done = subprocess.run(
            [sys.executable, "-c", finish, str(self.root), str(self.home)],
            env=env, check=False, capture_output=True, text=True,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(path.read_bytes(), b"N" * 4_000_000)
        path.write_bytes(old)

        sig = getattr(signal, "SIGKILL", None)
        if sig is not None:
            die = (
                "import os, signal, sys\n"
                "from pathlib import Path\n"
                "from brain_cli.contracts import Change\n"
                "from brain_cli.workspace import Workspace\n"
                "root, home = sys.argv[1:]\n"
                "file = Path(root) / 'note.txt'\n"
                "text = 'N' * 4000000\n"
                "ws = Workspace(root, home=home)\n"
                "ws.before_publish = lambda: os.kill(os.getpid(), signal.SIGKILL)\n"
                "ws.apply(Change('note.txt', file.read_bytes().decode('utf-8'), text))\n"
            )
            killed = subprocess.run(
                [sys.executable, "-c", die, str(self.root), str(self.home)],
                env=env, check=False, capture_output=True, text=True,
            )
            self.assertNotEqual(killed.returncode, 0)
            self.assertEqual(path.read_bytes(), old)

        path.write_bytes(old)
        proc = subprocess.Popen(
            [sys.executable, "-c", finish, str(self.root), str(self.home)],
            env=env,
        )
        proc.kill()
        proc.wait(timeout=10)
        self.assertIn(path.read_bytes(), {old, b"N" * 4_000_000})

    def test_proof_undo_after_restart(self) -> None:
        first = self.root / "a.txt"
        second = self.root / "b.txt"
        first.write_bytes(b"a-old")
        second.write_bytes(b"b\r\nold")
        first.chmod(0o755)
        kept = _mode_if_honoured(first)
        ws = self.workspace()
        ws.apply_turn([
            Change("a.txt", "a-old", "a-mid"),
            Change("b.txt", "b\r\nold", "b\r\nmid"),
        ])
        ws.apply_turn([
            Change("a.txt", "a-mid", "a-new"),
            Change("b.txt", "b\r\nmid", "b\r\nnew"),
        ])
        again = self.workspace()
        undone = again.undo()
        self.assertEqual({change.path for change in undone}, {"a.txt", "b.txt"})
        self.assertEqual(first.read_bytes(), b"a-mid")
        self.assertEqual(second.read_bytes(), b"b\r\nmid")
        if kept is not None:
            self.assertEqual(stat.S_IMODE(first.stat().st_mode), kept)
        again.undo()
        self.assertEqual(first.read_bytes(), b"a-old")
        self.assertEqual(second.read_bytes(), b"b\r\nold")
        if kept is not None:
            self.assertEqual(stat.S_IMODE(first.stat().st_mode), kept)
        with self.assertRaises(BrainError):
            again.undo()

    def test_undo_refuses_when_a_file_changed(self) -> None:
        path = self.root / "note.txt"
        path.write_text("old\n", encoding="utf-8", newline="\n")
        ws = self.workspace()
        ws.apply(Change("note.txt", "old\n", "new\n"))
        path.write_text("edited\n", encoding="utf-8", newline="\n")
        again = self.workspace()
        with self.assertRaises(BrainError) as caught:
            again.undo()
        self.assertIn("note.txt", caught.exception.message)
        self.assertEqual(path.read_text(encoding="utf-8"), "edited\n")

    def test_undo_command(self) -> None:
        path = self.root / "note.txt"
        path.write_text("old\n", encoding="utf-8", newline="\n")
        self.workspace().apply(Change("note.txt", "old\n", "new\n"))

        home = self.home

        class Args:
            folder = str(self.root)

        class Ctx:
            console = FakeConsole()
            cwd = self.root

            def open_folder(self, folder: str) -> Workspace:
                return Workspace(folder, home=home)

        ctx = Ctx()
        self.assertEqual(undo_run(Args(), ctx), 0)  # type: ignore[arg-type]
        self.assertEqual(path.read_text(encoding="utf-8"), "old\n")
        self.assertIn("note.txt", ctx.console.stdout)
        ctx.console = FakeConsole()
        code = undo_run(Args(), ctx)  # type: ignore[arg-type]
        self.assertEqual(code, 2)
        self.assertIn("nothing to take back", ctx.console.stderr)

    def test_proof_gitignore_matches_git(self) -> None:
        blank = self.home / "gitconfig"
        git = _git_env(blank)
        try:
            probe = subprocess.run(["git", "--version"], capture_output=True, text=True, env=git, check=False)
        except OSError as exc:
            self.skipTest(f"git is not installed: {exc}")
        if probe.returncode != 0:
            self.skipTest(probe.stderr.strip() or "git is not installed")
        (self.root / ".gitignore").write_text(
            "# comment\n\n*.log\n!keep.log\n/secret.txt\nbuild/\ndir/*.tmp\ndocs/**/*.draft\n[Ff]oo.txt\n",
            encoding="utf-8",
            newline="\n",
        )
        (self.root / "src").mkdir()
        (self.root / "src" / ".gitignore").write_text("*.o\n!main.o\n", encoding="utf-8", newline="\n")
        (self.root / "vendor").mkdir()
        (self.root / "vendor" / ".gitignore").write_text("*\n!*/\n!*.c\n", encoding="utf-8", newline="\n")
        (self.root / "vendor" / "sub").mkdir()
        files = {
            "keep.log": False,
            "noise.log": True,
            "sub/keep.log": False,
            "sub/noise.log": True,
            "secret.txt": True,
            "nested/secret.txt": False,
            "build.txt": False,
            "build/out.o": True,
            "dir/a.tmp": True,
            "dir/sub/a.tmp": False,
            "other/a.tmp": False,
            "docs/a.draft": True,
            "docs/a/b.draft": True,
            "docs/a.txt": False,
            "Foo.txt": True,
            "foo.txt": True,
            "Bar.txt": False,
            "src/a.o": True,
            "src/main.o": False,
            "src/main.c": False,
            "vendor/lib.c": False,
            "vendor/lib.h": True,
            "vendor/sub/a.c": False,
            "vendor/sub/note.txt": True,
            "readme.md": False,
        }
        for rel, _ignored in files.items():
            path = self.root.joinpath(*rel.split("/"))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x\n", encoding="utf-8")
        for number in range(200 - len(files)):
            rel = f"pad/p{number:03d}.txt"
            path = self.root / "pad" / f"p{number:03d}.txt"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x\n", encoding="utf-8")
            files[rel] = False
        self.assertGreaterEqual(len(files), 200)
        init = subprocess.run(["git", "init", "-q"], cwd=self.root, capture_output=True, text=True, env=git, check=False)
        if init.returncode != 0:
            self.skipTest(init.stderr.strip() or "git init failed")
        paths = sorted(files)
        payload = ("\n".join(paths) + "\n").encode("utf-8")
        command = [
            "git", "-c", f"core.excludesFile={blank}", "-c", "core.quotePath=false",
            "-c", "core.autocrlf=false",
            "check-ignore", "--no-index", "--stdin",
        ]
        proc = subprocess.run(
            command, cwd=self.root, input=payload, capture_output=True, env=git, check=False,
        )
        if proc.returncode not in (0, 1):
            command = [item for item in command if item != "--no-index"]
            proc = subprocess.run(
                command, cwd=self.root, input=payload, capture_output=True, env=git, check=False,
            )
        if proc.returncode not in (0, 1):
            self.skipTest(proc.stderr.decode("utf-8", "replace").strip() or "git check-ignore failed")
        git_ignored = {
            line.strip().replace("\\", "/")
            for line in proc.stdout.decode("utf-8", "replace").splitlines()
            if line.strip()
        }
        rules = self.workspace().ignore
        ours = {rel for rel in paths if rules.ignored(rel, (self.root / rel).is_dir())}
        self.assertEqual(ours, git_ignored, f"only us {sorted(ours - git_ignored)} only git {sorted(git_ignored - ours)}")

    def test_proof_listing_stops_at_the_cap(self) -> None:
        folder = self.root / "tree"
        folder.mkdir()
        for number in range(50_000):
            fd = os.open(folder / f"f{number:05d}", os.O_CREAT | os.O_WRONLY, 0o644)
            os.close(fd)
        ws = self.workspace()
        started = time.monotonic()
        found = ws.files()
        elapsed = time.monotonic() - started
        self.assertEqual(len(found), LIST_CAP)
        self.assertLess(elapsed, 1.0, f"listing took {elapsed:.3f}s")
        self.assertTrue(all(name.startswith("tree/") for name in found))


if __name__ == "__main__":
    unittest.main()
