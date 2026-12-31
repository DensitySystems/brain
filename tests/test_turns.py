"""Proof for a turn. Lane 03."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain_cli.contracts import (  # noqa: E402
    BrainError,
    Cancel,
    Change,
    DoneEvent,
    FailedEvent,
    Message,
    Reply,
    ResetEvent,
    StatusEvent,
    StepEvent,
    TextEvent,
    Thread,
)
from brain_cli.notes import forget  # noqa: E402
from brain_cli.turns import MAX_STEPS, Engine  # noqa: E402

KEY = "dcli_" + ("b" * 43)


class Folder:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.applied: list[str] = []

    def resolve(self, raw: str) -> Path | None:
        text = raw.strip().replace("\\", "/")
        while text.startswith("./"):
            text = text[2:]
        if text in ("", "."):
            return self.root
        path = Path(text)
        if path.is_absolute() or ".." in path.parts or any(part.startswith(".") for part in path.parts):
            return None
        target = (self.root / path).resolve()
        try:
            target.relative_to(self.root.resolve())
        except ValueError:
            return None
        return target

    def files(self) -> list[str]:
        rows = []
        for path in sorted(self.root.rglob("*")):
            rel = path.relative_to(self.root)
            if any(part.startswith(".") for part in rel.parts):
                continue
            if path.is_file():
                rows.append(rel.as_posix())
        return rows

    def read(self, raw: str) -> str:
        path = self.resolve(raw)
        if path is None or not path.is_file():
            raise BrainError("usage", f"No file {raw}.")
        return path.read_text(encoding="utf-8")

    def apply(self, change: Change) -> None:
        path = self.resolve(change.path)
        if path is None:
            raise BrainError("usage", "That path is outside the folder or hidden.")
        current = path.read_text(encoding="utf-8") if path.is_file() else None
        if change.old is not None and current != change.old:
            raise BrainError("refused", f"{change.path} changed since it was read.")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(change.new if change.new is not None else "", encoding="utf-8")
        self.applied.append(change.path)

    def undo(self) -> list[Change]:
        return []


class Script:
    """One answer per call, each answer split into the pieces given.

    A round may be a BrainError, which is raised instead of streaming.
    """

    def __init__(self, rounds: list[list[str] | BrainError], limit: int = 8000) -> None:
        self.rounds = list(rounds)
        self.limit = limit
        self.prompts: list[str] = []

    def prompt_limit(self) -> int:
        return self.limit

    def chat(self, prompt: str, cancel: Cancel, on_text: object) -> Reply:
        self.prompts.append(prompt)
        item = self.rounds.pop(0) if self.rounds else ["ok"]
        if isinstance(item, BrainError):
            raise item
        for piece in item:
            if cancel.cancelled:
                raise BrainError("refused", "Stopped.")
            on_text(piece)  # type: ignore[operator]
        return Reply("".join(item), streamed=True)


def file_reply(kind: str, path: str, body: str) -> str:
    return f"TOOL {kind} {path}\n<<<FILE>>>\n{body}\n<<<END>>>"


class TurnTests(unittest.TestCase):
    def setUp(self) -> None:
        forget()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.folder = Folder(self.root)
        self.addCleanup(self.tmp.cleanup)

    def test_a_plain_answer_streams_and_ends_once(self) -> None:
        text = "hello there"
        events = self._run(Script([[ch for ch in text]]))
        shown = "".join(event.text for event in events if isinstance(event, TextEvent))
        self.assertEqual(shown, text)
        self.assertEqual(_terminals(events), ["done"])
        self.assertIsInstance(events[-1], DoneEvent)
        self.assertEqual(events[-1].reply.text, text)

    def test_a_tool_line_split_anywhere_never_reaches_the_person(self) -> None:
        secret = "SECRET-BODY"
        (self.root / "a.py").write_text("print(1)\n", encoding="utf-8")
        reply = f"See.\nTOOL read a.py\n<<<FILE>>>\n{secret}\n<<<END>>>\n"
        # The body markers are not a real read; the read is the line above them.
        # A raw file body must stay hidden even when the model sends one.
        for cut in range(len(reply) + 1):
            events = self._run(Script([[reply[:cut], reply[cut:]], ["done"]]))
            shown = "".join(event.text for event in events if isinstance(event, TextEvent))
            self.assertNotIn("TOOL", shown, cut)
            self.assertNotIn(secret, shown, cut)
            self.assertNotIn("<<<FILE>>>", shown, cut)
            self.assertNotIn("print(1)", shown, cut)
            self.assertTrue(any(isinstance(event, ResetEvent) for event in events), cut)
            self.assertEqual(_terminals(events), ["done"])

    def test_one_character_pieces_hide_the_tool_line(self) -> None:
        (self.root / "a.py").write_text("BODY\n", encoding="utf-8")
        reply = "Look.\n```\nTOOL read a.py\n```\n"
        backend = Script([[*reply], ["The file is short."]])
        events = self._run(backend)
        shown = [event.text for event in events if isinstance(event, TextEvent)]
        self.assertFalse(any("TOOL" in text for text in shown))
        self.assertIn("BODY", backend.prompts[1])
        self.assertEqual(_terminals(events), ["done"])
        self.assertTrue(any(isinstance(event, StepEvent) and event.text.startswith("read ") for event in events))
        self.assertTrue(any(isinstance(event, ResetEvent) for event in events))
        self.assertEqual(events[-1].reply.text, "The file is short.")

    def test_a_fence_cut_in_half_still_runs_the_step(self) -> None:
        (self.root / "a.py").write_text("FENCE-BODY", encoding="utf-8")
        first, second = "Look.\n`", "`\nTOOL read a.py\n```\n"
        backend = Script([[first, second], ["ok"]])
        events = self._run(backend)
        shown = "".join(event.text for event in events if isinstance(event, TextEvent))
        self.assertNotIn("TOOL", shown)
        self.assertNotIn("FENCE-BODY", shown)
        self.assertIn("FENCE-BODY", backend.prompts[1])
        self.assertEqual(len(backend.prompts), 2)
        self.assertTrue(any(isinstance(event, ResetEvent) for event in events))

    def test_a_sentence_before_the_tool_still_runs_it(self) -> None:
        (self.root / "a.py").write_text("SENTENCE-BODY", encoding="utf-8")
        backend = Script([["I will read it.\n", "TOOL read a.py\n"], ["Read it."]])
        events = self._run(backend)
        self.assertTrue(any(isinstance(event, ResetEvent) for event in events))
        self.assertTrue(any(isinstance(event, StepEvent) and "a.py" in event.text for event in events))
        self.assertIn("SENTENCE-BODY", backend.prompts[1])
        self.assertNotIn("TOOL", "".join(event.text for event in events if isinstance(event, TextEvent)))
        self.assertEqual(events[-1].reply.text, "Read it.")

    def test_three_reads_cost_one_call(self) -> None:
        for name, body in (("a.py", "AAA"), ("b.py", "BBB"), ("c.py", "CCC")):
            (self.root / name).write_text(body, encoding="utf-8")
        reply = "TOOL read a.py\nTOOL read b.py\nTOOL read c.py\n"
        pieces = [reply[index : index + 3] for index in range(0, len(reply), 3)]
        backend = Script([pieces, ["all three"]])
        events = self._run(backend)
        self.assertEqual(len(backend.prompts), 2)
        for body in ("AAA", "BBB", "CCC"):
            self.assertIn(body, backend.prompts[1])
            self.assertNotIn(body, "".join(event.text for event in events if isinstance(event, TextEvent)))
        reads = [event.text for event in events if isinstance(event, StepEvent)]
        self.assertEqual(reads, ["read a.py", "read b.py", "read c.py"])
        self.assertEqual(_terminals(events), ["done"])

    def test_a_change_ends_the_batch(self) -> None:
        (self.root / "a.py").write_text("AAA", encoding="utf-8")
        (self.root / "c.py").write_text("CCC", encoding="utf-8")
        reply = "TOOL read a.py\n" + file_reply("write", "b.py", "BBB") + "\nTOOL read c.py\n"
        backend = Script([[reply], ["done"]])
        events = self._run(backend, approve="yes")
        self.assertEqual(self.folder.applied, ["b.py"])
        self.assertIn("AAA", backend.prompts[1])
        self.assertNotIn("CCC", backend.prompts[1])
        self.assertEqual((self.root / "b.py").read_text(encoding="utf-8"), "BBB\n")
        self.assertEqual(_terminals(events), ["done"])

    def test_listing_forever_stops_at_the_step_limit(self) -> None:
        backend = Script([["TOOL list .\n"] for _ in range(MAX_STEPS + 5)])
        events = self._run(backend)
        self.assertEqual(_terminals(events), ["failed"])
        self.assertIsInstance(events[-1], FailedEvent)
        self.assertEqual(events[-1].error.code, "steps")
        self.assertIn(str(MAX_STEPS), events[-1].error.message)
        self.assertEqual(len(backend.prompts), MAX_STEPS)
        self.assertEqual(sum(isinstance(event, StepEvent) for event in events), MAX_STEPS)

    def test_the_same_refused_change_twice_ends_the_turn(self) -> None:
        reply = file_reply("write", "a.txt", "one")
        backend = Script([[reply], [reply], ["should not be asked"]])
        events = self._run(backend, approve="no")
        self.assertEqual(self.folder.applied, [])
        self.assertFalse((self.root / "a.txt").exists())
        self.assertEqual(_terminals(events), ["failed"])
        self.assertEqual(events[-1].error.code, "refused")
        self.assertEqual(len(backend.prompts), 2)
        self.assertIn("was not written", backend.prompts[1])

    def test_a_different_change_can_be_refused_once_each(self) -> None:
        first = file_reply("write", "a.txt", "one")
        second = file_reply("write", "b.txt", "two")
        backend = Script([[first], [second], ["ok"]])
        events = self._run(backend, approve="no")
        self.assertEqual(_terminals(events), ["done"])
        self.assertEqual(self.folder.applied, [])
        self.assertEqual(len(backend.prompts), 3)

    def test_write_needs_a_whole_read_and_replace_needs_one_match(self) -> None:
        (self.root / "a.txt").write_text("alpha\nbeta\nalpha\n", encoding="utf-8")
        # A range is not the whole file, so the write is refused by the tool.
        ranged = "TOOL read a.txt#1-1\n" + file_reply("write", "a.txt", "nope")
        backend = Script([[ranged], ["stuck"]])
        events = self._run(backend, approve="yes")
        self.assertEqual((self.root / "a.txt").read_text(encoding="utf-8"), "alpha\nbeta\nalpha\n")
        self.assertTrue(any(isinstance(event, StepEvent) and event.failed for event in events))
        # Two matches change nothing and say how many.
        (self.root / "a.txt").write_text("alpha\nbeta\nalpha\n", encoding="utf-8")
        replace = "TOOL replace a.txt\n<<<OLD>>>\nalpha\n<<<NEW>>>\nomega\n<<<END>>>"
        backend = Script([[replace], ["no"]])
        events = self._run(backend, approve="yes")
        self.assertIn("Found 2 matches", backend.prompts[1])
        self.assertEqual(self.folder.applied, [])
        # One match, after a whole read, writes.
        (self.root / "a.txt").write_text("alpha\nbeta\n", encoding="utf-8")
        once = "TOOL read a.txt\nTOOL replace a.txt\n<<<OLD>>>\nalpha\n<<<NEW>>>\nomega\n<<<END>>>"
        # replace ends the batch, so the read before it runs and the replace runs.
        backend = Script([[once], ["yes"]])
        events = self._run(backend, approve="yes")
        self.assertEqual((self.root / "a.txt").read_text(encoding="utf-8"), "omega\nbeta\n")
        self.assertEqual(_terminals(events), ["done"])

    def test_every_ending_is_exactly_one_terminal_event(self) -> None:
        (self.root / "a.txt").write_text("keep", encoding="utf-8")
        cases = [
            (Script([["just words"]]), "yes", "done"),
            (Script([BrainError("busy", "Brain is busy.", "Try again in a moment.", retry=True)]), "yes", "failed"),
            (Script([["TOOL read missing.txt\n"], ["could not"]]), "yes", "done"),
            (Script([[file_reply("write", "new.txt", "x")], ["after no"]]), "no", "done"),
            (Script([[""]]), "yes", "failed"),
        ]
        for backend, answer, kind in cases:
            events = self._run(backend, approve=answer)
            self.assertEqual(_terminals(events), [kind])
            self.assertEqual(sum(isinstance(event, (DoneEvent, FailedEvent)) for event in events), 1)

    def test_a_huge_question_fails_once_as_too_long(self) -> None:
        backend = Script([["no"]], limit=500)
        events = self._run(backend, question="q" * 5000)
        self.assertEqual(backend.prompts, [])
        self.assertEqual(_terminals(events), ["failed"])
        self.assertEqual(events[-1].error.code, "too_long")
        self.assertIn("5,000", events[-1].error.message)

    def test_a_key_in_the_reply_is_removed(self) -> None:
        reply = f"the key is {KEY} thanks"
        for cut in range(len(reply) + 1):
            events = self._run(Script([[reply[:cut], reply[cut:]]]))
            blob = "".join(event.text for event in events if isinstance(event, TextEvent))
            blob += events[-1].reply.text
            self.assertNotIn(KEY, blob)
            self.assertNotIn("dcli_", blob)
            self.assertIn("thanks", events[-1].reply.text)
        # A key inside a file body must not land on disk either.
        planted = file_reply("write", "out.txt", f"before {KEY} after")
        events = self._run(Script([[planted], ["ok"]]), approve="yes")
        self.assertNotIn(KEY, (self.root / "out.txt").read_text(encoding="utf-8"))
        self.assertEqual(_terminals(events), ["done"])

    def test_cancel_between_events_writes_nothing_more(self) -> None:
        (self.root / "a.py").write_text("A", encoding="utf-8")
        rounds = [
            ["I will.\n", "TOOL read a.py\n"],
            [file_reply("write", "one.txt", "1")],
            [file_reply("write", "two.txt", "2")],
            ["done"],
        ]
        baseline_backend = Script([list(round_) for round_ in rounds])
        baseline = self._run(baseline_backend, approve="yes")
        self.assertEqual(self.folder.applied, ["one.txt", "two.txt"])
        self.assertGreaterEqual(len(baseline), 2)
        self.folder.applied.clear()
        for path in ("one.txt", "two.txt"):
            (self.root / path).unlink()
        for stop in range(1, len(baseline)):
            self.folder.applied.clear()
            for path in ("one.txt", "two.txt"):
                target = self.root / path
                if target.exists():
                    target.unlink()
            backend = Script([list(round_) for round_ in rounds])
            cancel = Cancel()
            seen: list[object] = []

            def emit(event: object, stop: int = stop) -> None:
                seen.append(event)
                if len(seen) == stop:
                    cancel.cancel()

            Engine(backend).run(self._thread(), self.folder, cancel, emit, lambda _change: "yes")
            self.assertEqual(sum(isinstance(event, (DoneEvent, FailedEvent)) for event in seen), 1, stop)
            if not isinstance(seen[stop - 1], (DoneEvent, FailedEvent)):
                self.assertIsInstance(seen[-1], FailedEvent, stop)
                self.assertEqual(seen[-1].error.message, "Stopped.")  # type: ignore[attr-defined]
                self.assertTrue(all(not isinstance(event, DoneEvent) for event in seen), stop)
            self.assertLessEqual(len(self.folder.applied), 2)
            if "two.txt" in self.folder.applied:
                self.assertIn("one.txt", self.folder.applied)

    def test_cancel_inside_approval_does_not_write(self) -> None:
        cancel = Cancel()

        def approve(change: Change) -> str:
            cancel.cancel()
            return "yes"

        events: list[object] = []
        Engine(Script([[file_reply("write", "a.txt", "x")], ["no"]])).run(
            self._thread(), self.folder, cancel, events.append, approve
        )
        self.assertEqual(self.folder.applied, [])
        self.assertFalse((self.root / "a.txt").exists())
        self.assertEqual(_terminals(events), ["failed"])

    def test_notes_are_announced_once_and_the_file_stays(self) -> None:
        original = "Use short names.\n"
        (self.root / "BRAIN.md").write_text(original, encoding="utf-8")
        first = self._run(Script([["ok"]]))
        second = self._run(Script([["ok"]]))
        self.assertTrue(any(isinstance(event, StatusEvent) and "change no setting" in event.text for event in first))
        self.assertFalse(any(isinstance(event, StatusEvent) for event in second))
        self.assertEqual((self.root / "BRAIN.md").read_text(encoding="utf-8"), original)

    def test_a_denied_tool_does_not_run(self) -> None:
        backend = Script([["TOOL run_terminal_command ls\n"], ["no"]])
        events = self._run(backend)
        self.assertTrue(any(isinstance(event, StepEvent) and event.failed for event in events))
        self.assertIn("denied", backend.prompts[1])
        self.assertNotIn("TOOL", "".join(event.text for event in events if isinstance(event, TextEvent)))

    def _run(self, backend: Script | object, approve: str = "yes", question: str = "please") -> list[object]:
        events: list[object] = []
        Engine(backend).run(  # type: ignore[arg-type]
            self._thread(question),
            self.folder,
            Cancel(),
            events.append,
            lambda _change: approve,  # type: ignore[arg-type, return-value]
        )
        return events

    def _thread(self, question: str = "please") -> Thread:
        return Thread("t", messages=[Message("you", question)])

def _terminals(events: list[object]) -> list[str]:
    kinds = []
    for event in events:
        if isinstance(event, DoneEvent):
            kinds.append("done")
        elif isinstance(event, FailedEvent):
            kinds.append("failed")
    return kinds


if __name__ == "__main__":
    unittest.main()
