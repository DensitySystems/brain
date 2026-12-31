"""Proof for prompts and project notes. Lane 03."""

import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain_cli.contracts import BrainError, Message, Thread  # noqa: E402
from brain_cli.notes import CAP, first_open, forget, read  # noqa: E402
from brain_cli.prompt import build  # noqa: E402


class Folder:
    def __init__(self, root: Path) -> None:
        self.root = root

    def resolve(self, raw: str) -> Path | None:
        path = Path(raw)
        if path.is_absolute() or ".." in path.parts:
            return None
        return self.root / raw

    def files(self) -> list[str]:
        return sorted(path.relative_to(self.root).as_posix() for path in self.root.rglob("*") if path.is_file())

    def read(self, raw: str) -> str:
        path = self.root / raw
        if not path.is_file():
            raise BrainError("usage", f"No file {raw}.")
        return path.read_text(encoding="utf-8")

    def apply(self, change: object) -> None:
        raise AssertionError("a prompt does not write")

    def undo(self) -> list[object]:
        return []


class PromptTests(unittest.TestCase):
    def setUp(self) -> None:
        forget()

    def test_latest_message_stays_whole_for_random_threads(self) -> None:
        rng = random.Random(231)
        roles = ("you", "brain", "note", "step", "error")
        for _ in range(100):
            limit = rng.randint(1, 12000)
            messages = []
            for index in range(rng.randint(0, 24)):
                role = rng.choice(roles)
                body = "".join(rng.choice("abc \n") for _ in range(rng.randint(0, 400)))
                token = f"[[H{index:04d}]]" if role in ("you", "brain", "note") else ""
                messages.append(Message(role, token + body))
            if rng.random() < 0.85:
                messages.append(Message("you", "[[LATEST]]" + "".join(rng.choice("abc") for _ in range(rng.randint(0, 900)))))
            thread = Thread("t", messages=messages)
            steps = [f"[[S{n}]]" + ("z" * rng.randint(0, 3000)) for n in range(rng.randint(0, 4))]
            last = next((i for i in range(len(messages) - 1, -1, -1) if messages[i].role == "you"), -1)
            latest = messages[last].text if last >= 0 else ""
            try:
                prompt = build(thread, None, steps, limit)
            except BrainError as error:
                self.assertEqual(error.code, "too_long")
                self.assertIn("Send a file with -f", error.hint)
                said, fit = _too_long(error.message)
                self.assertEqual(said, len(latest))
                self.assertGreater(len(latest), fit)
                shrunk = list(messages)
                if last >= 0:
                    shrunk[last] = Message("you", latest[:fit])
                try:
                    again = build(Thread("t", messages=shrunk), None, steps, limit)
                except BrainError as again_error:
                    self.assertEqual(fit, 0)
                    self.assertEqual(again_error.code, "too_long")
                else:
                    self.assertLessEqual(len(again.text), limit)
                    self.assertEqual(again.used, len(again.text))
                    if fit:
                        self.assertIn("user: " + latest[:fit], again.text)
                continue
            self.assertLessEqual(len(prompt.text), limit)
            self.assertEqual(prompt.used, len(prompt.text))
            self.assertGreaterEqual(prompt.left_out, 0)
            if latest:
                self.assertIn("user: " + latest, prompt.text)
            if last < 0:
                self.assertEqual(prompt.left_out, 0)
                continue
            history = [msg for msg in messages[:last] if msg.role in ("you", "brain", "note")]
            missing = [msg for msg in history if msg.text[:9] not in prompt.text]
            self.assertEqual(prompt.left_out, len(missing), prompt.text[:200])

    def test_newest_earlier_message_is_kept_ahead_of_an_older_one(self) -> None:
        mid = Message("brain", "MIDTOKEN " + ("m" * 40))
        old = Message("you", "OLDTOKEN " + ("o" * 40))
        latest = Message("you", "LATESTTOKEN")
        small = build(Thread("t", messages=[mid, latest]), None, [], 100_000)
        full = build(Thread("t", messages=[old, mid, latest]), None, [], small.used)
        self.assertIn("LATESTTOKEN", full.text)
        self.assertIn("MIDTOKEN", full.text)
        self.assertNotIn("OLDTOKEN", full.text)
        self.assertEqual(full.left_out, 1)
        self.assertLessEqual(full.used, small.used)

    def test_newest_step_stays_whole_and_the_older_step_goes(self) -> None:
        latest = Message("you", "ask")
        steps = ["OLDSTEP " + ("y" * 4000), "NEWSTEP whole"]
        roomy = build(Thread("t", messages=[latest]), None, ["NEWSTEP whole"], 100_000)
        packed = build(Thread("t", messages=[latest]), None, steps, roomy.used)
        self.assertIn("NEWSTEP whole", packed.text)
        self.assertNotIn("OLDSTEP", packed.text)
        self.assertLessEqual(packed.used, roomy.used)

    def test_notes_are_capped_shown_once_and_do_not_change_the_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            original = "n" * (CAP + 50)
            path = root / "BRAIN.md"
            path.write_text(original, encoding="utf-8")
            self.assertEqual(read(root), "n" * CAP)
            self.assertEqual(path.read_text(encoding="utf-8"), original)
            self.assertIn("change no setting", first_open(root))
            self.assertEqual(first_open(root), "")
            self.assertEqual(path.read_text(encoding="utf-8"), original)
            folder = Folder(root)
            prompt = build(Thread("t", messages=[Message("you", "hello")]), folder, [], 8000)
            self.assertIn("n" * CAP, prompt.text)
            self.assertNotIn("n" * (CAP + 1), prompt.text)
            self.assertIn("user: hello", prompt.text)
            self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_an_attached_file_is_kept_ahead_of_older_chat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "note.txt").write_text("ATTACHED-BODY", encoding="utf-8")
            folder = Folder(root)
            thread = Thread("t", messages=[Message("you", "see @note.txt please")])
            prompt = build(thread, folder, [], 8000)
            self.assertIn("ATTACHED-BODY", prompt.text)
            self.assertIn("user: see @note.txt please", prompt.text)
            bare = build(thread, folder, [], 8000)
            tight = build(
                Thread("t", messages=[Message("brain", "OLDCHAT " + ("q" * 500)), Message("you", "see @note.txt")]),
                folder,
                [],
                bare.used,
            )
            self.assertIn("ATTACHED-BODY", tight.text)
            self.assertNotIn("OLDCHAT", tight.text)

    def test_a_line_range_attachment_is_only_those_lines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "lines.txt").write_text("one\ntwo\nthree\nfour\n", encoding="utf-8")
            prompt = build(
                Thread("t", messages=[Message("you", "look at @lines.txt#2-3")]),
                Folder(root),
                [],
                8000,
            )
            self.assertIn("two\nthree", prompt.text)
            self.assertNotIn("four", prompt.text)


def _too_long(message: str) -> tuple[int, int]:
    import re

    match = re.search(r"That is ([0-9,]+) characters\. Brain takes ([0-9,]+) here\.", message)
    if match is None:
        raise AssertionError(message)
    return int(match.group(1).replace(",", "")), int(match.group(2).replace(",", ""))


if __name__ == "__main__":
    unittest.main()
