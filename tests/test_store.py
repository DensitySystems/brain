"""Proofs for the thread store. Lane 05."""

import errno
import importlib.util
import json
import multiprocessing
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain_cli.contracts import BrainError, Message  # noqa: E402
from brain_cli.store import SETTINGS, Store  # noqa: E402


def _append_many(home: str, thread_id: str, proc: int, count: int) -> None:
    root = str(Path(__file__).resolve().parent.parent)
    if root not in sys.path:
        sys.path.insert(0, root)
    from brain_cli.contracts import Message
    from brain_cli.store import Store

    store = Store(Path(home))
    thread = store.load(thread_id)
    for i in range(count):
        store.append(thread, Message("you", f"p{proc}-{i:03d}"))


def _legacy():
    """0.3.1 is a script with no .py suffix, so the usual finder will not load it."""
    from importlib.machinery import SourceFileLoader

    path = Path(__file__).resolve().parent.parent / "brain"
    loader = SourceFileLoader("brain031", str(path))
    spec = importlib.util.spec_from_loader("brain031", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class StoreProof(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self.store = Store(self.home)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _line(self, thread_id: str, role: str, text: str, **extra: object) -> None:
        folder = self.home / "logs"
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        record = {"role": role, "text": text, **extra}
        with (folder / f"{thread_id}.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def test_old_and_new_threads_load_both_ways(self) -> None:
        folder = self.home / "project"
        folder.mkdir()
        self._line("old-010", "you", "old question")
        self._line("old-010", "grok", "old answer")
        legacy = self.store.load("old-010")
        self.assertEqual([(m.role, m.text, m.at) for m in legacy.messages], [
            ("you", "old question", ""),
            ("brain", "old answer", ""),
        ])
        self.assertEqual(legacy.title, "old question")

        self._line("old-031", "seed", "You are Density Brain. The whole seed stays in the file.")
        self._line("old-031", "folder", str(folder))
        self._line("old-031", "you", "where is the bug")
        self._line("old-031", "brain", "in the parser")
        saved = self.store.load("old-031")
        self.assertEqual([m.text for m in saved.messages], ["where is the bug", "in the parser"])
        self.assertEqual(saved.folder, str(folder))
        self.assertNotIn("whole seed", " ".join(m.text for m in saved.messages))
        self.assertIn("whole seed", (self.home / "logs" / "old-031.jsonl").read_text(encoding="utf-8"))

        thread = self.store.new(str(folder))
        self.assertFalse((self.home / "logs" / f"{thread.id}.jsonl").exists())
        self.store.append(thread, Message("you", "héllo from this version"))
        self.store.append(thread, Message("brain", "and back"))
        self.store.append(thread, Message("note", "kept aside"))
        self.store.append(thread, Message("step", "not stored"))
        self.store.append(thread, Message("error", "not stored either"))
        self.store.rename(thread, "A better name")
        again = Store(self.home).load(thread.id)
        self.assertEqual(again.title, "A better name")
        self.assertEqual(again.folder, str(folder))
        self.assertEqual([m.role for m in again.messages], ["you", "brain", "note"])
        self.assertTrue(all(m.at.endswith("Z") and "T" in m.at for m in again.messages))
        self.assertEqual([m.text for m in thread.messages if m.role in ("step", "error")], ["not stored", "not stored either"])
        raw = (self.home / "logs" / f"{thread.id}.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("not stored", raw)

        old = _legacy()
        path = self.home / "logs" / f"{thread.id}.jsonl"
        loaded = old.load_density(path, limit=100_000)
        self.assertEqual([row["text"] for row in loaded if row["role"] != "seed"], [
            "héllo from this version",
            "and back",
        ])
        self.assertEqual(old.density_title(path), "héllo from this version")
        self.assertEqual(old.thread_folder(path), folder)
        if os.name != "nt":
            self.assertEqual((self.home / "logs").stat().st_mode & 0o777, 0o700)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_five_processes_append_a_thousand_whole_lines(self) -> None:
        thread = self.store.new()
        self.store.append(thread, Message("note", "open"))
        ctx = multiprocessing.get_context("spawn")
        procs = [
            ctx.Process(target=_append_many, args=(str(self.home), thread.id, proc, 200))
            for proc in range(5)
        ]
        for proc in procs:
            proc.start()
        for proc in procs:
            proc.join(60)
            self.assertFalse(proc.is_alive())
            self.assertEqual(proc.exitcode, 0)
        raw_lines = (self.home / "logs" / f"{thread.id}.jsonl").read_bytes().splitlines()
        texts = []
        for line in raw_lines:
            self.assertTrue(line.startswith(b"{") and line.endswith(b"}"))
            texts.append(json.loads(line)["text"])
        got = {text for text in texts if text != "open"}
        want = {f"p{proc}-{i:03d}" for proc in range(5) for i in range(200)}
        self.assertEqual(got, want)
        self.assertEqual(len(raw_lines), 1001)

    def test_a_damaged_file_keeps_the_good_lines(self) -> None:
        folder = self.home / "logs"
        folder.mkdir(parents=True, mode=0o700)
        (folder / "cut.jsonl").write_bytes(
            b'{"role":"you","text":"one"}\n{"role":"brain","text":"two"}\n{"role":"you","text":"thr'
        )
        (folder / "zeros.jsonl").write_bytes(b"\x00" * 64)
        (folder / "empty.jsonl").write_bytes(b"")
        (folder / "bad.jsonl").write_bytes(
            b'{"role":"you","text":"kept"}\n{this is not json\n{"role":"brain","text":"also kept"}\n'
        )
        cut = self.store.load("cut")
        self.assertEqual([m.text for m in cut.messages], ["one", "two"])
        self.assertEqual(self.store.load("zeros").messages, [])
        self.assertEqual(self.store.load("empty").messages, [])
        bad = self.store.load("bad")
        self.assertEqual([(m.role, m.text) for m in bad.messages], [("you", "kept"), ("brain", "also kept")])
        listed = {row.id: row.title for row in self.store.list(limit=10)}
        self.assertEqual(listed["cut"], "one")
        self.assertEqual(listed["bad"], "kept")
        self.assertIn("zeros", listed)
        self.assertNotIn("empty", listed)

    def test_thousands_of_threads_stay_fast_and_the_index_is_only_a_cache(self) -> None:
        logs = self.home / "logs"
        logs.mkdir(mode=0o700)
        for i in range(5000):
            (logs / f"20200101-{i:06d}.jsonl").write_text(
                json.dumps({"role": "you", "text": f"thread {i}"}) + "\n", encoding="utf-8"
            )
        cold = Store(self.home)
        started = time.perf_counter()
        first = cold.list(limit=5000)
        without = time.perf_counter() - started
        self.assertEqual(len(first), 5000)
        self.assertLess(without, 2.0, f"list without an index took {without:.3f}s")
        # One sample can be the machine, not the index. Keep the fastest of three.
        second = None
        with_index = None
        for _ in range(3):
            started = time.perf_counter()
            second = Store(self.home).list(limit=5000)
            took = time.perf_counter() - started
            if with_index is None or took < with_index:
                with_index = took
            if took < 0.05:
                break
        self.assertLess(with_index, 0.05, f"list with the index took {with_index * 1000:.1f}ms")
        self.assertEqual([(row.id, row.title) for row in second], [(row.id, row.title) for row in first])

        snapshot = logs / ".index"
        snapshot.write_bytes(b"this is rubbish \x00\xff not an index")
        (logs / ".index.journal").write_text("{{{not json\n", encoding="utf-8")
        rubbish = Store(self.home).list(limit=5000)
        self.assertEqual([(row.id, row.title) for row in rubbish], [(row.id, row.title) for row in first])

        stale_id = "20200101-000123"
        with (logs / f"{stale_id}.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"role": "title", "text": "Renamed behind the index"}) + "\n")
        stale = Store(self.home).list(limit=5000)
        stale_title = next(row.title for row in stale if row.id == stale_id)
        self.assertEqual(stale_title, "Renamed behind the index")
        snapshot.unlink()
        journal = logs / ".index.journal"
        if journal.exists():
            journal.unlink()
        fresh = Store(self.home).list(limit=5000)
        self.assertEqual(
            [(row.id, row.title) for row in fresh],
            [(row.id, row.title) for row in stale],
        )

        big = self.store.new()
        for i in range(10_000):
            self.store.append(big, Message("you", f"message {i}"))
        started = time.perf_counter()
        loaded = Store(self.home).load(big.id)
        elapsed = time.perf_counter() - started
        self.assertEqual(len(loaded.messages), 10_000)
        self.assertEqual(loaded.messages[-1].text, "message 9999")
        self.assertLess(elapsed, 0.3, f"load took {elapsed * 1000:.1f}ms")

    def test_search_returns_the_line_and_find_is_exact_or_last(self) -> None:
        folder = self.home / "work"
        folder.mkdir()
        first = self.store.new(str(folder))
        self.store.append(first, Message("you", "nothing special"))
        self.store.append(first, Message("brain", "see the BLUE heron\nthen the rest"))
        second = self.store.new()
        self.store.append(second, Message("you", "another thread"))
        hits = self.store.list(query="blue")
        self.assertEqual([row.id for row in hits], [first.id])
        self.assertEqual(hits[0].match, "see the BLUE heron")
        self.assertEqual(hits[0].messages, [])
        self.assertEqual(self.store.list(query="another")[0].match, "another thread")
        self.assertEqual(self.store.find("last").id, self.store.list()[0].id)
        self.assertEqual(self.store.find(first.id).messages[1].text.splitlines()[0], "see the BLUE heron")
        longer = max((first.id, second.id), key=len)
        self.assertEqual(self.store.find(longer).id, longer)
        prefix = first.id.split("-")[0]
        with self.assertRaises(BrainError) as caught:
            self.store.find(prefix)
        self.assertEqual(caught.exception.code, "usage")
        self.assertEqual(self.store.find(first.id).folder, str(folder))

    def test_fork_rename_and_delete_survive_a_restart(self) -> None:
        thread = self.store.new(str(self.home))
        self.store.append(thread, Message("you", "one"))
        self.store.append(thread, Message("step", "shown"))
        self.store.append(thread, Message("brain", "two"))
        self.store.append(thread, Message("you", "three"))
        self.store.rename(thread, "Kept name")
        other = self.home / "other"
        other.mkdir()
        self.store.set_folder(thread, str(other))
        copy = self.store.fork(thread, 3)
        self.assertEqual([m.role for m in copy.messages], ["you", "step", "brain"])
        gone = self.store.new()
        self.store.append(gone, Message("you", "secret phrase that must vanish"))
        self.store.delete(gone.id)
        restarted = Store(self.home)
        kept = restarted.load(thread.id)
        forked = restarted.load(copy.id)
        self.assertEqual(kept.title, "Kept name")
        self.assertEqual([m.text for m in kept.messages], ["one", "two", "three"])
        self.assertEqual(forked.title, "Kept name")
        self.assertEqual(forked.folder, str(other))
        self.assertEqual([m.text for m in forked.messages], ["one", "two"])
        self.assertEqual(restarted.load(thread.id).folder, str(other))
        with self.assertRaises(BrainError):
            restarted.load(gone.id)
        self.assertFalse((self.home / "logs" / f"{gone.id}.jsonl").exists())
        leftover = "\n".join(
            path.read_text(encoding="utf-8", errors="replace")
            for path in (self.home / "logs").iterdir()
            if path.is_file()
        )
        self.assertNotIn(gone.id, leftover)
        self.assertNotIn("secret phrase", leftover)
        self.assertEqual(restarted.find(copy.id).id, copy.id)

    def test_a_full_disk_leaves_the_thread_whole(self) -> None:
        thread = self.store.new()
        self.store.append(thread, Message("you", "kept"))
        before = list(thread.messages)
        real = os.write

        def full(fd: int, data: bytes) -> int:
            if b"more" in data:
                raise OSError(errno.ENOSPC, "No space left on device")
            return real(fd, data)

        os.write = full
        try:
            with self.assertRaises(BrainError) as caught:
                self.store.append(thread, Message("you", "more"))
        finally:
            os.write = real
        self.assertEqual(caught.exception.code, "storage")
        self.assertEqual([(m.role, m.text) for m in thread.messages], [(m.role, m.text) for m in before])
        reloaded = Store(self.home).load(thread.id)
        self.assertEqual([m.text for m in reloaded.messages], ["kept"])
        lines = (self.home / "logs" / f"{thread.id}.jsonl").read_bytes().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0])["text"], "kept")

    def test_save_setting_is_on(self) -> None:
        self.assertEqual(SETTINGS[0].key, "chat.save")
        self.assertIs(SETTINGS[0].default, True)
        self.assertEqual(SETTINGS[0].kind, "bool")


if __name__ == "__main__":
    unittest.main()
