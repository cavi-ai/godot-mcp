import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from godot_mcp import config


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.commands = self.root / "bin"
        self.commands.mkdir()
        self.templates = self.root / "templates"
        missing = self.root / "missing"
        defaults = {
            name: (missing, commands)
            for name, (_, commands) in config.EXECUTABLES.items()
        }
        for item in (
            patch.dict(os.environ, {"PATH": str(self.commands)}, clear=True),
            patch.dict(config.EXECUTABLES, defaults),
            patch("godot_mcp.config.export_templates", return_value=self.templates),
        ):
            item.start()
            self.addCleanup(item.stop)

    def command(self, name, body):
        path = self.commands / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)
        return path.resolve()

    def template(self, version):
        (self.templates / version).mkdir(parents=True)
        path = self.templates / version / config.WEB_TEMPLATE
        path.write_bytes(b"zip")
        return path.resolve()

    def test_installed_tools_are_found_without_configuration(self):
        godot = self.command("godot", "echo 4.7.2.stable.official.abc")
        chromium = self.command("chromium", "exit 0")
        node = self.command("node", "echo v26.14.0")
        template = self.template("4.7.2.stable")
        self.template("4.7.1.stable")
        self.template("4.7.20.stable")
        self.assertEqual(
            config.tools(),
            {
                config.GODOT: godot,
                config.TEMPLATE: template,
                config.CHROMIUM: chromium,
                config.NODE: node,
            },
        )
        with (
            patch.dict(os.environ, {config.NODE: str(self.root / "missing")}),
            self.assertRaisesRegex(ValueError, "set CAVI_NODE_BIN$"),
        ):
            config.tools()

    def test_linux_command_names_are_found(self):
        godot = self.command("godot4", "echo 4.7.2.stable.official.abc")
        node = self.command("nodejs", "echo v26.14.0")
        for name in ("google-chrome", "google-chrome-stable", "chromium-browser"):
            chromium = self.command(name, "exit 0")
            found = config.tools((config.GODOT, config.CHROMIUM, config.NODE))
            with self.subTest(name=name):
                self.assertEqual(list(found.values()), [godot, chromium, node])
            chromium.unlink()

    def test_status_reports_versions_and_fixes(self):
        self.command("godot", "echo 4.7.2.stable.official.abc")
        self.command("node", "echo v26.14.0")
        self.template("4.7.2.stable")
        found = config.status()
        self.assertEqual(found[config.NODE]["version"], "26.14.0")
        self.assertEqual(found[config.TEMPLATE]["version"], "4.7.2.stable")
        self.assertTrue(found[config.GODOT]["found"])
        self.assertEqual(
            found[config.CHROMIUM],
            {
                "found": False,
                "fix": "Install Chrome or Chromium, or set CAVI_CHROMIUM_BIN",
            },
        )
        with self.assertRaisesRegex(
            ValueError,
            "^Tools not found. Install Chrome or Chromium, or set CAVI_CHROMIUM_BIN$",
        ):
            config.tools()

    def test_missing_templates_name_the_editor_version(self):
        self.command("godot", "echo 4.7.2.stable.official.abc")
        self.assertEqual(
            config.fix(config.TEMPLATE),
            "Install the 4.7.2.stable export templates from Godot's Editor menu,"
            f" or set {config.TEMPLATE} to its {config.WEB_TEMPLATE}",
        )
