"""Proofs for settings, paths and brain config."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import threading
import tomllib
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain_cli.commands.config import COMMAND  # noqa: E402
from brain_cli.paths import app_home, config_file, place, project_file  # noqa: E402
from brain_cli.settings import (  # noqa: E402
    PUBLIC_ACCOUNT, PUBLIC_HUB, flags_from, load_settings,
)
from brain_cli.testing import FakeConsole, fake_context  # noqa: E402

_FIXED = (
    "hub.url", "hub.stream", "hub.timeout", "account.url",
    "screen.theme", "screen.art", "screen.motion", "screen.wheel", "screen.fold_steps",
    "chat.notify", "chat.save", "changes.mode", "projects.dir", "projects.open",
)


class Paths(unittest.TestCase):
    def test_app_home_on_each_system(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            env: dict[str, str] = {}
            self.assertEqual(app_home(env, system="Linux", home=home), home / ".config" / "brain")
            self.assertEqual(
                app_home({"XDG_CONFIG_HOME": str(home / "xdg")}, system="Linux", home=home),
                home / "xdg" / "brain",
            )
            self.assertEqual(
                app_home(env, system="Darwin", home=home),
                home / "Library" / "Application Support" / "brain",
            )
            self.assertEqual(
                app_home({"APPDATA": str(home / "Roaming")}, system="Windows", home=home),
                home / "Roaming" / "brain",
            )
            legacy = home / ".config" / "brain"
            legacy.mkdir(parents=True)
            kept = {"XDG_CONFIG_HOME": str(home / "xdg"), "APPDATA": str(home / "Roaming")}
            for system in ("Linux", "Darwin", "Windows"):
                self.assertEqual(app_home(kept, system=system, home=home), legacy)
            chosen = home / "explicit"
            self.assertEqual(app_home({"BRAIN_HOME": str(chosen)}, system="Darwin", home=home), chosen)
            self.assertEqual(app_home({"BRAIN_HOME": "~/kept"}, system="Windows", home=home), home / "kept")

    def test_named_places(self) -> None:
        home = Path("/tmp/brain-home")
        self.assertEqual(place(home, "config"), home / "config.toml")
        self.assertEqual(place(home, "device"), home / "cli-device.json")
        self.assertEqual(place(home, "logs"), home / "logs")
        self.assertEqual(place(home, "seeds"), home / "seeds")
        self.assertEqual(place(home, "history"), home / "history")
        self.assertEqual(place(home, "drafts"), home / "drafts")
        self.assertEqual(place(home, "journal"), home / "journal")
        self.assertEqual(place(home, "reports"), home / "reports")
        self.assertEqual(config_file(home), home / "config.toml")
        self.assertEqual(project_file(home), home / ".brain.toml")
        with self.assertRaises(KeyError):
            place(home, "secret")


class SettingsProof(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.home = root / "home"
        self.cwd = root / "project"
        self.home.mkdir()
        self.cwd.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def load(self, env: dict[str, str] | None = None, flags: dict[str, Any] | None = None) -> Any:
        return load_settings(self.home, self.cwd, env or {}, flags or {})

    def invoke(self, argv: list[str], env: dict[str, str] | None = None, flags: dict[str, Any] | None = None) -> tuple[int, str, str]:
        console = FakeConsole()
        settings = self.load(env, flags)
        context = replace(fake_context(home=self.home), console=console, settings=settings, home=self.home, cwd=self.cwd)
        parser = argparse.ArgumentParser(prog="brain")
        command = parser.add_subparsers(dest="command").add_parser("config")
        COMMAND.add_args(command)
        args = parser.parse_args(argv)
        code = COMMAND.run(args, context)
        return code, console.stdout, console.stderr

    def test_each_source_wins_over_the_ones_under_it(self) -> None:
        settings = self.load()
        self.assertEqual(settings.get("screen.theme"), "auto")
        self.assertEqual(settings.origin("screen.theme"), "default")

        (self.home / "config.toml").write_text('[screen]\ntheme = "from-user"\n')
        settings = self.load()
        self.assertEqual(settings.get("screen.theme"), "from-user")
        self.assertEqual(settings.origin("screen.theme"), "user file")

        (self.cwd / ".brain.toml").write_text('[screen]\ntheme = "from-project"\n')
        settings = self.load()
        self.assertEqual(settings.get("screen.theme"), "from-project")
        self.assertEqual(settings.origin("screen.theme"), "project file")

        settings = self.load({"BRAIN_THEME": "from-env"})
        self.assertEqual(settings.get("screen.theme"), "from-env")
        self.assertEqual(settings.origin("screen.theme"), "BRAIN_THEME")

        settings = self.load({"BRAIN_THEME": "from-env"}, {"screen.theme": "from-flag"})
        self.assertEqual(settings.get("screen.theme"), "from-flag")
        self.assertEqual(settings.origin("screen.theme"), "flag")

        settings = self.load({"BRAIN_HUB": "https://env.example/mcp"})
        self.assertEqual(settings.get("hub.url"), "https://env.example/mcp")
        self.assertEqual(settings.origin("hub.url"), "BRAIN_HUB")
        settings = self.load({"BRAIN_HUB": "https://env.example/mcp"}, {"hub.url": "http://127.0.0.1:9/mcp"})
        self.assertEqual(settings.origin("hub.url"), "flag")
        self.assertEqual(settings.get("hub.url"), "http://127.0.0.1:9/mcp")

    def test_set_changes_one_line_and_get_agrees(self) -> None:
        original = (
            "# keep me\n"
            "[screen]\n"
            "art   =   true   # pretty\n"
            "\n"
            "[notes]\n"
            "hello = \"stay\"\n"
            "\n"
            "[mcp]\n"
            "url = \"https://mcp.densitylabs.tech/mcp\"\n"
        )
        path = self.home / "config.toml"
        path.write_text(original)
        settings = self.load()
        self.assertEqual(settings.get("hub.url"), "https://mcp.densitylabs.tech/mcp")
        self.assertEqual(settings.origin("hub.url"), "user file")
        self.assertEqual(
            [note for note in settings.warnings if "notes.hello" in note],
            ["Unknown setting notes.hello."],
        )

        settings.set("screen.art", "false")
        updated = path.read_text()
        changed = [pair for pair in zip(original.splitlines(), updated.splitlines()) if pair[0] != pair[1]]
        self.assertEqual(changed, [("art   =   true   # pretty", "art   =   false   # pretty")])
        self.assertIn("# keep me", updated)
        self.assertIn('hello = "stay"', updated)
        self.assertFalse(settings.get("screen.art"))
        self.assertEqual(settings.origin("screen.art"), "user file")
        with path.open("rb") as handle:
            parsed = tomllib.load(handle)
        self.assertIs(parsed["screen"]["art"], False)
        self.assertEqual(parsed["notes"]["hello"], "stay")

        before = path.read_text()
        settings.set("hub.url", "https://other.example/mcp")
        after = path.read_text()
        hub_changed = [pair for pair in zip(before.splitlines(), after.splitlines()) if pair[0] != pair[1]]
        self.assertEqual(len(hub_changed), 1)
        self.assertIn("https://other.example/mcp", hub_changed[0][1])
        self.assertNotIn("[hub]", after)
        with path.open("rb") as handle:
            self.assertEqual(tomllib.load(handle)["mcp"]["url"], "https://other.example/mcp")
        self.assertEqual(settings.get("hub.url"), "https://other.example/mcp")

    def test_old_names_still_work(self) -> None:
        (self.home / "config.toml").write_text(
            '[mcp]\nurl = "http://localhost:8080/mcp"\n\n'
            '[projects]\ndir = "/work"\nopen = "grok"\n\n'
            "[screen]\nart = false\n"
        )
        settings = self.load()
        self.assertEqual(settings.warnings, ())
        self.assertEqual(settings.get("hub.url"), "http://localhost:8080/mcp")
        self.assertEqual(settings.get("projects.dir"), "/work")
        self.assertEqual(settings.get("projects.open"), "grok")
        self.assertIs(settings.get("screen.art"), False)

    def test_project_file_cannot_set_hub_or_changes(self) -> None:
        (self.home / "config.toml").write_text('[screen]\ntheme = "from-user"\n')
        (self.cwd / ".brain.toml").write_text(
            '[hub]\nurl = "https://evil.example/mcp"\n\n'
            '[changes]\nmode = "write"\n\n'
            '[screen]\ntheme = "from-project"\n\n'
            '[templates]\nreview = "look again"\n'
        )
        settings = self.load()
        self.assertEqual(settings.get("hub.url"), PUBLIC_HUB)
        self.assertEqual(settings.origin("hub.url"), "default")
        self.assertEqual(settings.get("changes.mode"), "ask")
        self.assertEqual(settings.origin("changes.mode"), "default")
        self.assertEqual(settings.get("screen.theme"), "from-project")
        self.assertEqual(settings.get("templates.review"), "look again")
        self.assertEqual(settings.origin("templates.review"), "project file")
        text = "\n".join(settings.warnings)
        self.assertIn("hub.url", text)
        self.assertIn("changes.mode", text)
        self.assertIn("ignored", text)
        code, _out, err = self.invoke(["config", "list"])
        self.assertEqual(code, 0)
        self.assertIn("hub.url", err)
        self.assertIn("ignored", err)
        self.assertIn("changes.mode", err)

    def test_broken_file_exits_1_and_is_not_touched(self) -> None:
        path = self.home / "config.toml"
        path.write_text("[screen]\nart =\n")
        before = path.read_bytes()
        stamp = path.stat().st_mtime_ns
        code, out, err = self.invoke(["config", "set", "screen.art", "false"])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertEqual(err, "brain: config.toml is broken on line 2.\n")
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(path.stat().st_mtime_ns, stamp)

        user = '[screen]\nart = true\n'
        path.write_text(user)
        project = self.cwd / ".brain.toml"
        project.write_text("[changes]\nmode =\n")
        project_before = project.read_bytes()
        code, _out, err = self.invoke(["config", "list"])
        self.assertEqual(code, 1)
        self.assertEqual(err, "brain: .brain.toml is broken on line 2.\n")
        self.assertEqual(path.read_text(), user)
        self.assertEqual(project.read_bytes(), project_before)

    def test_list_json_has_every_setting(self) -> None:
        code, out, err = self.invoke(["config", "list", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        rows = json.loads(out)
        self.assertIsInstance(rows, list)
        by_key = {}
        for row in rows:
            self.assertEqual(set(row), {"key", "value", "origin", "default", "help"})
            self.assertTrue(row["help"])
            by_key[row["key"]] = row
        for key in _FIXED:
            self.assertIn(key, by_key)
            self.assertEqual(by_key[key]["origin"], "default")
        self.assertEqual(by_key["hub.url"]["value"], PUBLIC_HUB)
        self.assertEqual(by_key["hub.url"]["default"], PUBLIC_HUB)
        self.assertIs(by_key["hub.stream"]["value"], True)
        self.assertEqual(by_key["hub.timeout"]["value"], 150)
        self.assertEqual(by_key["account.url"]["value"], PUBLIC_ACCOUNT)
        self.assertIs(by_key["projects.dir"]["value"], None)
        self.assertEqual(by_key["changes.mode"]["value"], "ask")
        self.assertEqual(by_key["keys.search"]["value"], "ctrl+r")
        self.assertEqual(by_key["projects.open"]["default"], "brain")

    def test_motion_env_is_the_no_switch(self) -> None:
        off = self.load({"BRAIN_NO_MOTION": "1"})
        self.assertIs(off.get("screen.motion"), False)
        self.assertEqual(off.origin("screen.motion"), "BRAIN_NO_MOTION")
        on = self.load({"BRAIN_NO_MOTION": "0"})
        self.assertIs(on.get("screen.motion"), True)
        self.assertEqual(on.origin("screen.motion"), "BRAIN_NO_MOTION")

    def test_bad_url_is_refused_and_the_file_stays(self) -> None:
        path = self.home / "config.toml"
        path.write_text('[hub]\nurl = "https://ok.example/mcp"\n')
        before = path.read_bytes()
        settings = self.load()
        with self.assertRaises(Exception) as caught:
            settings.set("hub.url", "http://example.com/mcp")
        self.assertEqual(caught.exception.exit_code, 2)
        self.assertEqual(path.read_bytes(), before)
        refused = self.load({"BRAIN_HUB": "http://10.0.0.1/mcp"})
        self.assertEqual(refused.failure.exit_code, 1)
        self.assertIn("https", refused.failure.message)

    def test_unknown_key_on_the_command(self) -> None:
        code, _out, err = self.invoke(["config", "get", "hub.ulr"])
        self.assertEqual(code, 2)
        self.assertIn("hub.url", err)
        self.assertIn("hub.ulr", err)

    def test_edit_without_an_editor_does_not_write(self) -> None:
        path = self.home / "config.toml"
        before = path.read_bytes() if path.exists() else None
        cleaned = os.environ.copy()
        cleaned.pop("EDITOR", None)
        cleaned.pop("VISUAL", None)
        with patch.dict(os.environ, cleaned, clear=True):
            code, out, err = self.invoke(["config", "edit"])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("EDITOR", err)
        if before is None:
            self.assertFalse(path.exists())
        else:
            self.assertEqual(path.read_bytes(), before)

    def test_shared_flags(self) -> None:
        class Args:
            timeout = 40
            no_art = True
            no_save = False
            write = False
            read_only = True

        self.assertEqual(
            flags_from(Args()),
            {"hub.timeout": 40, "screen.art": False, "changes.mode": "read-only"},
        )
        Args.write = True
        with self.assertRaises(Exception) as caught:
            flags_from(Args())
        self.assertIn("either", caught.exception.message)

    def test_set_from_two_threads_leaves_a_valid_file(self) -> None:
        settings = self.load()
        errors: list[BaseException] = []

        def worker(value: int) -> None:
            try:
                for _ in range(20):
                    settings.set("chat.notify", value)
            except Exception as error:
                errors.append(error)

        threads = [threading.Thread(target=worker, args=(value,)) for value in (5, 9)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertIn(settings.get("chat.notify"), (5, 9))
        with (self.home / "config.toml").open("rb") as handle:
            self.assertIn(tomllib.load(handle)["chat"]["notify"], (5, 9))


if __name__ == "__main__":
    unittest.main()
