"""Windows desktop adaptation: closed actions, private preferences and shutdown."""

import importlib.util
import json
import queue
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.app.runtime.desktop import files
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.preparation import desktop_entry as entry


def _desktop_module():
    if sys.platform != "win32":
        from tools.web_shell.native import desktop_ui

        return desktop_ui
    # A checkout has inherited ACLs, not installed application custody. Prepare
    # just these inert presentation inputs without changing checkout permissions.
    temporary = tempfile.TemporaryDirectory(prefix="brane-desktop-test-")
    unittest.addModuleCleanup(temporary.cleanup)
    root = Path(temporary.name).resolve() / "desktop"
    files.directory(root, private=True, create=True)
    source = Path(__file__).resolve().parents[5] / "tools/web_shell/native"
    for name in ("desktop_ui.py", "desktop_text.json"):
        files.write_bytes(root / name, (source / name).read_bytes())
    spec = importlib.util.spec_from_file_location(
        "_windows_desktop_fixture", root / "desktop_ui.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ui = _desktop_module() if sys.platform != "win32" else None


def setUpModule():
    global ui
    if sys.platform == "win32":
        ui = _desktop_module()


class WindowsDesktopTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "user"
        self.local = self.root / "local"
        self.system = self.root / "Windows/System32"
        self.app = self.root / "application with spaces"
        self.enterContext(patch.object(ui.sys, "platform", "win32"))

    def commands(self):
        with patch.object(ui, "windows_context", return_value=(self.home, self.local, self.system)):
            return ui.NativeCommands(self.app, self.home)

    def test_windows_uses_exact_console_interpreter_without_inherited_environment(self):
        commands = self.commands()
        with (
            patch.dict(
                ui.os.environ, {"PYTHONPATH": "injected", "OPENAI_API_KEY": "test-only"}, clear=True
            ),
            patch.object(subprocess, "CREATE_NO_WINDOW", 0x08000000, create=True),
            patch.object(subprocess, "Popen") as spawn,
        ):
            commands.spawn("open", self.home / "instance", foreground=True)
        args, options = spawn.call_args
        self.assertEqual(
            args[0][:8],
            [
                str(self.app / "runtime/python.exe"),
                "-I",
                "-B",
                "-m",
                "branespace",
                "shell",
                "desktop",
                "open",
            ],
        )
        self.assertEqual(options["creationflags"], 0x08000000)
        self.assertEqual(options["cwd"], str(self.home))
        self.assertEqual(
            options["env"],
            {
                "USERPROFILE": str(self.home),
                "LOCALAPPDATA": str(self.local),
                "SYSTEMROOT": str(self.system.parent),
                "PATH": str(self.system),
                "TEMP": str(self.local / "Temp"),
                "TMP": str(self.local / "Temp"),
            },
        )
        self.assertEqual(options["stdin"], subprocess.DEVNULL)
        self.assertEqual(options["stdout"], subprocess.DEVNULL)
        self.assertEqual(options["stderr"], subprocess.DEVNULL)

    def test_wrong_desktop_user_never_reaches_process_creation(self):
        with (
            patch.object(
                ui, "windows_context", return_value=(self.root / "other", self.local, self.system)
            ),
            self.assertRaises(ValueError),
        ):
            ui.NativeCommands(self.app, self.home)

    def test_preferences_use_existing_private_windows_reader_and_atomic_writer(self):
        preferences = ui.Preferences(self.root / "preferences")
        choice = self.root / "chosen instance"
        with patch.object(files, "read_bytes", side_effect=FileNotFoundError):
            self.assertEqual(preferences.load(choice), choice)
        self.assertFalse(preferences.directory.exists())
        with (
            patch.object(files, "directory") as directory,
            patch.object(files, "write_bytes") as write,
        ):
            preferences.save(choice)
        directory.assert_called_once_with(preferences.directory, private=True, create=True)
        self.assertEqual(write.call_args.args[0], preferences.path)
        self.assertEqual(write.call_args.kwargs, {"replace": True})
        raw = write.call_args.args[1]
        self.assertEqual(json.loads(raw), {"home": str(choice)})
        with patch.object(files, "read_bytes", return_value=raw):
            self.assertEqual(preferences.load(self.root / "other"), choice)
        self.assertFalse(choice.exists())

    def test_custody_failure_is_not_absence_and_does_not_replace_a_preference(self):
        preferences = ui.Preferences(self.root / "preferences")
        with (
            patch.object(
                files, "read_bytes", side_effect=files.DesktopServiceError("unsafe_service_file")
            ),
            self.assertRaises(ValueError),
        ):
            preferences.load(self.home)
        with (
            patch.object(
                files, "directory", side_effect=files.DesktopServiceError("unsafe_service_path")
            ),
            patch.object(files, "write_bytes") as write,
        ):
            with self.assertRaises(ValueError):
                preferences.save(self.home)
            write.assert_not_called()
        for raw in (b'{"home":"a","home":"b"}', b" " * 8193):
            with self.subTest(raw=raw[:50]), self.assertRaises(ValueError):
                preferences._decode(raw)

    def window(self):
        window = ui.DesktopWindow.__new__(ui.DesktopWindow)
        window.busy = window.closing = window.polling = window.checking_updates = False
        window.epoch = 0
        window.foreground = Mock()
        window.foreground.poll.return_value = None
        window.confirm = Mock(return_value=True)
        window._request = Mock()
        window.render = Mock()
        window.state = "setting_up"
        return window

    def test_windows_close_requests_cooperative_shutdown_without_terminating_core(self):
        window = self.window()
        window.close()
        window._request.assert_called_once_with("stop", "close")
        window.foreground.terminate.assert_not_called()
        self.assertTrue(window.closing)
        self.assertTrue(window.busy)
        self.assertEqual(window.epoch, 1)

    def test_windows_stop_during_setup_uses_the_native_lifecycle_command(self):
        window = self.window()
        window.perform = Mock()
        window.stop()
        window.perform.assert_called_once_with("stop")
        window.foreground.terminate.assert_not_called()

    def closable_window(self):
        window = self.window()
        window.results = queue.Queue()
        window.root = Mock()
        window.dialogs = Mock()
        window.destroy = Mock()
        window.refresh = Mock()
        window._continue_review = Mock()
        window.stopping_foreground = False
        window.next_refresh = time.monotonic() + 60
        window.close()
        return window

    def test_close_waits_for_both_child_exit_and_native_acknowledgement(self):
        for child_first in (True, False):
            with self.subTest(child_first=child_first):
                window = self.closable_window()
                child = window.foreground
                if child_first:
                    child.poll.return_value = child.returncode = 0
                else:
                    window.results.put(("close", window.epoch, {"state": "stopped"}))
                window.tick()
                window.destroy.assert_not_called()
                if child_first:
                    window.results.put(("close", window.epoch, {"state": "stopped"}))
                else:
                    child.poll.return_value = child.returncode = 0
                window.tick()
                window.destroy.assert_called_once()
                child.terminate.assert_not_called()

    def test_windows_stop_waits_for_its_foreground_child_after_native_acknowledgement(self):
        window = self.window()
        window.results = queue.Queue()
        window.root = Mock()
        window.dialogs = Mock()
        window.refresh = Mock()
        window._continue_review = Mock()
        window.stopping_foreground = False
        window.after_stop = None
        window.next_refresh = time.monotonic() + 60
        child = window.foreground
        window.stop()
        window._request.assert_called_once_with("stop", "foreground-stop")
        window.results.put(("foreground-stop", window.epoch, {"state": "stopped"}))
        window.tick()
        self.assertTrue(window.busy)
        self.assertTrue(window.stopping_foreground)
        child.poll.return_value = child.returncode = 0
        window.tick()
        self.assertFalse(window.busy)
        self.assertIsNone(window.foreground)
        child.terminate.assert_not_called()

    def test_failed_shutdown_keeps_window_open_without_retry_or_force_kill(self):
        window = self.closable_window()
        window.results.put(("close", window.epoch, {"state": "needs_attention"}))
        window.tick()
        self.assertFalse(window.closing)
        self.assertFalse(window.busy)
        window.dialogs.showerror.assert_called_once()
        window.destroy.assert_not_called()
        window.foreground.terminate.assert_not_called()
        window._request.assert_called_once_with("stop", "close")

    def test_windows_preparation_copies_the_shared_source_without_executing_it(self):
        self.app.mkdir()
        writes = []
        with (
            patch.object(entry, "directory"),
            patch.object(entry, "read_bytes", side_effect=[b"MZconsole", b"MZwindow"]),
            patch.object(entry, "write_bytes", side_effect=lambda *a, **kw: writes.append(a)),
        ):
            result = entry.prepare_desktop(self.app)
        self.assertFalse(result["release_qualified"])
        self.assertFalse(result["publication_eligible"])
        self.assertEqual(writes[0][0], self.app / "desktop/desktop_ui.py")
        self.assertEqual(writes[0][1], Path(ui.__file__).read_bytes())
        self.assertEqual(writes[1][0], self.app / "desktop/desktop_text.json")
        self.assertEqual(
            writes[1][1], Path(ui.__file__).with_name("desktop_text.json").read_bytes()
        )
        self.assertEqual(json.loads(writes[2][1]), result)
        self.assertEqual(set(result["interpreters"]), {"python.exe", "pythonw.exe"})

    def test_preparation_refuses_existing_output_and_bad_interpreter_before_writes(self):
        self.app.mkdir()
        (self.app / "desktop").mkdir()
        with patch.object(entry, "directory"), patch.object(entry, "write_bytes") as write:
            with self.assertRaises(ReleaseValidationError):
                entry.prepare_desktop(self.app)
            write.assert_not_called()
        (self.app / "desktop").rmdir()
        with (
            patch.object(entry, "directory"),
            patch.object(entry, "read_bytes", return_value=b"bad"),
            patch.object(entry, "write_bytes") as write,
        ):
            with self.assertRaises(ReleaseValidationError):
                entry.prepare_desktop(self.app)
            write.assert_not_called()


@unittest.skipUnless(sys.platform == "win32", "Native Windows pipe semantics required")
class WindowsDesktopPipeTests(unittest.TestCase):
    def test_native_pipe_deadline_and_exact_json(self):
        for source, expected in (
            ('print(\'{"state":"running"}\')', "running"),
            ('print("x" * 10000)', "needs_attention"),
            ("import time; time.sleep(10)", "needs_attention"),
        ):
            with self.subTest(source=source):
                process = subprocess.Popen(
                    [sys.executable, "-I", "-B", "-c", source],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                commands = ui.NativeCommands.__new__(ui.NativeCommands)
                with patch.object(commands, "spawn", return_value=process):
                    reply = commands.request("status", Path.cwd(), timeout=1)
                self.assertEqual(reply["state"], expected)
                self.assertIsNotNone(process.poll())


if __name__ == "__main__":
    unittest.main()
