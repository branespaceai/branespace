"""Validate the development runner's mounts and bounded cleanup without Docker."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tools.development import linux_native_rehearsal as runner

IMAGE = "sha256:" + "a" * 64


class LinuxNativeRehearsalTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.core = self.root / "core"
        self.plugin = self.root / "plugin"
        for path in (
            self.core / "branespace",
            self.core / "tests",
            self.core / "plugins",
            self.plugin / "plugins/provider.computer.local_linux",
            self.plugin / "tests/linux",
        ):
            path.mkdir(parents=True)
        for path in (
            "tools/repository/repository_paths.py",
            "pyproject.toml",
            "docs/vision/VISION.md",
        ):
            target = self.core / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("fixture")
        self.args = SimpleNamespace(
            core_root=self.core,
            plugin_root=None,
            plugin_import_root=None,
            test_root=None,
            tests=["tests.unit.fixture.TestCase.test_one"],
            timeout_seconds=120,
            probe=False,
            secret_service=False,
        )

    def command(self):
        return runner.container_command(
            self.args,
            docker="docker",
            image_id=IMAGE,
            purelib="/usr/local/lib/python3.14/site-packages",
            name="fixture",
        )

    def test_core_mounts_are_source_only_readonly_and_environment_is_closed(self):
        command = self.command()
        mounts = [command[index + 1] for index, value in enumerate(command) if value == "--mount"]
        self.assertEqual(len(mounts), 7)
        self.assertEqual(
            {mount.split("target=", 1)[1].removesuffix(",readonly") for mount in mounts},
            {
                "/core/branespace",
                "/core/tests",
                "/core/plugins",
                "/core/tools/repository/repository_paths.py",
                "/core/pyproject.toml",
                "/core/docs/vision/VISION.md",
                "/usr/local/lib/python3.14/site-packages/branespace",
            },
        )
        self.assertTrue(all(value.endswith(",readonly") for value in mounts))
        self.assertNotIn(str(self.root), mounts)
        for flag in (
            "--pull=never",
            "--init",
            "--network=none",
            "--user=65534:65534",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--pids-limit=128",
        ):
            self.assertIn(flag, command)
        self.assertEqual(json.loads(command[-1])["tests"], self.args.tests)
        self.assertEqual(json.loads(command[-1])["image_id"], IMAGE)
        self.assertNotIn("--privileged", command)
        self.assertEqual(command[-5:-2], ["-I", "-B", "-c"])

    def test_plugin_paths_are_explicit_and_cannot_escape_sources(self):
        self.args.plugin_root = self.plugin
        self.args.plugin_import_root = "plugins/provider.computer.local_linux"
        self.args.test_root = "tests/linux"
        config = json.loads(self.command()[-1])
        self.assertEqual(
            config["paths"],
            [
                "/candidate/tests/linux",
                "/candidate/plugins/provider.computer.local_linux",
                "/core",
            ],
        )
        self.args.test_root = "../core/tests"
        with self.assertRaises(ValueError):
            self.command()

    def test_flat_plugin_mounts_only_code_and_tests_not_repository_metadata(self):
        self.args.plugin_root = self.plugin
        self.args.plugin_import_root = "."
        self.args.test_root = "tests"
        for name in ("adapter.py", "plugin.json", ".env", "private.txt"):
            (self.plugin / name).write_text("fixture")
        (self.plugin / ".git").mkdir()
        (self.plugin / "provider_package").mkdir()
        (self.plugin / "provider_package/__init__.py").write_text("")
        (self.plugin / "tests/__init__.py").write_text("")
        command = self.command()
        mounts = [command[index + 1] for index, value in enumerate(command) if value == "--mount"]
        for name in ("adapter.py", "plugin.json", "provider_package"):
            self.assertTrue(any(f"target=/candidate/{name},readonly" in mount for mount in mounts))
        for name in (".git", ".env", "private.txt"):
            self.assertFalse(any(f"/candidate/{name}" in mount for mount in mounts))
        self.assertEqual(sum("target=/candidate/tests,readonly" in mount for mount in mounts), 1)

    def test_requires_explicit_tests_or_probe_and_bounded_deadline(self):
        for tests, probe, timeout in (
            ([], False, 10),
            (["test_one"], True, 10),
            (["discover -s tests"], False, 10),
            (["test_one"], False, 301),
        ):
            with self.subTest(tests=tests, probe=probe, timeout=timeout):
                self.args.tests, self.args.probe, self.args.timeout_seconds = tests, probe, timeout
                with self.assertRaises(ValueError):
                    self.command()

    def test_additional_plugin_data_is_explicit_readonly_source_without_links(self):
        self.args.plugin_root = self.plugin
        self.args.plugin_import_root = "."
        self.args.test_root = "tests"
        self.args.plugin_data_file = [
            "migrations/001.sql",
            "helper/main.mjs",
            "helper/package-lock.json",
            "pyproject.toml",
        ]
        for value in self.args.plugin_data_file:
            path = self.plugin / value
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("fixture")
        command = self.command()
        for value in self.args.plugin_data_file:
            self.assertTrue(any(f"target=/candidate/{value},readonly" in arg for arg in command))
        (self.plugin / "escape.mjs").symlink_to(self.plugin / "helper/main.mjs")
        for values in (
            ["../private.sql"],
            ["/private.sql"],
            [".secrets/key.mjs"],
            ["private.json"],
            ["escape.mjs"],
            ["migrations/./001.sql"],
            ["migrations/001.sql"] * 2,
            [f"{i}.sql" for i in range(33)],
        ):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.args.plugin_data_file = values
                self.command()

    def test_image_cannot_supply_an_arbitrary_package_mount_location(self):
        for purelib in ("/etc", "/usr/local/lib/python3.14/site-packages/../etc", "relative"):
            with self.subTest(purelib=purelib), self.assertRaises(ValueError):
                runner.container_command(
                    self.args, docker="docker", image_id=IMAGE, purelib=purelib, name="fixture"
                )

    def test_timeout_removes_only_its_own_container_and_returns_failure(self):
        calls = []

        def run(command, **kwargs):
            calls.append((command, kwargs))
            if command[1] == "image":
                return SimpleNamespace(stdout=IMAGE + "\n")
            if command[1] == "run" and command[-1].startswith("import sysconfig"):
                return SimpleNamespace(stdout="/usr/local/lib/python3.14/site-packages\n")
            if command[1] == "run":
                raise subprocess.TimeoutExpired(command, kwargs["timeout"])
            return SimpleNamespace(returncode=0)

        with (
            patch.object(runner.shutil, "which", return_value="docker"),
            patch.object(runner.subprocess, "run", side_effect=run),
        ):
            result = runner.main(["--image", IMAGE, "--core-root", str(self.core), "--probe"])
        self.assertEqual(result, 124)
        name = calls[2][0][calls[2][0].index("--name") + 1]
        self.assertEqual(calls[3][0], ["docker", "rm", "--force", name, name + "-probe"])
        self.assertEqual(calls[3][1]["timeout"], 10)


if __name__ == "__main__":
    unittest.main()
