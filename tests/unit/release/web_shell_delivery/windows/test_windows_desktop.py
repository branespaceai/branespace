"""Windows desktop adaptation: closed actions, private preferences and shutdown."""

import base64
import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import queue
import subprocess
import sys
import sysconfig
import tempfile
import time
import unittest
from pathlib import Path, PureWindowsPath
from unittest.mock import Mock, patch

from branespace.app.runtime.desktop import files, inputs_windows, windows
from branespace.app.runtime.inspection import application_updates as updates
from branespace.app.runtime.web_shell.runtime_support import FEATURES, RuntimeHost
from tests.unit.release.web_shell_delivery.windows_build.fixtures import desktop_inputs
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.delivery.render import render_updater
from tools.web_shell.windows.preparation import desktop_entry as entry
from tools.web_shell.windows.preparation.distribution import write_distribution

SOURCE_ROOT = Path(__file__).resolve().parents[5]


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
    source = SOURCE_ROOT / "tools/web_shell/native"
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
        self.system = PureWindowsPath("D:/Windows/System32")
        self.app = self.root / "application with spaces"
        sysconfig.get_platform()
        self.enterContext(patch.object(ui.sys, "platform", "win32"))

    def commands(self):
        with patch.object(ui, "windows_context", return_value=(self.home, self.local, self.system)):
            return ui.NativeCommands(self.app, self.home)

    def test_windows_uses_exact_console_interpreter_without_inherited_environment(self):
        commands = self.commands()
        with (
            patch.dict(
                ui.os.environ,
                {"PYTHONPATH": "injected", "OPENAI_API_KEY": "test-only", "SYSTEMDRIVE": "Z:"},
                clear=True,
            ),
            patch.object(sysconfig, "get_platform", return_value="win-amd64"),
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
                "SYSTEMDRIVE": "D:",
                "PATH": str(self.system),
                "TEMP": str(self.local / "Temp"),
                "TMP": str(self.local / "Temp"),
                "OS": "Windows_NT",
                "PROCESSOR_ARCHITECTURE": "AMD64",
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

    def ticking_window(self):
        window = self.window()
        window.results = queue.Queue()
        window.root = Mock()
        window.dialogs = Mock()
        window.refresh = Mock()
        window.next_refresh = time.monotonic() + 60
        return window

    def closable_window(self):
        window = self.ticking_window()
        window._continue_review = Mock()
        window.stopping_foreground = False
        window.destroy = Mock()
        window.close()
        return window

    def test_close_waits_for_both_child_exit_and_native_acknowledgement(self):
        for child_first in (True, False):
            with self.subTest(child_first=child_first):
                window = self.closable_window()
                request_epoch = window.epoch
                child = window.foreground
                if child_first:
                    child.poll.return_value = child.returncode = 0
                else:
                    window.results.put(("close", request_epoch, {"state": "stopped"}))
                window.tick()
                window.destroy.assert_not_called()
                if child_first:
                    window.results.put(("close", request_epoch, {"state": "stopped"}))
                else:
                    child.poll.return_value = child.returncode = 0
                window.tick()
                window.destroy.assert_called_once()
                child.terminate.assert_not_called()

    def test_explicit_open_before_the_exit_tick_owns_the_new_foreground(self):
        for code in (0, 1):
            with self.subTest(code=code):
                window = self.ticking_window()
                window.state, window.opening, window.start_at_login = "foreground", False, False
                window.home, window.commands = self.home, Mock()
                window.foreground.poll.return_value = window.foreground.returncode = code
                window.open()
                window._request.assert_not_called()
                window.commands.spawn.assert_called_once_with(
                    "open",
                    self.home,
                    foreground=True,
                    expected_update=None,
                    confirm_origin_rebind=False,
                )
                self.assertIs(window.foreground, window.commands.spawn.return_value)

    def test_live_open_preserves_busy_and_hides_unknown_reasons(self):
        for reason, expected in (("service_busy", "service_busy"), ("private", "operation_failed")):
            with self.subTest(reason=reason):
                window = self.ticking_window()
                window.state, window.opening, window.start_at_login = "foreground", False, False
                window.home, window.commands = self.home, Mock()
                window.open()
                raw = json.dumps({"state": "needs_attention", "reason": reason}).encode()
                reply = ui.clean_reply(raw)
                self.assertEqual(reply["reason"], expected)
                window.results.put(("open", window.epoch, reply))
                window.tick()
                message = (
                    ui.MESSAGES["service_busy"]
                    if reason == "service_busy"
                    else ui._TEXT["request_unconfirmed"][1]
                )
                window.dialogs.showerror.assert_called_once()
                self.assertEqual(window.dialogs.showerror.call_args.args[1], message)
                self.assertNotIn("private", str(window.dialogs.showerror.call_args.args))
                self.assertNotIn("database", message)
                window._request.assert_called_once_with("open", "open")
                window.commands.spawn.assert_not_called()

    def test_failed_foreground_does_not_reopen_on_status(self):
        window = self.ticking_window()
        window.commands = Mock()
        window.state, window.first_observation = "foreground", False
        window.foreground.poll.return_value = window.foreground.returncode = 1
        window.tick()
        window.results.put(("status", window.epoch, {"state": "prepared"}))
        window.tick()
        window.dialogs.showerror.assert_called_once()
        window.commands.spawn.assert_not_called()
        window._request.assert_not_called()
        self.assertIsNone(window.foreground)

    def test_foreground_exit_keeps_the_outstanding_command_reply(self):
        for action, kind in (("open", "open"), ("stop", "foreground-stop")):
            with self.subTest(action=action):
                window = self.ticking_window()
                window.state = "foreground"
                window.opening = action == "open"
                window.perform(action)
                epoch = window.epoch
                window.foreground.poll.return_value = window.foreground.returncode = 0
                window.tick()
                self.assertTrue(window.busy)
                window.results.put((kind, epoch, {"state": "stopped"}))
                window.tick()
                self.assertFalse(window.busy)
                window._request.assert_called_once_with(action, kind)

    def test_windows_stop_waits_for_its_foreground_child_after_native_acknowledgement(self):
        window = self.ticking_window()
        window._continue_review = Mock()
        window.stopping_foreground = False
        window.after_stop = None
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

    def update_window(self):
        window = self.ticking_window()
        window.foreground = window.pending_update = None
        window.destroy = Mock()
        return window

    def test_update_is_an_explicit_proposal_and_keeps_window_until_launch_confirmation(self):
        window = self.update_window()
        window.polling = True  # A background status read can outlive the installer's wait.
        window.offer_application_update({"proposal_sha256": "a" * 64}, "Release available.")
        self.assertTrue(window.busy)
        window._request.assert_called_once_with(
            "apply-update", "apply-update", expected_update="a" * 64
        )
        window.destroy.assert_not_called()
        window.results.put(
            ("apply-update", window.epoch, {"state": "update_launch", "status": "launched"})
        )
        window.tick()
        window.destroy.assert_called_once()

    def test_uac_cancellation_or_unconfirmed_launch_does_not_close_or_retry(self):
        for status in ("cancelled", "failed", "unconfirmed", "blocked"):
            with self.subTest(status=status):
                window = self.update_window()
                window.dialogs.askyesno.return_value = False
                window.offer_application_update({"proposal_sha256": "a" * 64}, "Release available.")
                window.results.put(
                    ("apply-update", window.epoch, {"state": "update_launch", "status": status})
                )
                window.tick()
                self.assertFalse(window.busy)
                self.assertFalse(window.closing)
                window.destroy.assert_not_called()
                self.assertEqual(window._request.call_count, 1)
                self.assertEqual(
                    window.dialogs.showerror.call_count, int(status in {"failed", "blocked"})
                )
                self.assertEqual(window.dialogs.askyesno.call_count, int(status == "unconfirmed"))
                if status == "unconfirmed":
                    prompt = window.dialogs.askyesno.call_args
                    self.assertEqual(prompt.kwargs["default"], "no")
                    self.assertIn("installer window", prompt.args[1])
                    self.assertNotIn("again", prompt.args[1])
                if status in {"unconfirmed", "blocked"}:
                    window.check_updates()
                    window.offer_application_update({"proposal_sha256": "b" * 64}, "New release")
                    self.assertEqual(window._request.call_count, 1)

    def test_explicit_close_for_waiting_installer_does_not_wait_for_a_stale_poll(self):
        for poll_returned in (False, True):
            with self.subTest(poll_returned=poll_returned):
                window = self.update_window()
                window.polling = True
                window.dialogs.askyesno.return_value = True
                window.offer_application_update({"proposal_sha256": "a" * 64}, "Release available.")
                if poll_returned:
                    window.results.put(("status", window.epoch - 1, {"state": "stopped"}))
                reply = {"state": "update_launch", "status": "unconfirmed"}
                window.results.put(("apply-update", window.epoch, reply))
                window.tick()
                window.dialogs.askyesno.assert_called_once()
                window.destroy.assert_called_once()
                window._request.assert_called_once_with(
                    "apply-update", "apply-update", expected_update="a" * 64
                )

    def test_check_failure_shows_only_the_confirmed_stage_and_never_offers_install(self):
        messages = ui._TEXT["update_checks"]
        known = (
            "update_check_unavailable",
            "update_configuration_invalid",
            "update_check_failed",
            "update_response_invalid",
            "update_metadata_invalid",
        )
        self.assertEqual(len({messages[k] for k in (*known, "failed")}), len(known) + 1)
        failure = {"state": "update_check", "status": "failed", "url": "private"}
        cases = [
            (b"", None),
            (b"[" * 2000 + b"]" * 2000, None),
            (json.dumps(failure).encode(), None),
        ]
        for reason in (*known, "private/path", ["untrusted"]):
            raw = json.dumps({**failure, "reason": reason, "proposal_sha256": "a" * 64}).encode()
            cases.append((raw, reason if reason in known else None))
        for raw, expected in cases:
            with self.subTest(expected=expected, size=len(raw)):
                window = self.update_window()
                reply = ui.clean_reply(raw)
                window.results.put(("check-updates", window.epoch, reply))
                window.tick()
                detail = window.dialogs.showinfo.call_args.args[1]
                self.assertEqual(detail, messages[expected or "failed"])
                self.assertNotIn("connection", detail)
                self.assertNotIn("proposal_sha256", reply)
                self.assertNotIn("url", reply)
                window._request.assert_not_called()
                if reply.get("state") == "update_check":
                    self.assertEqual(reply.get("reason"), expected)

    def test_update_failure_repeats_only_the_confirmed_windows_builds_and_local_owner(self):
        window = self.update_window()
        window.commands = self.commands()
        check = dict(
            state="update_check",
            status="available",
            checked_at=1_798_000_000,
            installed_version="0.1.0",
            installed_revision=8,
            available_version="0.1.0",
            available_revision=12,
            proposal_sha256="b" * 64,
            installation_owner="untrusted",
        )
        window.results.put(("check-updates", window.epoch, check))
        with patch.object(ui, "update_owner", return_value="chocolatey") as owner:
            window.tick()
        owner.assert_called_once_with(self.app, updates.clean_check_observation(check))
        window.results.put(
            (
                "apply-update",
                window.epoch,
                {"state": "update_launch", "status": "failed", "reason": "untrusted"},
            )
        )
        window.tick()
        for dialog in (window.confirm, window.dialogs.showerror):
            detail = dialog.call_args.args[1]
            self.assertIn("0.1.0 (build 8)", detail)
            self.assertIn("0.1.0 (build 12)", detail)
            self.assertIn("Chocolatey", detail)
            self.assertNotIn("untrusted", detail)
        window._request.assert_called_once_with(
            "apply-update", "apply-update", expected_update="b" * 64
        )

    def test_foreground_workspace_or_declined_update_never_dispatches(self):
        window = self.update_window()
        window.confirm.return_value = False
        window.offer_application_update({"proposal_sha256": "a" * 64}, "Release available.")
        window._request.assert_not_called()
        window.confirm.return_value = True
        window.foreground = Mock()
        window.foreground.poll.return_value = None
        window.offer_application_update({"proposal_sha256": "a" * 64}, "Release available.")
        window._request.assert_not_called()
        window.foreground.terminate.assert_not_called()
        window.dialogs.showinfo.assert_called_once()
        # A child which has just exited still has to retire its request epoch.
        window.foreground.poll.return_value = 0
        window.offer_application_update({"proposal_sha256": "a" * 64}, "Release available.")
        window._request.assert_not_called()

    def test_apply_update_never_sends_an_instance_home_to_the_elevated_path(self):
        commands = self.commands()
        with (
            patch.object(
                windows,
                "launch_application_update",
                return_value={"state": "update_launch", "status": "cancelled"},
            ) as launch,
            patch.object(commands, "spawn") as spawn,
        ):
            result = commands.request(
                "apply-update", self.home / "private instance", expected_update="a" * 64
            )
        self.assertEqual(result["status"], "cancelled")
        launch.assert_called_once_with(self.app, expected_proposal="a" * 64)
        spawn.assert_not_called()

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
        self.assertEqual(writes[2][0], self.app / "desktop/branespace.png")
        self.assertEqual(
            writes[2][1], (SOURCE_ROOT / "shell/desktop/icons/branespace.png").read_bytes()
        )
        self.assertEqual(result["desktop_icon_sha256"], hashlib.sha256(writes[2][1]).hexdigest())
        self.assertEqual(json.loads(writes[3][1]), result)
        self.assertEqual(set(result["interpreters"]), {"python.exe", "pythonw.exe"})

    def test_explicit_invalid_distribution_does_not_silently_disable_updates(self):
        for raw in (b"null", b"false", b"[]", b'"not configuration"'):
            with (
                self.subTest(raw=raw),
                patch.object(
                    entry.sys,
                    "argv",
                    [
                        "prepare",
                        "--application",
                        str(self.app),
                        "--distribution",
                        str(self.root / "config.json"),
                    ],
                ),
                patch.object(entry, "read_regular_input", return_value=raw),
                patch.object(entry, "prepare_desktop") as prepare,
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as stopped,
            ):
                entry.main()
            self.assertEqual(stopped.exception.code, 1)
            prepare.assert_not_called()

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


class WindowsDistributionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "app"
        files.directory(self.root, private=True, create=True)
        files.directory(self.root / "release", private=True, create=True)
        self.profile = {
            "architecture": "x86_64",
            "python": {"implementation": "cpython", "version": "3.14.0"},
            "operating_system": {
                "name": "windows",
                "kind": "client",
                "versions": {"minimum": "10.0.22000", "maximum_exclusive": "11.0"},
            },
            "service": {"manager": "task-scheduler", "scope": "user-login"},
            "browser": {
                "name": "edge",
                "versions": {"minimum": "140.0", "maximum_exclusive": "200.0"},
                "required_features": FEATURES,
            },
        }
        self.lock = self.encode(
            {
                "schema_id": "branespace.release_compatibility_lock.v1",
                "schema_version": 1,
                "release": {"version": "1.0.0"},
            }
        )
        self.record = self.encode(
            {
                "schema_id": "branespace.web_shell_compatibility.v2",
                "schema_version": 2,
                "core": {"compatibility_lock_sha256": self.digest(self.lock)},
                "envelope": {
                    "support_profile": self.profile,
                    "operating_system": {
                        "name": "windows",
                        "architecture": "x86_64",
                        "version": "10.0.26100",
                    },
                },
            }
        )
        self.write_compatibility()
        self.configuration = {
            "origin": "https://releases.example.test",
            "channel": "staging",
            "track": "stable",
            "revision": 1,
            "installation_owner": "direct",
            "signer_sha256": ["a" * 64, "b" * 64],
        }
        self.host = RuntimeHost(
            "windows", "10.0.26100", "AMD64", "CPython", "3.14.0", windows_kind="client"
        )

    @staticmethod
    def encode(value):
        return (json.dumps(value, sort_keys=True) + "\n").encode()

    @staticmethod
    def digest(raw):
        return "sha256:" + hashlib.sha256(raw).hexdigest()

    def offer(self):
        return {
            "version": "1.1.0",
            "revision": 2,
            "compatibility_sha256": "sha256:" + "c" * 64,
            "support_profile": copy.deepcopy(self.profile),
            "installation_owner": "direct",
            "package_version": None,
            "delivery": {
                "path": "/downloads/windows/staging/1.1.0/x86_64/2/payload.json",
                "sha256": "sha256:" + "d" * 64,
                "bytes": 500,
            },
        }

    def index(self, offer):
        return self.encode(
            {
                "schema": "branespace.application_updates.v1",
                "channel": "staging",
                "track": "stable",
                "platform": "windows",
                "architecture": "x86_64",
                "releases": [offer],
            }
        )

    def desktop_input_record(self):
        return desktop_inputs(
            core_wheel="b" * 64,
            runtime_preparation="b" * 64,
            dependency_lock="b" * 64,
            starter_inventory="b" * 64,
        )

    def select_desktop_inputs(self, value):
        files.remove_file(self.root / "distribution.json")
        self.lock = self.encode(value)
        record = json.loads(self.record)
        record["core"]["compatibility_lock_sha256"] = self.digest(self.lock)
        self.record = self.encode(record)
        self.write_compatibility(replace=True)

    def write_compatibility(self, **options):
        files.write_bytes(self.root / "release/compatibility-lock.json", self.lock, **options)
        files.write_bytes(self.root / "release/shell-compatibility.json", self.record, **options)
        desktop = {
            "schema": "branespace.desktop_app.v1",
            "compatibility_sha256": self.digest(self.record),
        }
        files.write_bytes(self.root / "desktop.json", self.encode(desktop), **options)

    def test_update_configuration_accepts_exact_prepared_desktop_inputs(self):
        self.select_desktop_inputs(self.desktop_input_record())
        write_distribution(self.root, self.configuration)
        selected = updates.read_distribution(self.root)
        self.assertEqual(selected.version, "1.0.0")
        self.assertEqual(selected.compatibility_sha256, self.digest(self.record))
        self.assertEqual(selected.signer_sha256, tuple(self.configuration["signer_sha256"]))

    def test_malformed_desktop_inputs_remain_ineligible_for_update_configuration(self):
        for change in ("schema", "version", "artifact", "source"):
            with self.subTest(change=change):
                value = self.desktop_input_record()
                if change == "schema":
                    value["schema_id"] = "other.desktop_inputs.v1"
                elif change == "version":
                    value["schema_version"] = True
                elif change == "artifact":
                    del value["artifacts"]["runtime_preparation"]
                else:
                    value["source_pins"]["core"]["commit"] = "not-a-commit"
                self.select_desktop_inputs(value)
                with self.assertRaises(ReleaseValidationError):
                    write_distribution(self.root, self.configuration)

    def test_desktop_input_host_must_match_the_distribution(self):
        value = self.desktop_input_record()
        value["observed_host"]["architecture"] = "arm64"
        self.select_desktop_inputs(value)
        with self.assertRaises(ReleaseValidationError):
            write_distribution(self.root, self.configuration)

    def test_owner_policy_is_bound_to_the_exact_prepared_windows_release(self):
        write_distribution(self.root, self.configuration)
        selected = updates.read_distribution(self.root)
        self.assertEqual(selected.signer_sha256, tuple(self.configuration["signer_sha256"]))
        self.assertEqual(selected.version, "1.0.0")
        self.assertEqual(selected.compatibility_sha256, self.digest(self.record))
        self.assertEqual(
            selected.index_url,
            "https://releases.example.test/downloads/updates/v1/stable/windows/x86_64.json",
        )
        before = files.read_bytes(self.root / "distribution.json")
        write_distribution(self.root, self.configuration)
        with self.assertRaises(files.DesktopServiceError):
            write_distribution(self.root, dict(self.configuration, signer_sha256=["f" * 64]))
        self.assertEqual(files.read_bytes(self.root / "distribution.json"), before)

    def test_display_owner_requires_the_checked_build_and_valid_local_distribution(self):
        check = dict(installed_version="1.0.0", installed_revision=1)
        for owner in ("direct", "chocolatey"):
            write_distribution(self.root, self.configuration | {"installation_owner": owner})
            self.assertEqual(windows.update_owner(self.root, check), owner)
            changed = check | {"installed_revision": 2}
            self.assertEqual(windows.update_owner(self.root, changed), "unknown")
            files.remove_file(self.root / "distribution.json")
        self.assertEqual(windows.update_owner(self.root, check), "unknown")

    def test_missing_or_invalid_owner_signer_policy_stops_before_network_access(self):
        write_distribution(self.root, self.configuration)
        original = files.read_json(self.root / "distribution.json")
        invalid = [
            None,
            [],
            ["a" * 64] * 2,
            ["A" * 64],
            [0],
            ["publisher display name"],
            ["a" * 64] * 9,
        ]
        for pins in invalid:
            with self.subTest(pins=pins):
                value = dict(original)
                if pins is None:
                    del value["signer_sha256"]
                else:
                    value["signer_sha256"] = pins
                files.write_bytes(self.root / "distribution.json", self.encode(value), replace=True)
                with patch.object(updates, "fetch_index") as network:
                    self.assertEqual(
                        updates.check(self.root),
                        {
                            "state": "update_check",
                            "status": "failed",
                            "reason": "update_configuration_invalid",
                        },
                    )
                network.assert_not_called()

    def test_signer_change_invalidates_the_previous_update_proposal(self):
        write_distribution(self.root, self.configuration)
        with (
            patch.object(updates.runtime_support, "current_host", return_value=self.host),
            patch.object(updates, "fetch_index", return_value=self.index(self.offer())),
        ):
            shown = updates.check(self.root)
            self.assertEqual(shown["status"], "available")
            proposal = shown["proposal_sha256"]
            selected = updates.select_update(self.root, expected_proposal=proposal)
            self.assertEqual(selected["status"], "selected")
            value = files.read_json(self.root / "distribution.json")
            value["signer_sha256"] = ["e" * 64]
            files.write_bytes(self.root / "distribution.json", self.encode(value), replace=True)
            self.assertEqual(
                updates.select_update(self.root, expected_proposal=proposal),
                {
                    "state": "update_selection",
                    "status": "failed",
                    "reason": "update_selection_changed",
                },
            )

    def test_advisory_data_cannot_add_a_signer_policy(self):
        write_distribution(self.root, self.configuration)
        offered = self.offer()
        offered["signer_sha256"] = ["e" * 64]
        with self.assertRaises(updates.UpdateCheckError):
            updates.select_candidate(
                self.index(offered), updates.read_distribution(self.root), self.host
            )

    def update_context(self):
        write_distribution(self.root, self.configuration)
        self.enterContext(
            patch.object(updates.runtime_support, "current_host", return_value=self.host)
        )
        self.enterContext(
            patch.object(updates, "fetch_index", return_value=self.index(self.offer()))
        )
        self.enterContext(patch.object(inputs_windows, "shared_directory", return_value=True))
        read = inputs_windows.read_bytes
        self.enterContext(
            patch.object(
                inputs_windows,
                "read_bytes",
                side_effect=lambda path, maximum: (
                    b"installed updater" if path.name == "update.ps1" else read(path, maximum)
                ),
            )
        )
        return updates.check(self.root)["proposal_sha256"]

    def test_update_rechecks_the_offer_and_passes_only_inert_coordinates(self):
        proposal = self.update_context()
        value = windows._application_update_selection(self.root, proposal)
        expected = [
            updates.read_distribution(self.root).configuration_sha256,
            "1.1.0",
            2,
            "c" * 64,
            "d" * 64,
            500,
        ]
        self.assertEqual(json.loads(base64.b64decode(value)), expected)
        with patch.object(
            windows, "_elevate_application_update", return_value="cancelled"
        ) as elevate:
            self.assertEqual(
                windows.launch_application_update(self.root, expected_proposal=proposal),
                {"state": "update_launch", "status": "cancelled"},
            )
        elevate.assert_called_once_with(self.root, value)

    def test_changed_offer_private_application_and_arbitrary_delivery_never_elevate(self):
        proposal = self.update_context()

        def assert_failed(expected):
            result = windows.launch_application_update(self.root, expected_proposal=expected)
            self.assertEqual(result["status"], "failed")

        with patch.object(windows, "_elevate_application_update") as elevate:
            assert_failed("f" * 64)
            with patch.object(inputs_windows, "shared_directory", return_value=False):
                assert_failed(proposal)
            for changes in ({"path": "/downloads/other/payload.json"}, {"bytes": 4097}):
                offer = self.offer()
                offer["delivery"].update(changes)
                with patch.object(updates, "fetch_index", return_value=self.index(offer)):
                    changed = updates.check(self.root)["proposal_sha256"]
                    assert_failed(changed)
            elevate.assert_not_called()

    def test_installed_updater_binds_policy_and_contains_the_existing_verifier(self):
        write_distribution(self.root, self.configuration)
        script = render_updater(self.root)
        self.assertLess(len(script.encode()), 64 * 1024)
        self.assertIn("$AllowedSignerSha256=@('" + "a" * 64 + "','" + "b" * 64 + "')", script)
        self.assertIn(
            "$InstalledConfigurationSha256='"
            + updates.read_distribution(self.root).configuration_sha256
            + "'",
            script,
        )
        self.assertIn("public sealed class WindowsDownloadInputs", script)
        self.assertIn("public sealed class BootstrapStaging", script)
        self.assertNotIn("# EMBEDDED_", script)
        self.assertIn("Get-BranespaceVerifiedPayload @verificationInputs", script)
        self.assertIn("The candidate changes the installed update policy", script)
        self.assertIn("WaitForExit(30000)", script)

    def test_preparation_requires_an_explicit_complete_owner_configuration(self):
        invalid = dict(self.configuration, unexpected="value")
        with self.assertRaises(ReleaseValidationError):
            write_distribution(self.root, invalid)
        self.assertFalse((self.root / "distribution.json").exists())
        self.assertIsNone(updates.read_distribution(self.root))


@unittest.skipUnless(sys.platform == "win32", "Native Windows entry path semantics required")
class WindowsDesktopEntryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.application = self.root / "application with spaces"
        self.executable = self.application / "runtime/pythonw.exe"
        self.script = self.application / "desktop/desktop_ui.py"
        # Exercise launcher path semantics independently of the CI runner's
        # elevated account. Runtime context rejection remains fail-closed below.
        self.context = self.enterContext(
            patch.object(
                ui,
                "windows_context",
                return_value=(self.root / "user", self.root / "local", self.root / "system"),
            )
        )

    def enter_window(self, executable, script):
        class WindowReached(Exception):
            pass

        with (
            patch.object(ui.sys, "executable", executable),
            patch.object(ui, "__file__", script),
            patch.object(ui.sys, "argv", ["desktop", "--resources", str(self.application)]),
            patch.dict(ui.os.environ),
            patch("tkinter.Tk", side_effect=WindowReached) as create_window,
        ):
            try:
                ui.main()
            except WindowReached:
                create_window.assert_called_once_with(className="Branespace")
                return True
            except SystemExit as error:
                self.assertEqual(error.code, 2)
                create_window.assert_not_called()
                return False
            except files.DesktopServiceError:
                create_window.assert_not_called()
                raise
        self.fail("Desktop entry did not reach its guarded window boundary")

    def test_native_verbatim_interpreter_reaches_window_entry(self):
        self.assertTrue(self.enter_window("\\\\?\\" + str(self.executable), str(self.script)))

    def test_native_verbatim_script_reaches_window_entry(self):
        self.assertTrue(self.enter_window(str(self.executable), "\\\\?\\" + str(self.script)))

    def test_rejected_user_context_fails_before_tk(self):
        self.context.side_effect = files.DesktopServiceError("desktop_user_required")
        with self.assertRaisesRegex(files.DesktopServiceError, "desktop_user_required"):
            self.enter_window(str(self.executable), str(self.script))

    def test_other_interpreters_scripts_and_remote_roots_fail_before_tk(self):
        for executable, script in (
            (str(self.executable.with_name("python.exe")), str(self.script)),
            (str(self.root / "other/runtime/pythonw.exe"), str(self.script)),
            (str(self.executable), str(self.script.with_name("other.py"))),
            ("\\\\?\\UNC\\server\\share\\runtime\\pythonw.exe", str(self.script)),
        ):
            with (
                self.subTest(executable=executable, script=script),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                self.assertFalse(self.enter_window(executable, script))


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
