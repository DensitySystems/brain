"""A picture ask keeps one chat open and does not wait on one long call."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain_cli.contracts import (  # noqa: E402
    BrainError, Cancel, DoneEvent, FailedEvent, Message, Reply, StatusEvent, Thread,
)
from brain_cli.images import (  # noqa: E402
    FAILED, GENERATING, SLOW, ImageView, open_ask, picture_prompt, ready_line,
)
from brain_cli.hub.client import _image_view  # noqa: E402
from brain_cli.turns import Engine  # noqa: E402


class _Quiet:
    def prompt_limit(self) -> int:
        return 8000

    def chat(self, prompt: str, cancel: Cancel, on_text: object) -> Reply:
        raise AssertionError("chat should not run")


class _Pictures(_Quiet):
    def __init__(self, views: list[ImageView | BrainError], job_id: str = "job-1") -> None:
        self.views = list(views)
        self.job_id = job_id
        self.started: list[tuple[str, list[dict[str, str]]]] = []
        self.polled: list[str] = []
        self.chats = 0

    def chat(self, prompt: str, cancel: Cancel, on_text: object) -> Reply:
        self.chats += 1
        return Reply("ordinary")

    def start_image(self, prompt: str, messages: list[dict[str, str]], cancel: Cancel) -> str:
        self.started.append((prompt, messages))
        if isinstance(self.job_id, BrainError):
            raise self.job_id
        return self.job_id

    def poll_image(self, job_id: str, cancel: Cancel) -> ImageView:
        self.polled.append(job_id)
        item = self.views.pop(0)
        if isinstance(item, BrainError):
            raise item
        return item


def _run(backend: object, question: str, earlier: list[Message] | None = None, **kwargs: object) -> list[object]:
    events: list[object] = []
    messages = list(earlier or [])
    messages.append(Message("you", question))
    Engine(backend, sleep=lambda _seconds: None, **kwargs).run(  # type: ignore[arg-type]
        Thread("t", messages=messages),
        None,
        Cancel(),
        events.append,
        lambda _change: "yes",  # type: ignore[arg-type, return-value]
    )
    return events


class PictureAsk(unittest.TestCase):
    def test_ordinary_talk_is_not_a_picture(self) -> None:
        self.assertIsNone(picture_prompt("what is a mutex?"))
        self.assertEqual(
            picture_prompt("Make a picture of a red square on a white background."),
            "a red square on a white background",
        )
        self.assertEqual(picture_prompt("image: a red square"), "a red square")

    def test_the_chat_shows_generating_then_the_picture_and_the_reply(self) -> None:
        backend = _Pictures([
            ImageView("generating"),
            ImageView("ready", "Here is the image.", "/tmp/red-square.png"),
        ])
        earlier = [
            Message("you", "Remember the code word cedar-lane."),
            Message("brain", "ready"),
        ]
        events = _run(backend, "Make a picture of a red square.", earlier)
        self.assertEqual(backend.chats, 0)
        self.assertEqual(backend.started[0][0], "a red square")
        sent = backend.started[0][1]
        self.assertEqual(sent[0]["content"], "Remember the code word cedar-lane.")
        self.assertEqual(sent[1]["content"], "ready")
        self.assertIsInstance(events[0], StatusEvent)
        self.assertEqual(events[0].text, GENERATING)
        self.assertNotIsInstance(events[-1], FailedEvent)
        self.assertIsInstance(events[-1], DoneEvent)
        self.assertIn("/tmp/red-square.png", events[-1].reply.text)
        self.assertIn("Here is the image.", events[-1].reply.text)
        self.assertEqual(backend.polled, ["job-1", "job-1"])

    def test_a_failed_image_is_said_in_the_chat(self) -> None:
        events = _run(_Pictures([ImageView("failed")]), "image: a red square")
        self.assertIsInstance(events[-1], DoneEvent)
        self.assertEqual(events[-1].reply.text, FAILED)
        self.assertEqual(events[0].text, GENERATING)

    def test_a_slow_image_is_said_and_the_turn_ends(self) -> None:
        events = _run(_Pictures([ImageView("slow")]), "/image a red square")
        self.assertEqual(events[-1].reply.text, SLOW)

    def test_waiting_too_long_says_so_without_closing(self) -> None:
        events = _run(
            _Pictures([ImageView("generating")]),
            "Draw a picture of a red square",
            slow_after=0,
        )
        self.assertEqual(events[-1].reply.text, SLOW)
        self.assertIsInstance(events[0], StatusEvent)

    def test_without_a_picture_method_the_chat_still_answers(self) -> None:
        class Plain(_Quiet):
            def chat(self, prompt: str, cancel: Cancel, on_text: object) -> Reply:
                on_text("hello")  # type: ignore[operator]
                return Reply("hello", streamed=True)

        events = _run(Plain(), "Make a picture of a red square.")
        self.assertIsInstance(events[-1], DoneEvent)
        self.assertEqual(events[-1].reply.text, "hello")
        self.assertFalse(any(isinstance(event, StatusEvent) and event.text == GENERATING for event in events))

    def test_a_tool_result_becomes_a_view(self) -> None:
        job, view = _image_view({
            "result": {
                "content": [{"type": "text", "text": "{}"}],
                "structuredContent": {"job_id": "job-9", "state": "generating"},
            },
        })
        self.assertEqual(job, "job-9")
        self.assertEqual(view.state, "generating")
        _job, failed = _image_view({
            "result": {"content": [{"type": "text", "text": "no"}], "structuredContent": {"state": "nope"}},
        })
        self.assertEqual(failed.state, "failed")


class FileInChat(unittest.TestCase):
    def test_a_video_ready_line_names_the_file(self) -> None:
        text = ready_line(ImageView("ready", "", "/tmp/clip.mp4", "", "video", "job-v", ""))
        self.assertIn("File: /tmp/clip.mp4", text)
        self.assertIn("kind: video", text)
        self.assertIn("job_id: job-v", text)
        self.assertIn("This file stays in the chat for a follow-up.", text)
        self.assertNotIn("Image:", text)

    def test_a_failed_video_is_said_in_the_chat(self) -> None:
        events = _run(
            _Pictures([ImageView("failed", kind="video", error="encoder stopped")]),
            "image: a red square",
        )
        self.assertIn("The file failed.", events[-1].reply.text)
        self.assertIn("encoder stopped", events[-1].reply.text)

    def test_a_follow_up_uses_the_saved_file(self) -> None:
        class Remember(_Quiet):
            def __init__(self) -> None:
                self.prompts: list[str] = []

            def chat(self, prompt: str, cancel: Cancel, on_text: object) -> Reply:
                self.prompts.append(prompt)
                return Reply("brighter")

        backend = Remember()
        earlier = [
            Message("you", "Make a picture of a red square."),
            Message("brain", "Here is the image.\nImage: /tmp/red-square.png\nkind: image"),
        ]
        events = _run(backend, "make it brighter", earlier)
        self.assertEqual(events[-1].reply.text, "brighter")
        self.assertIn("/tmp/red-square.png", backend.prompts[0])
        self.assertIn("make it brighter", backend.prompts[0])

    def test_open_prints_the_path_when_it_cannot_show_the_file(self) -> None:
        self.assertFalse(open_ask("open"))
        self.assertTrue(open_ask("open it"))
        self.assertTrue(open_ask("open the video"))
        earlier = [Message("brain", "File: /tmp/does-not-exist.bin\nkind: video")]
        events = _run(_Quiet(), "open it", earlier)
        self.assertIn("Saved file: /tmp/does-not-exist.bin", events[-1].reply.text)
        self.assertIn("Could not open it from here.", events[-1].reply.text)

    def test_open_uses_the_saved_file(self) -> None:
        import tempfile
        from brain_cli import images

        opened: list[str] = []

        def fake_open(path: str) -> None:
            opened.append(path)

        with tempfile.NamedTemporaryFile() as handle:
            earlier = [Message("brain", f"Image: {handle.name}")]
            env = {key: value for key, value in os.environ.items() if key not in ("SSH_CONNECTION", "SSH_TTY")}
            with patch.dict(os.environ, env, clear=True), patch.object(images, "_open_with", fake_open):
                events = _run(_Quiet(), "open the picture", earlier)
        self.assertEqual(opened, [handle.name])
        self.assertEqual(events[-1].reply.text, f"Opened {handle.name}")


if __name__ == "__main__":
    unittest.main()
