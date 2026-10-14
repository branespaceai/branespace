import hashlib
import json
import os
import platform
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.web_shell.distribution import desktop_app


class DesktopAppPackagingTests(unittest.TestCase):
    def root(self):
        return Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_runtime_links_must_be_relocatable_and_contained(self):
        root = self.root()
        runtime = root / "runtime"
        runtime.mkdir(mode=0o700)
        (runtime / "python3.14").write_text("runtime")
        link = runtime / "python3"
        link.symlink_to("python3.14")
        desktop_app.check_runtime_tree(runtime)
        for target in (root / "runtime/python3.14", Path("../outside")):
            link.unlink()
            link.symlink_to(target)
            with self.assertRaises((desktop_app.AppBuildError, FileNotFoundError)):
                desktop_app.check_runtime_tree(runtime)

    def test_prepared_runtime_cannot_be_combined_with_different_starter_requirements(self):
        root = self.root()
        runtime = root / "runtime"
        runtime.mkdir(mode=0o700)
        resources = root / "resources"
        resources.mkdir(mode=0o700)
        starter = resources / "starter-plugins.json"
        starter.write_bytes(b"starter inventory")
        marker = runtime / "desktop-runtime.json"
        marker.write_text(
            json.dumps(
                {
                    "schema": "branespace.desktop_runtime_preparation.v1",
                    "release_qualified": False,
                    "starter_inventory_sha256": hashlib.sha256(starter.read_bytes()).hexdigest(),
                }
            )
        )
        marker.chmod(0o600)
        starter.chmod(0o600)
        desktop_app.check_prepared_starter_inventory(runtime, resources)
        starter.write_bytes(b"different requirements")
        with self.assertRaisesRegex(desktop_app.AppBuildError, "inputs differ"):
            desktop_app.check_prepared_starter_inventory(runtime, resources)

    def test_fifo_and_hardlink_are_rejected(self):
        runtime = self.root()
        path = runtime / "entry"
        os.mkfifo(path, 0o600)
        with self.assertRaises(desktop_app.AppBuildError):
            desktop_app.check_runtime_tree(runtime)
        path.unlink()
        path.write_text("binary")
        os.link(path, runtime / "alias")
        with self.assertRaises(desktop_app.AppBuildError):
            desktop_app.check_runtime_tree(runtime)

    def test_existing_app_is_never_overwritten(self):
        root = self.root()
        app = root / "Branespace.app"
        app.mkdir()
        sentinel = app / "existing"
        sentinel.write_text("preserve")
        with self.assertRaises(desktop_app.AppBuildError):
            desktop_app.build_app(
                runtime=root / "runtime",
                release=root / "release",
                expected_digest="",
                output=app,
                plugin_sources=(),
            )
        self.assertEqual(sentinel.read_text(), "preserve")

    def test_bundle_verification_uses_its_own_isolated_interpreter(self):
        root = self.root()
        workspace = root / ("deep-build-directory-" * 8)
        app = workspace / "Branespace.app"
        with patch.object(
            desktop_app,
            "_run",
            side_effect=[platform.machine().encode(), b"{}", b'{"state":"verified"}'],
        ) as run:
            desktop_app.verify_app(app, environment={"HOME": str(root)}, workspace=workspace)
        command = run.call_args.args[0]
        self.assertEqual(
            command[:5],
            [
                str(app / "Contents/Resources/runtime/bin/python3.14"),
                "-I",
                "-B",
                "-m",
                "branespace",
            ],
        )
        self.assertNotIn("PYTHONPATH", run.call_args.kwargs["environment"])
        unused_home = Path(command[command.index("--home") + 1])
        self.assertFalse(unused_home.is_relative_to(workspace))
        self.assertLessEqual(len(os.fsencode(unused_home / "config/installed-runtime.sock")), 103)
        self.assertFalse(unused_home.parent.exists())

    def test_incomplete_release_cannot_be_reported_as_verified(self):
        root = self.root()
        for response in ({"state": "needs_attention"}, {"state": "verified", "extra": True}):
            with (
                patch.object(
                    desktop_app,
                    "_run",
                    side_effect=[platform.machine().encode(), b"{}", json.dumps(response).encode()],
                ),
                self.assertRaises(desktop_app.AppBuildError),
            ):
                desktop_app.verify_app(root / "App.app", environment={}, workspace=root)

    def test_mixed_native_and_python_architectures_are_rejected_before_launch(self):
        root = self.root()
        other = b"x86_64" if platform.machine() == "arm64" else b"arm64"
        with (
            patch.object(desktop_app, "_run", return_value=other) as run,
            self.assertRaisesRegex(desktop_app.AppBuildError, "architectures differ"),
        ):
            desktop_app.verify_app(root / "App.app", environment={}, workspace=root)
        run.assert_called_once()
