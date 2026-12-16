import os
import shlex
import subprocess
import sys
import time
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

from branespace.app.runtime.desktop import management, runner
from branespace.app.runtime.desktop.files import DesktopServiceError
from branespace.app.runtime.desktop.launchd import LaunchAgent
from tests.unit.app.desktop.fixtures import prepared


class DesktopManagementTests(unittest.TestCase):
    def test_duplicate_start_does_not_reset_budget_or_kill_running_instance(self):
        paths, _selected = prepared(self)
        agent = Mock()
        result = {"state": "running", "origin": "http://127.0.0.1:49152"}
        with (
            patch("branespace.app.runtime.desktop.selection.DesktopSelection.verify_release"),
            patch.object(management, "_runner_active", return_value=True),
            patch.object(management, "_origin", return_value="http://127.0.0.1:49152"),
            patch.object(management, "status", return_value=result),
            patch.object(management, "record") as record,
        ):
            self.assertEqual(management._start(paths, agent), result)
        record.assert_not_called()
        agent.start.assert_not_called()

    def test_start_cannot_take_over_foreground_runtime(self):
        paths, _selected = prepared(self)
        agent = Mock()
        with (
            patch("branespace.app.runtime.desktop.selection.DesktopSelection.verify_release"),
            patch.object(management, "_runner_active", return_value=False),
            patch.object(management, "_origin", return_value="http://127.0.0.1:49152"),
            self.assertRaisesRegex(DesktopServiceError, "foreground_runtime_active"),
        ):
            management._start(paths, agent)
        agent.start.assert_not_called()

    def test_explicit_retry_resets_budget_once_and_waits_for_runtime(self):
        paths, _selected = prepared(self)
        runner.record(paths, "needs_attention", attempts=[1, 2, 3], reason="recovery_limit")
        agent = Mock()
        with (
            patch("branespace.app.runtime.desktop.selection.DesktopSelection.verify_release"),
            patch.object(management, "_runner_active", return_value=False),
            patch.object(management, "_origin", return_value=None),
            patch.object(management, "_wait_ready") as ready,
            patch.object(
                management,
                "status",
                return_value={"state": "running", "origin": "http://127.0.0.1:49152"},
            ),
        ):
            management._start(paths, agent)
        agent.start.assert_called_once()
        ready.assert_called_once_with(paths)
        self.assertEqual(runner.read_state(paths)["attempts"], [])

    def test_wait_ready_distinguishes_occupied_origin_from_generic_service_failure(self):
        paths, _selected = prepared(self)
        for recorded, expected in (
            ("shell_origin_in_use", "shell_origin_in_use"),
            ("startup_failed", "service_needs_attention"),
        ):
            runner.record(paths, "needs_attention", attempts=[1], reason=recorded)
            with (
                self.subTest(recorded=recorded),
                patch.object(management, "_origin", return_value=None),
                patch.object(management, "_runner_active", return_value=False),
                self.assertRaisesRegex(DesktopServiceError, expected),
            ):
                management._wait_ready(paths, timeout=1)

    def test_runtime_loss_before_final_status_does_not_report_success(self):
        paths, _selected = prepared(self)
        with (
            patch("branespace.app.runtime.desktop.selection.DesktopSelection.verify_release"),
            patch.object(management, "_runner_active", return_value=True),
            patch.object(management, "_origin", return_value="http://127.0.0.1:49152"),
            patch.object(management, "_wait_ready"),
            patch.object(management, "status", return_value={"state": "starting", "origin": None}),
            self.assertRaisesRegex(DesktopServiceError, "service_start_unverified"),
        ):
            management._start(paths, Mock())

    def test_remove_preserves_data_and_does_not_delete_if_shutdown_unknown(self):
        paths, selected = prepared(self)
        LaunchAgent(paths).publish(selected)
        sentinel = paths.home / "objects" / "keep"
        sentinel.write_bytes(b"user-data")
        with (
            patch.object(
                management, "_stop", side_effect=DesktopServiceError("service_stop_unverified")
            ),
            self.assertRaises(DesktopServiceError),
        ):
            management.remove(paths)
        self.assertTrue(paths.selection.is_file())
        self.assertTrue(paths.plist.is_file())
        with patch.object(management, "_stop"):
            management.remove(paths)
        self.assertFalse(paths.selection.exists())
        self.assertFalse(paths.plist.exists())
        self.assertEqual(sentinel.read_bytes(), b"user-data")

    def test_launchctl_targets_only_own_gui_job_without_force_kill(self):
        paths, selected = prepared(self)
        agent = LaunchAgent(paths)
        agent.publish(selected)
        with (
            patch.object(agent, "registered", return_value=True),
            patch.object(agent, "command", return_value=0) as command,
        ):
            agent.start()
        command.assert_called_once_with("kickstart", agent.target)
        self.assertTrue(agent.target.startswith("gui/"))
        with (
            patch(
                "branespace.app.runtime.desktop.launchd.subprocess.run",
                side_effect=subprocess.TimeoutExpired("launchctl", 15),
            ),
            self.assertRaisesRegex(DesktopServiceError, "service_operation_unverified"),
        ):
            agent.command("bootstrap", agent.domain, str(paths.plist))

    def test_unavailable_login_domain_is_not_reported_as_stopped(self):
        paths, _selected = prepared(self)
        with (
            patch.object(LaunchAgent, "command", return_value=1),
            self.assertRaisesRegex(DesktopServiceError, "service_manager_unavailable"),
        ):
            LaunchAgent(paths).registered()

    def test_launchd_retirement_preparation_has_no_native_effect(self):
        paths, selected = prepared(self)
        agent = LaunchAgent(paths)
        agent.publish(selected)
        with patch.object(agent, "command", side_effect=AssertionError("native effect")):
            agent.require_retirement_ready(selected)
        self.assertTrue(paths.selection.is_file())
        self.assertTrue(paths.plist.is_file())

    def test_launchd_retirement_preserves_registration_when_settlement_is_unknown(self):
        paths, selected = prepared(self)
        agent = LaunchAgent(paths)
        agent.publish(selected)
        with (
            patch.object(agent, "stop", side_effect=DesktopServiceError("service_stop_unverified")),
            self.assertRaisesRegex(DesktopServiceError, "service_stop_unverified"),
        ):
            agent.settle_retirement(selected)
        self.assertTrue(paths.selection.is_file())
        self.assertTrue(paths.plist.is_file())

    def test_launchd_retirement_refuses_changed_definition_before_native_effect(self):
        paths, selected = prepared(self)
        agent = LaunchAgent(paths)
        agent.publish(selected)
        paths.plist.write_bytes(b"changed fixture definition")
        with patch.object(agent, "command", side_effect=AssertionError("native effect")):
            for action in (agent.require_retirement_ready, agent.settle_retirement):
                with self.assertRaisesRegex(DesktopServiceError, "registration_changed"):
                    action(selected)

    @unittest.skipUnless(sys.platform == "darwin" and os.getuid() != 0, "ordinary macOS GUI job")
    def test_native_launchd_retirement_unloads_its_disposable_job(self):
        from branespace.app.runtime.desktop.selection import save

        paths, selected = prepared(self)
        agent = LaunchAgent(paths)
        if agent.command("print", agent.domain) != 0:
            self.skipTest("The current account's GUI launchd domain is unavailable")
        fixture = paths.home.parent / "disposable-process"
        pid_file = paths.home.parent / "disposable-pid"
        fixture.write_text(
            f"#!/bin/sh\nset -e\npid={shlex.quote(str(pid_file))}\n"
            'printf \'%s\\n\' "$$" > "$pid.tmp"\n'
            '/bin/mv "$pid.tmp" "$pid"\n'
            "exec /bin/sleep 90\n"
        )
        fixture.chmod(0o700)
        selected = replace(selected, interpreter=fixture)
        paths.selection.unlink()  # Replace only this disposable fixture's initial selection.
        save(paths, selected)
        agent.publish(selected)
        sentinel = paths.home / "objects" / "retained-file"
        sentinel.write_bytes(b"instance data remains")
        try:
            agent.start()
            deadline = time.monotonic() + 5
            while not pid_file.exists():
                if time.monotonic() >= deadline:
                    self.fail("The disposable launchd job did not start")
                time.sleep(0.02)
            pid = int(pid_file.read_text())
            agent.require_retirement_ready(selected)
            self.assertTrue(agent.registered())
            os.kill(pid, 0)
            # This fixture substitutes already-settled Core work with an inert
            # sleep process. No real instance or package files participate.
            agent.settle_retirement(selected)
            self.assertFalse(agent.registered())
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)
            self.assertTrue(paths.selection.is_file())
            self.assertTrue(paths.plist.is_file())
            agent.remove()
            self.assertFalse(paths.plist.exists())
            self.assertEqual(sentinel.read_bytes(), b"instance data remains")
        finally:
            agent.stop()

    def test_stop_waits_for_async_job_removal_without_replaying_bootout(self):
        paths, _selected = prepared(self)
        agent = LaunchAgent(paths)
        with (
            patch.object(agent, "registered", side_effect=[True, True, True, False]),
            patch.object(agent, "command", return_value=0) as command,
            patch("branespace.app.runtime.desktop.launchd.time.sleep") as sleep,
        ):
            agent.stop()
        command.assert_called_once_with("bootout", agent.target, timeout=250)
        self.assertEqual(sleep.call_count, 2)

    def test_stop_requires_observed_removal_even_after_accepted_request(self):
        paths, _selected = prepared(self)
        agent = LaunchAgent(paths)
        with (
            patch.object(agent, "registered", return_value=True),
            patch.object(agent, "command", return_value=0) as command,
            patch("branespace.app.runtime.desktop.launchd.time.monotonic", side_effect=[0, 251]),
            self.assertRaisesRegex(DesktopServiceError, "service_stop_unverified"),
        ):
            agent.stop()
        command.assert_called_once()

    def test_stale_running_observation_is_not_reported_as_clean_stop(self):
        paths, selected = prepared(self)
        LaunchAgent(paths).publish(selected)
        runner.record(paths, "running", attempts=[1])
        with (
            patch.object(LaunchAgent, "registered", return_value=False),
            patch.object(management, "_runner_active", return_value=False),
        ):
            result = management.status(paths)
        self.assertEqual(result["state"], "needs_attention")
        self.assertEqual(result["reason"], "interrupted_start")

    def test_windows_status_uses_single_inspect_registration_and_environment_exposes_architecture(
        self,
    ):
        from pathlib import Path

        from branespace.app.runtime.desktop import windows

        paths, selected = prepared(self)
        task = Mock(spec=windows.WindowsUserTask)
        task.inspect_registration.return_value = (True, True)
        with (
            patch.object(management, "manager", return_value=task),
            patch.object(management, "_runner_active", return_value=True),
            patch.object(management, "_origin", return_value="http://127.0.0.1:49152"),
        ):
            observed = management.status(paths)
        self.assertEqual(observed["state"], "running")
        task.inspect_registration.assert_called_once_with(selected)
        task.require_definition.assert_not_called()
        task.registered.assert_not_called()
        task.enabled.assert_not_called()

        for platform_tag, expected_arch in (("win-amd64", "AMD64"), ("win-arm64", "ARM64")):
            with patch.object(windows.sysconfig, "get_platform", return_value=platform_tag):
                env = windows.desktop_environment(
                    (
                        Path(r"C:\Users\Person"),
                        Path(r"C:\Users\Person\AppData\Local"),
                        Path(r"C:\Windows\System32"),
                    )
                )
            self.assertEqual(env["PROCESSOR_ARCHITECTURE"], expected_arch)
            self.assertEqual(env["OS"], "Windows_NT")
