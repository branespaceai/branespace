"""Desktop menu preparation and native Exec parsing, without publishing a menu item."""

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.linux import desktop_entry as entry
from tools.web_shell.linux.launcher import install_launcher


class DesktopEntryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.application = self.root / "Branespace user's app"
        self.application.mkdir(mode=0o700)
        (self.application / "bin").mkdir(mode=0o700)
        # Inert preparation tests use an ELF header fixture; the Linux subclass
        # below replaces this with the real compiled native entry.
        command = self.application / "bin/branespace"
        command.write_bytes(b"\x7fELF\x02\x01\x01" + b"\0" * 57)
        command.chmod(0o700)
        self.output = self.root / "branespace.desktop"

    def test_prepared_window_reads_text_through_application_input_custody(self):
        from branespace.app.runtime.desktop.files import DesktopServiceError

        entry.install_desktop(self.application)
        source = self.application / "desktop/desktop_ui.py"

        def load():
            spec = importlib.util.spec_from_file_location("disposable_desktop_window", source)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module

        self.assertIn("update_incomplete", load().MESSAGES)
        text = source.with_name("desktop_text.json")
        text.chmod(0o666)
        with self.assertRaises(DesktopServiceError):
            load()
        text.chmod(0o600)
        retained = self.root / "retained-text.json"
        text.rename(retained)
        text.symlink_to(retained)
        with self.assertRaises((OSError, DesktopServiceError)):
            load()

    def test_payload_and_entry_are_private_inert_and_never_overwritten(self):
        inventory = entry.install_desktop(self.application)
        self.assertEqual(set(inventory), {"desktop_ui.py", "desktop_text.json", "branespace.png"})
        self.assertEqual(inventory["desktop_ui.py"]["mode"], 0o600)
        self.assertEqual(inventory["desktop_text.json"]["mode"], 0o600)
        launcher = self.application / "bin/branespace-desktop"
        self.assertEqual(launcher.stat().st_mode & 0o777, 0o700)
        self.assertEqual(launcher.read_bytes(), (self.application / "bin/branespace").read_bytes())
        self.assertEqual(launcher.stat().st_nlink, 1)
        self.assertNotEqual(
            launcher.stat().st_ino, (self.application / "bin/branespace").stat().st_ino
        )
        entry.write_entry(self.application, self.output)
        raw = self.output.read_bytes()
        self.assertIn(b"Terminal=false", raw)
        icon = self.application / "desktop/branespace.png"
        self.assertIn(f"Icon={icon}\n".encode(), raw)
        self.assertEqual(
            icon.read_bytes(),
            (Path(entry.__file__).parents[3] / "shell/desktop/icons/branespace.png").read_bytes(),
        )
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(FileExistsError):
            entry.write_entry(self.application, self.output)
        with self.assertRaises(FileExistsError):
            entry.install_desktop(self.application)
        self.assertEqual(self.output.read_bytes(), raw)

    def test_unsafe_application_and_output_paths_cannot_publish_entries(self):
        for path in (Path("relative"), Path("/app=unsupported"), Path("/app\nbad")):
            with self.subTest(path=path), self.assertRaises(ReleaseValidationError):
                entry.entry_contents(path)
        with self.assertRaises(ReleaseValidationError):
            entry.write_entry(self.application, self.output)
        entry.install_desktop(self.application)
        with self.assertRaises(ReleaseValidationError):
            entry.write_entry(self.application, self.root / "wrong.txt")
        self.application.chmod(0o755)
        with self.assertRaises(ReleaseValidationError):
            entry.write_entry(self.application, self.output)
        self.assertFalse(self.output.exists())


@unittest.skipUnless(sys.platform == "linux", "Native Linux desktop command")
class NativeDesktopEntryTests(DesktopEntryTests):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="brane-linux-desktop-entry-")
        cls.addClassCleanup(cls.build.cleanup)
        workspace = Path(cls.build.name).resolve()
        payload = workspace / "application"
        payload.mkdir(mode=0o700)
        install_launcher(payload, workspace=workspace)
        cls.binary = payload / "bin/branespace"

    def setUp(self):
        super().setUp()
        shutil.copyfile(self.binary, self.application / "bin/branespace")

    def test_relocated_launcher_uses_its_exact_interpreter_and_literal_arguments(self):
        entry.install_desktop(self.application)
        python = self.application / "runtime/bin/python3.14"
        python.parent.mkdir(parents=True)
        python.write_text('#!/bin/sh\nprintf "%s\\0" "$@"\n')
        python.chmod(0o700)
        moved = self.root / "moved app"
        self.application.rename(moved)
        linked = self.root / "desktop-link"
        linked.symlink_to(moved / "bin/branespace-desktop")
        result = subprocess.run(
            [str(linked), "--home", "/instance with ' quotes and $stuff"],
            env={"PATH": "/nonexistent", "PYTHONPATH": "/nonexistent"},
            capture_output=True,
            timeout=5,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.split(b"\0")[:-1],
            [
                b"-I",
                b"-B",
                str(moved / "desktop/desktop_ui.py").encode(),
                b"--resources",
                str(moved).encode(),
                b"--home",
                b"/instance with ' quotes and $stuff",
            ],
        )
        (moved / "desktop/desktop_ui.py").unlink()
        result = subprocess.run([str(linked)], capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 126)
        self.assertIn(b"complete Branespace application", result.stderr)

    @unittest.skipUnless(
        shutil.which("gio") and shutil.which("desktop-file-validate"),
        "Desktop Entry native tools required",
    )
    def test_real_desktop_parser_launches_literal_path_without_expansion(self):
        # Includes shell metacharacters, field-code-looking text and Desktop
        # Entry escaping. GIO must reach this exact executable without a shell.
        for number, name in enumerate(
            (
                "app spaces and apostrophe'",
                'app $HOME `command` "quotes" \\ slash',
                "app Žluťoučký",
                "app %f %% %u",
            )
        ):
            with self.subTest(name=name):
                application = self.root / name
                application.mkdir(mode=0o700)
                (application / "bin").mkdir(mode=0o700)
                launcher = application / "bin/branespace-desktop"
                launcher.write_text('#!/bin/sh\nprintf "%s\\0" "$0" "$@" > "$HOME/result"\n')
                launcher.chmod(0o700)
                output = self.root / f"probe-{number}.desktop"
                entry.write_entry(application, output)
                check = subprocess.run(
                    ["desktop-file-validate", str(output)], capture_output=True, timeout=5
                )
                self.assertEqual(check.returncode, 0, check.stderr + check.stdout)
                result = self.root / "result"
                result.unlink(missing_ok=True)
                launch = subprocess.run(
                    ["gio", "launch", str(output)],
                    env={
                        "PATH": "/usr/bin:/bin",
                        "HOME": str(self.root),
                        "LANG": "C.UTF-8",
                        **{
                            key: os.environ[key]
                            for key in ("DISPLAY", "XDG_RUNTIME_DIR")
                            if key in os.environ
                        },
                    },
                    capture_output=True,
                    timeout=5,
                )
                self.assertEqual(launch.returncode, 0, launch.stderr)
                deadline = time.monotonic() + 3
                while not result.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(result.exists(), launch.stderr)
                self.assertEqual(result.read_bytes(), str(launcher).encode() + b"\0")
