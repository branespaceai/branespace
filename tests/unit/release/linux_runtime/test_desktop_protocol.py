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
        names = "open enable disable pair stop choose storage update refresh check"
        window.buttons = {name: Mock() for name in names.split()}
        window.heading, window.detail, window.location = Mock(), Mock(), Mock()
        window.view = Mock()
        window.perform, window.confirm = Mock(), Mock(return_value=True)
        window.epoch, window.results = 0, queue.SimpleQueue()
        window.commands, window.root, window.dialogs = Mock(), Mock(), Mock()
        window.commands.spawn.return_value.poll.return_value = None
        window.first_observation = window.polling = False
        window.next_refresh = float("inf")
        return window

    def test_unsupported_windows_shows_the_requirement_without_offering_setup_or_storage(self):
        window = self.recovery_window("incomplete")
        window.results.put(
            ("status", window.epoch, {"state": "needs_attention", "reason": "setup_host"})
        )
        window.tick()
        window.detail.configure.assert_called_with(text=ui.MESSAGES["setup_host"])
        for name in ("open", "storage"):
            window.buttons[name].state.assert_called_with(["disabled"])
        window.commands.spawn.assert_not_called()

    def test_opening_a_prepared_workspace_keeps_open_progress_until_ready(self):
        window = self.recovery_window("incomplete")
        window.reason, window.background_registered = "", False
        window.open()
        for state in ("prepared", "prepared", "foreground"):
            window.results.put(("status", window.epoch, {"state": state}))
            window.tick()
            if state == "prepared":
                window.heading.configure.assert_called_with(text="Opening Branespace…")
                self.assertIn("Refresh status", window.detail.configure.call_args.kwargs["text"])
                window.buttons["refresh"].state.assert_called_with(["!disabled"])
                window.buttons["open"].state.assert_called_with(["disabled"])
                window.open()
        self.assertFalse(window.opening)
        self.assertEqual(window.state, "foreground")
        detail = window.detail.configure.call_args.kwargs["text"]
        self.assertIn("If prompted, finish pairing", detail)
        # A child restart also briefly leaves a live supervisor without a reachable Core.
        window.results.put(("status", window.epoch, {"state": "prepared"}))
        window.tick()
        window.heading.configure.assert_called_with(text="Starting Branespace")
        self.assertNotIn("database", window.detail.configure.call_args.kwargs["text"])
        window.commands.spawn.assert_called_once()
        window.perform.assert_not_called()

    def test_unconfirmed_status_does_not_consume_a_failed_open(self):
        window = self.recovery_window("incomplete")
        window.reason, window.background_registered = "", False
        window._request = Mock()
        window.open()
        window.foreground.poll.return_value = window.foreground.returncode = 1
        window.tick()
        for _ in range(2):
            reply = {"state": "needs_attention", "reason": "operation_unverified"}
            window.results.put(("status", window.epoch, reply))
            window.tick()
            window.detail.configure.assert_called_with(text=ui.MESSAGES["operation_unverified"])
            window.dialogs.showerror.assert_not_called()
            self.assertFalse(window.polling)
            window.refresh()
            self.assertTrue(window.polling)
        for _ in range(2):
            window.results.put(("status", window.epoch, {"state": "prepared"}))
            window.tick()
        window.dialogs.showerror.assert_called_once_with(
            *ui._TEXT["workspace_stopped"], parent=window.root
        )
        title, detail = window.dialogs.showerror.call_args.args
        self.assertEqual(title, "This launch stopped")
        self.assertLess(detail.index("another window"), detail.index("Open Branespace"))
        window.commands.spawn.assert_called_once()

    def test_failed_launch_with_a_live_workspace_does_not_diagnose_a_database_problem(self):
        for state in ("foreground", "starting", "running"):
            with self.subTest(state=state):
                window = self.recovery_window("incomplete")
                window.state, window.reason = "foreground", ""
                window._request = Mock()
                window.open()
                window.foreground.poll.return_value = window.foreground.returncode = 1
                window.tick()
                unsure = {"state": "needs_attention", "reason": "operation_unverified"}
                window.results.put(("status", window.epoch, unsure))
                window.tick()
                window.dialogs.showerror.assert_not_called()
                for _ in range(2):
                    window.results.put(("status", window.epoch, {"state": state}))
                    window.tick()
                self.assertEqual(window.state, state)
                window.dialogs.showerror.assert_called_once()
                title, detail = window.dialogs.showerror.call_args.args
                self.assertIn("request", title)
                self.assertIn("browser", detail)
                self.assertIn("Refresh status", detail)
                self.assertNotIn("database", detail)
                window.commands.spawn.assert_called_once()
                window.perform.assert_not_called()

    def test_update_guidance_supersedes_a_failed_launch(self):
        for state in ("app_update_required", "update_review_required"):
            with self.subTest(state=state):
                window = self.recovery_window("incomplete")
                window.report_failure = True
                window.results.put(("status", window.epoch, {"state": state}))
                window.tick()
                window.heading.configure.assert_called_with(text=ui._TEXT["states"][state][0])
                self.assertFalse(window.report_failure)
                window.dialogs.showerror.assert_not_called()

    def test_repeat_open_keeps_specific_guidance_and_scopes_the_browser_hint(self):
        for kind, reason, hint in (
            ("open", "operation_failed", "Refresh status"),
            ("open", "service_busy", ui.MESSAGES["service_busy"]),
            ("open", "operation_unverified", ui.MESSAGES["operation_unverified"]),
            ("action", "operation_failed", ui.GENERIC_ERROR),
        ):
            with self.subTest(kind=kind, reason=reason):
                window = self.recovery_window("incomplete")
                window.state, window.reason, window.busy = "foreground", "", True
                window._request = Mock()
                failure = {"state": "needs_attention", "reason": reason}
                window.results.put((kind, window.epoch, failure))
                window.tick()
                window.dialogs.showerror.assert_called_once()
                self.assertIn(hint, window.dialogs.showerror.call_args.args[1])
                window._request.assert_called_once_with("status", "status")
                window.commands.spawn.assert_not_called()

    def test_failed_first_use_restores_setup_without_a_modal_or_automatic_retry(self):
        window = self.recovery_window("incomplete")
        window.state, window.reason, window.background_registered = "setup_required", "", False
        window._request = Mock()

        def observe(state="setup_required", reason=""):
            window.results.put(("status", window.epoch, {"state": state, "reason": reason}))
            window.tick()

        def fail_child(state="setup_required", reason=""):
            window.foreground.poll.return_value = window.foreground.returncode = 1
            window.tick()
            observe(state, reason)

        window.open()
        observe()
        self.assertEqual(window.state, "setting_up")
        fail_child()
        observe()
        window.heading.configure.assert_called_with(text="Setup stopped")
        window.buttons["open"].configure.assert_called_with(text="Set up Branespace")
        window.buttons["open"].state.assert_called_with(["!disabled"])
        window.commands.spawn.assert_called_once()
        observe("foreground")
        self.assertIn("Keep this window open", window.detail.configure.call_args.kwargs["text"])
        observe()
        window.dialogs.showerror.assert_not_called()
        window.heading.configure.assert_called_with(text="Welcome to Branespace")
        window.open()
        fail_child("needs_attention", "operation_unverified")
        observe()
        window.heading.configure.assert_called_with(text="Setup stopped")
        window.dialogs.showerror.assert_not_called()
        for action, state in (("open", "prepared"), ("storage-review", "setup_required")):
            window.launch(action)
            fail_child(state)
            window.dialogs.showerror.assert_called_once()
            if state == "prepared":
                title, message = window.dialogs.showerror.call_args.args
                self.assertIn("stopped", title)
                self.assertIn("original browser tab", message)
                self.assertIn("before saving again", message)
                self.assertNotIn("Check saved setup", message)
                self.assertNotIn("database", message)
            window.dialogs.showerror.reset_mock()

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

    def test_denied_termination_still_observes_child_and_reports_uncertainty(self):
        commands = ui.NativeCommands.__new__(ui.NativeCommands)
        commands.spawn = Mock()
        child = commands.spawn.return_value
        child.poll.return_value = None
        child.terminate.side_effect = PermissionError("private diagnostic")
        child.stdout.close.side_effect = OSError("private close diagnostic")
        child.wait.side_effect = subprocess.TimeoutExpired("status", 5)
        with (
            patch.object(ui, "read_response", side_effect=TimeoutError),
            patch.object(ui.threading, "Thread") as observer,
        ):
            reply = commands.request("status", Path("/unused"))
        self.assertEqual(reply, {"state": "needs_attention", "reason": "operation_unverified"})
        commands.spawn.assert_called_once()
        child.terminate.assert_called_once_with()
        child.wait.assert_called_once_with(timeout=5)
        observer.assert_called_once_with(target=child.wait, daemon=True)
        observer.return_value.start.assert_called_once_with()
        child.stdout.close.assert_called_once_with()
        child.kill.assert_not_called()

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
