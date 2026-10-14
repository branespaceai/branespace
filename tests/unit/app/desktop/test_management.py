import subprocess
import unittest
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
