import hashlib
import json
import os
import platform
import plistlib
import select
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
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
                    "files": {},
                }
            )
        )
        marker.chmod(0o600)
        starter.chmod(0o600)
        desktop_app.check_prepared_starter_inventory(runtime, resources)
        starter.write_bytes(b"different requirements")
        with self.assertRaisesRegex(desktop_app.AppBuildError, "inputs differ"):
            desktop_app.check_prepared_starter_inventory(runtime, resources)

    def test_prepared_runtime_rejects_changed_bytes_without_normalizing_permissions(self):
        root = self.root()
        runtime = root / "runtime"
        runtime.mkdir(mode=0o700)
        resources = root / "resources"
        resources.mkdir(mode=0o700)
        starter = resources / "starter-plugins.json"
        starter.write_bytes(b"starter inventory")
        starter.chmod(0o600)
        library = runtime / "library.dylib"
        library.write_bytes(b"prepared signed bytes")
        library.chmod(0o600)
        marker = runtime / "desktop-runtime.json"
        marker.write_text(
            json.dumps(
                {
                    "schema": "branespace.desktop_runtime_preparation.v1",
                    "release_qualified": False,
                    "starter_inventory_sha256": hashlib.sha256(starter.read_bytes()).hexdigest(),
                    "files": {
                        "library.dylib": {
                            "sha256": hashlib.sha256(library.read_bytes()).hexdigest(),
                            "size": library.stat().st_size,
                            "mode": 0o600,
                        }
                    },
                }
            )
        )
        marker.chmod(0o600)
        desktop_app.check_prepared_starter_inventory(runtime, resources)
        library.chmod(0o644)
        with self.assertRaisesRegex(desktop_app.AppBuildError, "inventory"):
            desktop_app.check_prepared_starter_inventory(runtime, resources)
        self.assertEqual(library.stat().st_mode & 0o777, 0o644)
        library.chmod(0o600)
        library.write_bytes(b"changed native bytes")
        with self.assertRaisesRegex(desktop_app.AppBuildError, "inventory"):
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
                bundle_build=1,
                output=app,
                plugin_sources=(),
            )
        self.assertEqual(sentinel.read_text(), "preserve")

    def test_bundle_verification_uses_its_bundled_command_launcher(self):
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
            command[:4],
            [
                str(app / "Contents/MacOS/BranespaceCLI"),
                "shell",
                "desktop",
                "verify",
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

    @unittest.skipUnless(sys.platform == "darwin", "macOS app packaging")
    def test_complete_assembly_preserves_both_launchers_on_case_insensitive_volumes(self):
        root = self.root()
        runtime = root / "runtime"
        runtime.mkdir(mode=0o700)
        release = root / "release"
        release.mkdir(mode=0o700)
        for name in desktop_app.RELEASE_FILES.values():
            path = release / name
            path.write_bytes(b"inert packaging input")
            path.chmod(0o600)
        output = root / "Branespace.app"

        def compile_launcher(command, **kwargs):
            self.assertEqual(command[:2], ["/usr/bin/xcrun", "swiftc"])
            Path(command[-1]).write_bytes(Path(command[-3]).name.encode())
            return b""

        def verify_launchers(app, **kwargs):
            binaries = app / "Contents/MacOS"
            info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
            self.assertEqual(
                (binaries / info["CFBundleExecutable"]).read_bytes(), b"DesktopApp.swift"
            )
            self.assertEqual((binaries / "BranespaceCLI").read_bytes(), b"DesktopCLI.swift")
            self.assertEqual(len({path.name.casefold() for path in binaries.iterdir()}), 2)
            self.assertFalse(
                os.path.samefile(binaries / info["CFBundleExecutable"], binaries / "BranespaceCLI")
            )

        with (
            patch.object(desktop_app, "capture_starter_plugins"),
            patch.object(
                desktop_app,
                "release_coordinates",
                return_value=SimpleNamespace(
                    architecture=platform.machine(),
                    plist_values=lambda: {"CFBundleVersion": "1"},
                ),
            ),
            patch.object(desktop_app, "_run", side_effect=compile_launcher),
            patch.object(desktop_app, "verify_app", side_effect=verify_launchers) as verify,
        ):
            desktop_app.build_app(
                runtime=runtime,
                release=release,
                expected_digest="sha256:" + hashlib.sha256(b"inert packaging input").hexdigest(),
                bundle_build=1,
                output=output,
                plugin_sources=(),
            )
        self.assertEqual(verify.call_count, 2)
        verify_launchers(output)


@unittest.skipUnless(sys.platform == "darwin", "native macOS command launcher")
class DesktopCommandLauncherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.build.cleanup)
        cls.binary = Path(cls.build.name) / "branespace"
        subprocess.run(
            [
                "/usr/bin/xcrun",
                "swiftc",
                "-swift-version",
                "5",
                "-module-cache-path",
                str(Path(cls.build.name) / "module-cache"),
                str(Path(desktop_app.__file__).with_name("DesktopCLI.swift")),
                "-o",
                str(cls.binary),
            ],
            capture_output=True,
            check=True,
            timeout=60,
        )

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.app = self.root / "Branespace with spaces.app"
        self.command = self.app / "Contents/MacOS/BranespaceCLI"
        self.command.parent.mkdir(parents=True)
        shutil.copyfile(self.binary, self.command)
        self.command.chmod(0o700)
        self.runtime = self.app / "Contents/Resources/runtime/bin/python3.14"
        self.runtime.parent.mkdir(parents=True)
        self.runtime.write_text(
            '#!/bin/sh\nprintf "%s\\0" "$@"\nprintf "cwd=%s\\0" "$PWD"\n/bin/cat\nexit 23\n'
        )
        self.runtime.chmod(0o700)
        self.cwd = self.root / "unrelated"
        self.cwd.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()

    def invoke(self, command, *arguments):
        return subprocess.run(
            [str(command), *arguments],
            input=b"terminal input",
            capture_output=True,
            cwd=self.cwd,
            env={"PATH": str(self.bin), "HOME": str(self.root)},
            timeout=10,
            check=False,
        )

    def assert_forwarded(self, result, *arguments):
        expected = ["-I", "-B", "-m", "branespace", *arguments, "cwd=" + str(self.cwd)]
        self.assertEqual(
            result.stdout, b"\0".join(s.encode() for s in expected) + b"\0terminal input"
        )
        self.assertEqual(result.stderr, b"")
        self.assertEqual(result.returncode, 23)

    def test_arguments_io_working_directory_and_exit_status_are_preserved(self):
        arguments = ("--name", "two words", "Žluťoučký", "$(not-a-command);*", "")
        self.assert_forwarded(self.invoke(self.command, *arguments), *arguments)

    def test_login_command_reaches_the_same_native_entry_before_python(self):
        from branespace.app.runtime.desktop.launchd import definition

        resources = self.app / "Contents/Resources"
        selected = SimpleNamespace(
            interpreter=self.runtime,
            spec=SimpleNamespace(
                compatibility_record_path=resources / "release/shell-compatibility.json"
            ),
        )
        paths = SimpleNamespace(label="disposable", home=self.root / "home", user_home=self.root)
        command = plistlib.loads(definition(paths, selected))["ProgramArguments"]
        self.assertEqual(command[0], str(self.command))
        self.assert_forwarded(self.invoke(command[0], *command[1:]), *command[1:])

    def test_path_symlink_chain_uses_the_apps_runtime(self):
        alias = self.bin / "relative link"
        alias.symlink_to(os.path.relpath(self.command, self.bin))
        (self.bin / "branespace").symlink_to(alias.name)
        self.assert_forwarded(self.invoke("branespace", "--help"), "--help")

    def test_relocated_app_keeps_its_runtime(self):
        moved = self.root / "Relocated app.app"
        self.app.rename(moved)
        self.assert_forwarded(
            self.invoke(moved / "Contents/MacOS/BranespaceCLI", "status"), "status"
        )

    def test_python_replaces_launcher_and_receives_termination(self):
        self.runtime.write_text('#!/bin/sh\nprintf "%s\\n" "$$"\nexec /bin/sleep 30\n')
        process = subprocess.Popen(
            [str(self.command)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=self.cwd,
        )
        try:
            ready, _, _ = select.select([process.stdout], [], [], 5)
            self.assertTrue(ready, "bundled runtime did not report its PID")
            self.assertEqual(int(process.stdout.readline()), process.pid)
            process.terminate()
            process.communicate(timeout=5)
            self.assertEqual(process.returncode, -15)
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)

    def test_missing_runtime_fails_without_searching_path(self):
        self.runtime.unlink()
        fallback = self.bin / "python3.14"
        fallback.write_text("#!/bin/sh\nprintf ambient-python-ran\n")
        fallback.chmod(0o700)
        result = self.invoke(self.command)
        self.assertEqual(result.returncode, 126)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"bundled Python runtime could not start", result.stderr)

    def test_copied_launcher_without_bundle_is_rejected(self):
        stray = self.bin / "branespace"
        shutil.copy2(self.command, stray)
        result = self.invoke(stray)
        self.assertEqual(result.returncode, 126)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"link to it instead of copying it", result.stderr)
