"""Bound native-command output and preserve the last explicit instance choice."""

import json
import os
import queue
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tools.web_shell.native import desktop_ui as ui


class DesktopProtocolTests(unittest.TestCase):
    def test_linux_apply_update_hands_off_the_reviewed_offer_without_an_instance(self):
        from branespace.app.runtime.desktop import application

        with patch.object(ui.sys, "platform", "linux"):
            commands = ui.NativeCommands(Path("/opt/branespace"), Path("/actual-user"))
            with (
                patch.object(
                    application,
                    "launch_application_update",
                    return_value={"state": "update_launch", "status": "launched"},
                ) as launch,
                patch.object(commands, "spawn") as spawn,
            ):
                reply = commands.request(
                    "apply-update", Path("/private-instance"), expected_update="a" * 64
                )
            launch.assert_called_once_with(Path("/opt/branespace"), expected_proposal="a" * 64)
            self.assertEqual(reply["status"], "launched")
            spawn.assert_not_called()

    def recovery_window(self, phase):
        window = ui.DesktopWindow.__new__(ui.DesktopWindow)
        window.busy = window.closing = window.start_at_login = window.checking_updates = False
        window.opening = False
        window.background_registered = True
        window.foreground = window.expected_update = None
        window.home = Path("/disposable-instance")
        window.state = "prepared" if phase == "incomplete" else "needs_attention"
        window.reason = "package_registration_" + phase
        window.buttons = {
            name: Mock()
            for name in (
                "open",
                "enable",
                "disable",
                "pair",
                "stop",
                "choose",
                "storage",
                "update",
                "refresh",
                "check",
            )
        }
        window.heading, window.detail, window.location = Mock(), Mock(), Mock()
        window.view = Mock()
        window.perform, window.confirm = Mock(), Mock(return_value=True)
        return window

    def test_interrupted_update_offers_reviewed_repair_on_linux_and_windows(self):
        for platform in ("linux", "win32"):
            with self.subTest(platform=platform), patch.object(ui.sys, "platform", platform):
                window = self.recovery_window("retiring")
                window.reason = "update_incomplete"
                window.epoch = 0
                window.refresh, window._request = Mock(), Mock()
                window.render()
                window.buttons["update"].state.assert_called_once_with(["!disabled"])
                window.buttons["update"].configure.assert_called_once_with(
                    text="Repair interrupted update…"
                )
                window.buttons["update"].grid.assert_called_once()
                for action in ("open", "storage", "disable"):
                    window.buttons[action].state.assert_called_once_with(["disabled"])
                window.update()
                window.perform.assert_called_once_with("package-repair-plan")
                window.confirm.assert_not_called()
                window.finish_package_review(
                    {"state": "package_update_repair_ready", "expected_update": "a" * 64}
                )
                window.confirm.assert_called_once()
                window._request.assert_called_once_with(
                    "package-repair", "action", expected_update="a" * 64
                )
                window.refresh.assert_called_once()

    def test_incomplete_registration_projects_the_normal_enable_action(self):
        window = self.recovery_window("incomplete")
        window.render()
        window.buttons["enable"].state.assert_called_once_with(["!disabled"])
        window.buttons["enable"].configure.assert_called_once_with(
            text="Finish enabling background startup"
        )
        window.buttons["open"].state.assert_called_once_with(["disabled"])
        window.enable()
        window.perform.assert_called_once_with("enable")

    def test_retiring_registration_projects_only_its_removal_action(self):
        window = self.recovery_window("retiring")
        window.render()
        window.buttons["disable"].state.assert_called_once_with(["!disabled"])
        window.buttons["disable"].configure.assert_called_once_with(
            text="Finish disabling background startup…"
        )
        window.buttons["open"].state.assert_called_once_with(["disabled"])
        window.buttons["enable"].state.assert_called_once_with(["disabled"])
        window.disable()
        window.perform.assert_called_once_with("disable")

    def test_only_closed_fields_cross_the_presentation_boundary(self):
        value = {
            "state": "app_update_required",
            "reason": "",
            "start_at_login": True,
            "background_registered": True,
            "expected_update": "a" * 64,
            "url": "private pairing payload",
            "exception": "private database payload",
        }
        self.assertEqual(
            ui.clean_reply(json.dumps(value).encode()),
            {
                key: value[key]
                for key in (
                    "state",
                    "reason",
                    "start_at_login",
                    "background_registered",
                    "expected_update",
                )
            },
        )
        self.assertEqual(
            ui.clean_reply(b'{"state":"needs_attention","reason":"private payload"}'),
            {"state": "needs_attention", "reason": "operation_failed"},
        )

    def test_invalid_ambiguous_or_oversized_output_does_not_claim_success(self):
        for raw in (
            b"not json",
            b"[]",
            b"{}",
            b'{"state":[]}',
            b'{"state":"future"}',
            b'{"state":"stopped","state":"running"}',
            b" " * 8193,
            b"\xff",
        ):
            with self.subTest(raw=raw[:80]):
                self.assertEqual(ui.clean_reply(raw)["state"], "needs_attention")
        result = ui.clean_reply(
            b'{"state":"running","start_at_login":1,"background_registered":1,"expected_update":"not a digest"}'
        )
        self.assertNotIn("start_at_login", result)
        self.assertNotIn("background_registered", result)
        self.assertNotIn("expected_update", result)

    def test_commands_preserve_desktop_session_but_strip_injection_and_credentials(self):
        commands = ui.NativeCommands(Path("/private application"), Path("/actual user"))
        with (
            patch.dict(
                os.environ,
                {
                    "DISPLAY": ":42",
                    "DBUS_SESSION_BUS_ADDRESS": "unix:path=/session/bus",
                    "PYTHONPATH": "/injected",
                    "LD_PRELOAD": "/injected.so",
                    "BROWSER": "/injected",
                    "OPENAI_API_KEY": "test-only",
                    "HOME": "/wrong",
                },
                clear=True,
            ),
            patch.object(ui.subprocess, "Popen") as spawn,
        ):
            commands.spawn("open", Path("/instance with spaces"), foreground=True)
        args, options = spawn.call_args
        self.assertEqual(
            args[0],
            [
                "/private application/bin/branespace",
                "shell",
                "desktop",
                "open",
                "--resources",
                "/private application",
                "--home",
                "/instance with spaces",
            ],
        )
        self.assertEqual(
            options["env"],
            {
                "DISPLAY": ":42",
                "DBUS_SESSION_BUS_ADDRESS": "unix:path=/session/bus",
                "HOME": "/actual user",
                "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            },
        )
        self.assertEqual(options["cwd"], "/")
        self.assertEqual(options["stdout"], subprocess.DEVNULL)
        self.assertEqual(options["stderr"], subprocess.DEVNULL)

    def test_linux_browser_actions_preserve_only_protected_system_desktop_registries(self):
        def metadata(path):
            if path == Path("/missing"):
                raise FileNotFoundError
            user = 1000 if path == Path("/home/person") else 0
            mode = stat.S_IFDIR | (0o775 if path == Path("/writable") else 0o755)
            if path == Path("/indirect") or path == Path("/redirected/applications"):
                mode = stat.S_IFLNK | 0o777
            return os.stat_result((mode, 0, 0, 0, user, 0, 0, 0, 0, 0))

        configured = (
            "/usr/share:/home/person/share:/writable/share:/indirect/data:"
            "/var/lib/snapd/desktop:/redirected:/missing:relative:/unsafe/../other:/usr/share"
        )
        with (
            patch.object(ui.sys, "platform", "linux"),
            patch.dict(os.environ, {"XDG_DATA_DIRS": configured}, clear=True),
            patch.object(Path, "lstat", metadata),
            patch.object(ui.subprocess, "Popen") as spawn,
        ):
            commands = ui.NativeCommands(Path("/app"), Path("/home/person"))
            for action in ("open", "pair", "storage-review", "update-review", "origin-rebind"):
                with self.subTest(action=action):
                    commands.spawn(
                        action,
                        Path("/instance"),
                        confirm_origin_rebind=(action == "origin-rebind"),
                    )
                    self.assertEqual(
                        spawn.call_args.kwargs["env"]["XDG_DATA_DIRS"],
                        "/usr/share:/var/lib/snapd/desktop",
                    )
            commands.spawn("status", Path("/instance"))
            self.assertNotIn("XDG_DATA_DIRS", spawn.call_args.kwargs["env"])
            os.environ["XDG_DATA_DIRS"] = "/home/person/share"
            commands.spawn("open", Path("/instance"))
            self.assertNotIn("XDG_DATA_DIRS", spawn.call_args.kwargs["env"])

    def test_update_check_output_is_bounded_and_cannot_become_instance_status(self):
        reply = {
            "state": "update_check",
            "status": "available",
            "installed_version": "1.0.0",
            "installed_revision": 1,
            "available_version": "1.0.1rc1",
            "available_revision": 2,
            "checked_at": 1792540000,
            "proposal_sha256": "a" * 64,
        }
        self.assertEqual(ui.clean_reply(json.dumps({**reply, "url": "private"}).encode()), reply)
        for field, value in (
            ("status", []),
            ("checked_at", True),
            ("available_version", "secret/path"),
            ("installed_revision", 0),
            ("available_version", "1.0.1\n"),
        ):
            with self.subTest(field=field):
                actual = ui.clean_reply(json.dumps({**reply, field: value}).encode())
                self.assertEqual(actual, {"state": "update_check", "status": "failed"})
        result = self.run_child("print(" + repr(json.dumps(reply)) + ")")
        self.assertEqual(result["state"], "needs_attention")

    def test_unknown_actions_and_mismatched_update_tokens_never_spawn(self):
        commands = ui.NativeCommands(Path("/app"), Path("/user"))
        with patch.object(ui.subprocess, "Popen") as spawn:
            for action, digest in (
                ("delete", None),
                ("open", "a" * 64),
                ("update-review", "bad"),
                ("package-repair", "bad"),
                ("origin-rebind", None),
            ):
                with self.subTest(action=action), self.assertRaises(ValueError):
                    commands.spawn(action, Path("/instance"), expected_update=digest)
            with self.assertRaises(ValueError):
                commands.spawn("open", Path("/instance"), confirm_origin_rebind=True)
            spawn.assert_not_called()
            commands.spawn("origin-rebind", Path("/instance"), confirm_origin_rebind=True)
            self.assertEqual(spawn.call_args.args[0][-1], "--confirm-origin-rebind")
            commands.spawn("update-review", Path("/instance"), expected_update="a" * 64)
            self.assertEqual(spawn.call_args.args[0][-2:], ["--expected-update", "a" * 64])
            commands.spawn("package-repair", Path("/instance"), expected_update="b" * 64)
            self.assertEqual(spawn.call_args.args[0][-2:], ["--expected-update", "b" * 64])

    def run_child(self, source, *, timeout=2):
        commands = ui.NativeCommands(Path("/unused"), Path("/unused"))
        process = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", source],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        with patch.object(commands, "spawn", return_value=process) as spawn:
            reply = commands.request("status", Path("/unused"), timeout=timeout)
        self.assertEqual(spawn.call_count, 1)
        self.assertIsNotNone(process.poll())
        return reply

    def test_real_child_output_is_bounded_and_nonzero_success_is_rejected(self):
        self.assertEqual(self.run_child('print(\'{"state":"running"}\')')["state"], "running")
        for source in (
            'print(\'{"state":"running"}\'); raise SystemExit(1)',
            'print("x" * 10000)',
            "import time; time.sleep(5)",
        ):
            with self.subTest(source=source):
                self.assertEqual(
                    self.run_child(source, timeout=0.2),
                    {
                        "state": "needs_attention",
                        "reason": "operation_unverified",
                    },
                )

    def test_enable_shows_immediate_progress_uses_extended_budget_and_renders_service_attention(
        self,
    ):
        commands = ui.NativeCommands(Path("/unused"), Path("/unused"))
        observed_deadlines = []

        def fake_read(process, deadline):
            observed_deadlines.append(deadline - now)
            return b'{"state":"running"}'

        now = 1000.0
        for action, expected_budget in (("status", 120), ("enable", 180), ("resume", 180)):
            proc = Mock()
            proc.returncode = 0
            proc.stdout = Mock()
            with (
                patch.object(commands, "spawn", return_value=proc),
                patch.object(ui.time, "monotonic", return_value=now),
                patch.object(ui, "read_response", side_effect=fake_read),
            ):
                self.assertEqual(commands.request(action, Path("/unused"))["state"], "running")
            self.assertEqual(observed_deadlines[-1], expected_budget)

        window = self.recovery_window("incomplete")
        window.state, window.reason = "prepared", ""
        window.enabling = window.awaiting_pairing = window.polling_pairing = False
        window.enable()
        self.assertTrue(window.enabling)
        window.view.show_open_progress.assert_called_with(True)
        window.heading.configure.assert_called_with(text="Enabling background startup…")
        window.perform.assert_called_once_with("enable")
        window.enable()
        window.perform.assert_called_once()

        window.enabling = False
        window.state, window.reason = "needs_attention", "startup_failed"
        window.background_registered = True
        window.render()
        window.heading.configure.assert_called_with(text="Background startup needs attention")

    def test_occupied_saved_origin_offers_confirmed_rebind_and_waits_for_new_foreground_before_pairing_poll(
        self,
    ):
        window = self.recovery_window("retiring")
        window.reason = "shell_origin_in_use"
        window.start_at_login = True
        window.enabling = window.awaiting_pairing = window.rebinding_origin = False
        window.launch, window.review = Mock(), Mock()
        window.render()
        window.heading.configure.assert_called_with(text="Background startup needs attention")
        window.buttons["update"].state.assert_called_once_with(["!disabled"])
        window.buttons["update"].configure.assert_called_once_with(text="Use a new local port…")
        window.buttons["update"].grid.assert_called_once()
        window.buttons["open"].state.assert_called_once_with(["!disabled"])
        window.confirm.return_value = False
        window.update()
        window.launch.assert_not_called()
        window.review.assert_not_called()
        self.assertFalse(window.rebinding_origin)
        for login, reason in ((False, "shell_origin_in_use"), (True, "origin_rebind_incomplete")):
            with self.subTest(login=login, reason=reason):
                window = self.recovery_window("retiring")
                window.reason = reason
                window.start_at_login = window.background_registered = login
                window.enabling = window.awaiting_pairing = window.rebinding_origin = False
                window.report_failure = False
                window.epoch, window.results = 0, queue.SimpleQueue()
                window.commands, window.root, window.dialogs = Mock(), Mock(), Mock()
                window.commands.spawn.return_value.poll.return_value = None
                window.first_observation = window.polling = False
                window.next_refresh = float("inf")
                window.confirm.return_value = True
                window.update()
                window.commands.spawn.assert_called_once_with(
                    "origin-rebind",
                    window.home,
                    foreground=True,
                    expected_update=None,
                    confirm_origin_rebind=True,
                )
                stale = {
                    "state": "needs_attention",
                    "reason": window.reason,
                    "start_at_login": login,
                }
                window.results.put(("status", window.epoch, stale))
                window.tick()
                self.assertEqual(window.state, "starting")
                self.assertFalse(window.awaiting_pairing)
                window.buttons["update"].state.assert_called_with(["disabled"])
                window.buttons["open"].state.assert_called_with(["disabled"])
                window.results.put(
                    ("status", window.epoch, {"state": "foreground", "start_at_login": login})
                )
                window.tick()
                self.assertFalse(window.rebinding_origin)
                self.assertEqual(window.awaiting_pairing, login)
                self.assertEqual(window.enabling, login)

                # A foreground port-conflict exit updates status without generic database advice.
                window.commands.request.return_value = stale
                window.commands.spawn.return_value.poll.return_value = 1
                window.commands.spawn.return_value.returncode = 1
                window.tick()
                window.dialogs.showerror.assert_not_called()
                window.results.put(("status", window.epoch, stale))
                window.tick()
                window.dialogs.showerror.assert_not_called()
                self.assertEqual(window.reason, reason)


class DesktopPreferencesTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.preferences = ui.Preferences(self.root / "preferences")
        self.default = self.root / "unused instance"

    def test_missing_preferences_do_not_create_an_instance_or_directory(self):
        self.assertEqual(self.preferences.load(self.default), self.default)
        self.assertFalse(self.default.exists())
        self.assertFalse(self.preferences.directory.exists())

    def test_explicit_choice_is_private_and_survives_reopening(self):
        self.preferences.save(self.default)
        self.assertEqual(self.preferences.load(self.root / "other"), self.default)
        self.assertEqual(self.preferences.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.preferences.directory.stat().st_mode & 0o777, 0o700)
        self.assertFalse(self.default.exists())

    def test_redirected_saved_instance_never_silently_selects_another_home(self):
        self.default.mkdir()
        self.preferences.save(self.default)
        other = self.root / "different instance"
        self.default.rename(other)
        self.default.symlink_to(other)
        with self.assertRaises(ValueError):
            self.preferences.load(self.root / "fallback")

    def test_redirected_preference_parent_is_rejected_on_load_and_save(self):
        self.preferences.save(self.default)
        alias = self.root / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        redirected = ui.Preferences(alias / "preferences")
        with self.assertRaises(ValueError):
            redirected.load(self.default)
        with self.assertRaises(ValueError):
            redirected.save(self.default)

    def test_invalid_or_public_preference_is_preserved_and_not_reset(self):
        self.preferences.save(self.default)
        for raw in (b"invalid", b'{"home":"/a","home":"/b"}', b'{"home":"relative"}'):
            self.preferences.path.write_bytes(raw)
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.preferences.load(self.default)
            self.assertEqual(self.preferences.path.read_bytes(), raw)
        self.preferences.path.chmod(0o644)
        with self.assertRaises(ValueError):
            self.preferences.save(self.default)
        self.assertEqual(self.preferences.path.read_bytes(), raw)

    def test_linked_preferences_and_control_character_paths_are_rejected(self):
        self.preferences.save(self.default)
        linked = self.root / "linked"
        os.link(self.preferences.path, linked)
        with self.assertRaises(ValueError):
            self.preferences.load(self.default)
        linked.unlink()
        self.preferences.path.unlink()
        self.preferences.path.symlink_to(self.root / "missing")
        with self.assertRaises((OSError, ValueError)):
            self.preferences.load(self.default)
        for value in ("", "relative", "/", "/home/bad\nname"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ui.instance_path(value)


@unittest.skipUnless(sys.platform == "darwin", "native macOS presentation")
class MacUpdateMessageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="brane-update-message-")
        cls.addClassCleanup(cls.directory.cleanup)
        root = Path(cls.directory.name)
        source = Path(ui.__file__).parent.parent / "distribution/DesktopApp.swift"
        probe = root / "message.swift"
        probe.write_text(
            source.read_text().split("// Presentation only.", 1)[0]
            + """
let data = FileHandle.standardInput.readDataToEndOfFile()
let value = try JSONSerialization.jsonObject(with: data) as! [String: Any]
print(desktopUpdateCheckMessage(value, installationOwner: CommandLine.arguments.dropFirst().first))
"""
        )
        cls.binary = root / "message"
        subprocess.run(
            [
                "/usr/bin/xcrun",
                "swiftc",
                "-swift-version",
                "5",
                "-framework",
                "AppKit",
                "-module-cache-path",
                str(root / "cache"),
                str(probe),
                "-o",
                str(cls.binary),
            ],
            capture_output=True,
            check=True,
            timeout=60,
        )

    def message(self, installation_owner="direct", **changes):
        value = {
            "state": "update_check",
            "status": "available",
            "installed_version": "1.0.0",
            "installed_revision": 1,
            "available_version": "1.1.0",
            "available_revision": 2,
            "checked_at": 1792540000,
            "proposal_sha256": "a" * 64,
            **changes,
        }
        result = subprocess.run(
            [str(self.binary), installation_owner],
            input=json.dumps(value).encode(),
            capture_output=True,
            check=True,
            timeout=5,
        )
        self.assertEqual(result.stderr, b"")
        return result.stdout.decode()

    def test_available_no_newer_and_unconfigured_results_are_distinct(self):
        message = self.message()
        self.assertIn("1.1.0 (build 2) is available", message)
        self.assertIn("Installed: 1.0.0 (build 1)", message)
        self.assertIn("Checked:", message)
        command = "brew upgrade --cask branespaceai/tap/branespace"
        self.assertNotIn(command, message)
        self.assertIn(command, self.message("homebrew"))
        self.assertNotIn(command, self.message("homebrew", status="none"))
        self.assertNotIn(command, self.message("homebrew", available_version="invalid"))
        self.assertIn("No newer compatible version is listed", self.message(status="none"))
        self.assertIn("not configured", self.message(status="not_configured"))
        self.assertIn("does not support", self.message(status="unsupported"))

    def test_invalid_or_failed_checks_never_display_up_to_date_or_arbitrary_text(self):
        for changes in (
            {"status": "failed"},
            {"status": []},
            {"checked_at": True},
            {"available_version": "private/path"},
            {"available_version": "1.0.0\n"},
            {"available_revision": 0},
            {"installed_revision": 1.2},
        ):
            with self.subTest(changes=changes):
                self.assertEqual(
                    self.message(**changes).strip(),
                    "The update check could not finish. Check your connection and try again.",
                )
