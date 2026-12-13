import os
import signal
import time
import unittest
from dataclasses import replace
from unittest.mock import MagicMock, patch

from branespace.app.runtime.desktop import runner
from branespace.app.runtime.desktop.files import DesktopServiceError, write_bytes
from tests.unit.app.desktop.fixtures import prepared


class DesktopRunnerTests(unittest.TestCase):
    def test_windows_login_requires_active_shared_registration_before_core(self):
        from branespace.app.runtime.custody.registrations import SharedPackageRegistration

        paths, selected = prepared(self)
        paths = replace(paths, platform="win32", local_state_home=paths.user_home / "local")
        shared = MagicMock()
        shared.require_active.side_effect = DesktopServiceError("package_registration_incomplete")
        with (
            patch.object(runner, "load", return_value=selected),
            patch.object(runner, "read_state", return_value={"state": "stopped", "attempts": []}),
            patch.object(runner, "record") as record,
            patch.object(
                SharedPackageRegistration, "for_selection", return_value=shared
            ) as inventory,
            patch.object(runner, "start_web_shell") as start,
        ):
            self.assertEqual(runner._run_owned(paths), 0)
        inventory.assert_called_once_with(paths, selected)
        shared.require_active.assert_called_once()
        start.assert_not_called()
        self.assertEqual(record.call_args.kwargs["reason"], "startup_failed")

    def test_resumed_service_reports_readiness_only_after_supervisor_start(self):
        paths, selected = prepared(self)
        session = MagicMock()
        session.wait.return_value = 0
        observed = []
        custody = object()

        def ready():
            observed.append(runner.read_state(paths)["state"])
            session.__enter__.assert_called_once()
            session.wait.assert_not_called()

        with patch.object(runner, "start_web_shell", return_value=session) as start:
            runner._run_owned(
                paths, native_custody=custody, expected_selection=selected, on_running=ready
            )
        self.assertEqual(observed, ["running"])
        self.assertIs(start.call_args.kwargs["native_custody"], custody)
        session.__exit__.assert_called_once()

    def test_failed_resume_does_not_report_completion_and_settles_children(self):
        paths, selected = prepared(self)
        session = MagicMock()
        ready = MagicMock(side_effect=DesktopServiceError("update_registration_changed"))
        with patch.object(runner, "start_web_shell", return_value=session):
            runner._run_owned(
                paths, native_custody=object(), expected_selection=selected, on_running=ready
            )
        ready.assert_called_once()
        session.__exit__.assert_called_once()
        session.wait.assert_not_called()
        self.assertEqual(runner.read_state(paths)["reason"], "startup_failed")

    def test_resume_cannot_launch_a_different_saved_selection(self):
        paths, selected = prepared(self)
        with patch.object(runner, "start_web_shell") as start:
            runner._run_owned(
                paths, expected_selection=replace(selected, installation_id="different")
            )
        start.assert_not_called()
        self.assertEqual(runner.read_state(paths)["reason"], "startup_failed")

    def test_automatic_start_rejects_a_different_python_environment(self):
        paths, selected = prepared(self)
        changed = replace(selected, interpreter=paths.directory / "different-python")
        with (
            patch.object(runner, "load", return_value=changed),
            patch.object(runner, "start_web_shell") as start,
        ):
            self.assertEqual(runner.run(paths), 0)
        start.assert_not_called()
        self.assertEqual(runner.read_state(paths)["reason"], "startup_failed")

    def test_quiet_start_uses_supervisor_and_restores_signal_handler(self):
        paths, selected = prepared(self)
        session = MagicMock()
        session.wait.return_value = 0
        prior = signal.getsignal(signal.SIGTERM)
        with patch.object(runner, "start_web_shell", return_value=session) as start:
            self.assertEqual(runner.run(paths), 0)
        self.assertEqual(signal.getsignal(signal.SIGTERM), prior)
        self.assertEqual(start.call_args.args, (selected.spec,))
        self.assertNotIn("setup_launch_sink", start.call_args.kwargs)
        with self.assertRaisesRegex(DesktopServiceError, "interactive_setup_required"):
            start.call_args.kwargs["trusted_launch_sink"]("secret launch")
        session.__exit__.assert_called_once()
        self.assertEqual(runner.read_state(paths)["state"], "stopped")

    def test_child_recovery_exhaustion_does_not_restart_outer_service(self):
        paths, _selected = prepared(self)
        session = MagicMock()
        session.wait.return_value = 1
        with patch.object(runner, "start_web_shell", return_value=session):
            # Exit 0 intentionally tells launchd not to reset the exhausted
            # inner supervisor by launching another one indefinitely.
            self.assertEqual(runner.run(paths), 0)
        self.assertEqual(runner.read_state(paths)["reason"], "runtime_recovery_failed")

    def test_later_login_does_not_clear_a_recorded_failure(self):
        paths, _selected = prepared(self)
        for reason in (
            "startup_failed",
            "runtime_recovery_failed",
            "recovery_limit",
            "plugin_preparation_failed",
        ):
            with self.subTest(reason=reason):
                runner.record(paths, "needs_attention", attempts=[1], reason=reason)
                with patch.object(runner, "start_web_shell") as start:
                    self.assertEqual(runner.run(paths), 0)
                start.assert_not_called()
                self.assertEqual(runner.read_state(paths)["reason"], reason)

    def test_outer_crash_attempts_survive_process_replacement_and_are_bounded(self):
        paths, _selected = prepared(self)
        stamps = [time.time()] * runner.START_LIMIT
        runner.record(paths, "starting", attempts=stamps)
        with patch.object(runner, "start_web_shell") as start:
            self.assertEqual(runner.run(paths), 0)
            start.assert_not_called()
        self.assertEqual(runner.read_state(paths)["reason"], "recovery_limit")

    def test_clean_stop_and_next_login_do_not_exhaust_crash_recovery(self):
        for interrupted in (False, True):
            with self.subTest(interrupted=interrupted):
                paths, _selected = prepared(self)
                session = MagicMock()
                session.wait.return_value = 0
                if interrupted:
                    session.wait.side_effect = KeyboardInterrupt
                with (
                    patch.object(runner.time, "time", return_value=1000.0),
                    patch.object(runner, "start_web_shell", return_value=session) as start,
                ):
                    for _ in range(runner.START_LIMIT + 1):
                        self.assertEqual(runner.run(paths), 0)
                    self.assertEqual(start.call_count, runner.START_LIMIT + 1)
                self.assertEqual(runner.read_state(paths)["state"], "stopped")
                self.assertEqual(runner.read_state(paths)["attempts"], [])

    def test_uncertain_stop_keeps_retry_history_and_blocks_next_login(self):
        paths, _selected = prepared(self)
        session = MagicMock()
        session.wait.side_effect = KeyboardInterrupt
        session.__exit__.side_effect = RuntimeError("fixture unsettled child")
        with patch.object(runner, "start_web_shell", return_value=session) as start:
            self.assertEqual(runner.run(paths), 0)
            state = runner.read_state(paths)
            self.assertEqual(state["state"], "needs_attention")
            self.assertEqual(len(state["attempts"]), 1)
            self.assertEqual(runner.run(paths), 0)
            self.assertEqual(runner.read_state(paths), state)
        start.assert_called_once()

    def test_startup_exception_is_retained_without_private_exception_text(self):
        paths, _selected = prepared(self)
        with patch.object(
            runner, "start_web_shell", side_effect=ValueError("private-handoff-canary")
        ):
            self.assertEqual(runner.run(paths), 0)
        self.assertEqual(runner.read_state(paths)["reason"], "startup_failed")
        self.assertNotIn("canary", paths.state.read_text())

    def test_occupied_saved_origin_records_distinct_reason_without_probing_listener(self):
        from branespace.app.runtime.web_shell.supervisor import WebShellOriginInUseError

        paths, _selected = prepared(self)
        with patch.object(
            runner,
            "start_web_shell",
            side_effect=WebShellOriginInUseError("saved Web Shell origin port is unavailable."),
        ):
            self.assertEqual(runner.run(paths), 0)
        self.assertEqual(runner.read_state(paths)["state"], "needs_attention")
        self.assertEqual(runner.read_state(paths)["reason"], "shell_origin_in_use")
        with patch.object(runner, "start_web_shell") as retry:
            self.assertEqual(runner.run(paths), 0)
        retry.assert_not_called()

    def test_sigterm_during_ready_wait_settles_session(self):
        paths, _selected = prepared(self)
        session = MagicMock()
        session.wait.side_effect = KeyboardInterrupt
        with patch.object(runner, "start_web_shell", return_value=session):
            self.assertEqual(runner.run(paths), 0)
        session.__exit__.assert_called_once()
        self.assertEqual(runner.read_state(paths)["state"], "stopped")

    def test_corrupt_budget_does_not_reset_and_launch(self):
        paths, _selected = prepared(self)
        write_bytes(paths.state, b'{"attempts": "invalid"}')
        with patch.object(runner, "start_web_shell") as start:
            self.assertEqual(runner.run(paths), 0)
            start.assert_not_called()

    def test_linux_resume_restores_stripped_session_bus_and_cleans_up_environment(self):
        from branespace.app.runtime.custody.registrations import SharedPackageRegistration
        from branespace.app.runtime.desktop import systemd

        paths, selected = prepared(self, platform="linux")
        observed: list[dict[str, str]] = []
        session = MagicMock()

        def capture_wait():
            observed.append(dict(os.environ))
            return 0

        session.wait.side_effect = capture_wait
        bus_env = {
            "XDG_RUNTIME_DIR": "/run/user/1000",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
        }
        with (
            patch.dict(os.environ, {"LANG": "C", "LC_ALL": "C"}, clear=True),
            patch.object(SharedPackageRegistration, "for_selection", return_value=None),
            patch.object(systemd.SystemdUserService, "require_login_profile"),
            patch.object(systemd, "linux_session_bus_environment", return_value=bus_env),
            patch.object(runner, "start_web_shell", return_value=session),
        ):
            self.assertEqual(
                runner._run_owned(paths, native_custody=object(), expected_selection=selected),
                0,
            )
            self.assertEqual(dict(os.environ), {"LANG": "C", "LC_ALL": "C"})
        self.assertEqual(
            observed,
            [
                {
                    "LANG": "C",
                    "LC_ALL": "C",
                    "HOME": str(paths.user_home),
                    "PATH": "/usr/local/bin:/usr/bin:/bin",
                    "XDG_RUNTIME_DIR": "/run/user/1000",
                    "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
                }
            ],
        )

        observed.clear()
        explicit = {
            "HOME": "/custom/home",
            "PATH": "/custom/bin",
            "XDG_RUNTIME_DIR": "/custom/runtime",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/custom/bus",
        }
        with (
            patch.dict(os.environ, explicit, clear=True),
            patch.object(SharedPackageRegistration, "for_selection", return_value=None),
            patch.object(systemd.SystemdUserService, "require_login_profile"),
            patch.object(systemd, "linux_session_bus_environment", return_value=bus_env),
            patch.object(runner, "start_web_shell", return_value=session),
        ):
            self.assertEqual(runner._run_owned(paths, expected_selection=selected), 0)
            self.assertEqual(dict(os.environ), explicit)
        self.assertEqual(observed, [explicit])
