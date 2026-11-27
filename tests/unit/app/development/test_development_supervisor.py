from __future__ import annotations

import io
import signal
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.cli.main import node
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.runtime.web_shell import development_supervisor as subject
from branespace.app.runtime.web_shell.protocol import TrustedWebShellLaunch, WebShellCoreReadyV2
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.kernel.domain.domain_records.storage import RecordSchemaPreparationStopped
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


class DevelopmentSupervisorTests(unittest.TestCase):
    def test_unavailable_browser_preserves_recovery_without_printing_the_invitation(self):
        errors = io.StringIO()
        with (
            patch.object(
                subject.webbrowser, "open", side_effect=subject.webbrowser.Error("hidden-claim")
            ),
            redirect_stderr(errors),
        ):
            subject._open_update_recovery(
                "http://127.0.0.1:5173/plugin-update-recovery#hidden-claim"
            )
        self.assertIn("waiting for review", errors.getvalue())
        self.assertNotIn("hidden-claim", errors.getvalue())

    def test_cold_restart_checks_the_retained_operation_before_starting_core(self):
        child = Mock()
        child.process.poll.return_value = 0
        retained = SimpleNamespace(intent=object())
        with (
            patch.object(subject, "pending_record_preparation", return_value=retained),
            patch.object(subject, "complete_record_preparation", return_value="stopped") as recover,
            patch.object(subject, "receive_record_preparation") as fresh,
        ):
            calls, _, _ = self.run_generations([child])
        recover.assert_called_once()
        self.assertIs(recover.call_args.kwargs["retained"], retained)
        self.assertIs(recover.call_args.kwargs["intent"], retained.intent)
        self.assertTrue(calls[0].kwargs["listener_already_active"])
        fresh.assert_not_called()

    def test_record_preparation_runs_once_after_cleanup_then_replaces_core(self):
        first, second = Mock(), Mock()
        first.process.poll.return_value = 78
        second.process.poll.return_value = 0
        captured = object()

        def prepare(**kwargs):
            self.assertEqual(self.cleanup, [[first]])
            self.assertIs(kwargs["intent"], captured)
            self.assertEqual(kwargs["shell_origin"], "http://127.0.0.1:5173")
            return "completed"

        with (
            patch.object(subject, "receive_record_preparation", return_value=captured) as receive,
            patch.object(subject, "complete_record_preparation", side_effect=prepare) as complete,
        ):
            calls, _, output = self.run_generations([first, second])
        self.assertEqual(len(calls), 2)
        receive.assert_called_once_with(first)
        complete.assert_called_once()
        self.assertIn("Plugin preparation completed", output)
        self.assertEqual(
            calls[0].kwargs["supervisor_lifetime_id"], calls[1].kwargs["supervisor_lifetime_id"]
        )

    def test_failed_preparation_never_restarts_or_replays(self):
        first = Mock()
        first.process.poll.return_value = 78
        with (
            patch.object(subject, "receive_record_preparation", return_value=object()),
            patch.object(
                subject, "complete_record_preparation", side_effect=RuntimeError("private detail")
            ) as complete,
        ):
            calls, _, output = self.run_generations([first])
        self.assertEqual(len(calls), 1)
        complete.assert_called_once()
        self.assertNotIn("Plugin preparation completed", output)
        self.assertNotIn("private detail", self.errors.getvalue())

    def test_shutdown_while_waiting_for_resume_exits_cleanly_on_live_and_cold_launch(self):
        def shutdown(**_):
            signal.raise_signal(signal.SIGTERM)
            raise RecordSchemaPreparationStopped

        for cold in (False, True):
            retained = SimpleNamespace(intent=object()) if cold else None
            child = Mock()
            child.process.poll.return_value = 78
            with (
                self.subTest(cold=cold),
                patch.object(subject, "pending_record_preparation", return_value=retained),
                patch.object(subject, "receive_record_preparation", return_value=object()),
                patch.object(subject, "complete_record_preparation", side_effect=shutdown) as owner,
            ):
                calls, _, _ = self.run_generations([] if cold else [child], expected_exit=0)
                self.assertEqual(len(calls), 0 if cold else 1)
                owner.assert_called_once()
                self.assertEqual(self.errors.getvalue(), "")

    def test_missing_preparation_frame_never_accesses_owner_or_restarts(self):
        first = Mock()
        first.process.poll.return_value = 78
        with (
            patch.object(subject, "receive_record_preparation", side_effect=ValueError),
            patch.object(subject, "complete_record_preparation") as complete,
        ):
            calls, _, _ = self.run_generations([first])
        self.assertEqual(len(calls), 1)
        complete.assert_not_called()

    def test_supervised_source_drift_guidance_points_to_plugin_manager(self):
        entry = SimpleNamespace(
            installed=True,
            source_discovered=True,
            source_version="0.2.0",
            lifecycle_version="0.1.0",
            plugin_id="ai.branespace.fixture",
        )
        output = io.StringIO()
        with (
            patch.object(node, "list_plugins", return_value=SimpleNamespace(entries=(entry,))),
            patch.object(node, "activation_statuses_for_home") as activation,
            redirect_stderr(output),
        ):
            node.warn_pending_plugin_release_replacements(
                app_home=Path("/tmp/unused"),
                plugin_source_roots=(),
                managed_shell=True,
            )
        self.assertIn("System → Settings → Plugins", output.getvalue())
        self.assertNotIn("Stop this process", output.getvalue())
        activation.assert_not_called()

    def test_only_planned_exit_replaces_core_with_same_listener_lifetime_and_no_new_pairing(self):
        first = Mock()
        first.process.poll.return_value = 75
        second = Mock()
        second.process.poll.return_value = 0
        calls, cleanup, output = self.run_generations([first, second])
        self.assertEqual(len(calls), 2)
        initial, replacement = (call.kwargs for call in calls)
        self.assertIs(initial["listener"], replacement["listener"])
        self.assertEqual(initial["supervisor_lifetime_id"], replacement["supervisor_lifetime_id"])
        self.assertTrue(initial["issue_initial_pairing"])
        self.assertFalse(replacement["issue_initial_pairing"])
        self.assertFalse(initial["listener_already_active"])
        self.assertTrue(replacement["listener_already_active"])
        self.assertTrue(initial["development_mode"])
        self.assertEqual(output.count("Trusted Web Shell launch URL:"), 1)
        self.assertIn("/?session=fixture#branespace_handoff=", output)
        self.assertEqual(cleanup[:2], [[first], [second]])

    def test_unexpected_exit_does_not_restart(self):
        child = Mock()
        child.process.poll.return_value = -signal.SIGKILL
        calls, cleanup, _ = self.run_generations([child])
        self.assertEqual(len(calls), 1)
        self.assertEqual(cleanup[0], [child])

    def test_setup_opens_only_the_first_fresh_normal_launch(self):
        first, second = Mock(), Mock()
        first.process.poll.return_value = 75
        second.process.poll.return_value = 0
        self.run_generations([first, second], storage_setup=True)
        self.browser.assert_called_once_with(
            "http://127.0.0.1:5173/?session=fixture"
            "#branespace_handoff=first&branespace_presenter_handoff=second",
            new=2,
            autoraise=True,
        )

    def test_browser_failure_retains_core_and_sanitized_manual_launch_guidance(self):
        for failure in (False, OSError("sensitive-launch-detail")):
            with self.subTest(failure=type(failure).__name__):
                child = Mock()
                child.process.poll.return_value = 0
                calls, _, output = self.run_generations(
                    [child], storage_setup=True, browser_result=failure
                )
                self.assertEqual(len(calls), 1)
                self.browser.assert_called_once()
                self.assertIn("Trusted Web Shell launch URL:", output)
                self.assertIn("browser could not be opened", self.errors.getvalue())
                self.assertNotIn("sensitive-launch-detail", self.errors.getvalue())

    def test_operator_restart_replaces_lifetime_without_listener_or_pairing_change(self):
        first, second = Mock(), Mock()
        first.process.poll.return_value = 76
        second.process.poll.return_value = 0
        calls, cleanup, output = self.run_generations([first, second])
        initial, replacement = (call.kwargs for call in calls)
        self.assertNotEqual(
            initial["supervisor_lifetime_id"], replacement["supervisor_lifetime_id"]
        )
        self.assertIs(initial["listener"], replacement["listener"])
        self.assertEqual(initial["installation_id"], replacement["installation_id"])
        self.assertFalse(replacement["issue_initial_pairing"])
        self.assertEqual(output.count("Trusted Web Shell launch URL:"), 1)
        self.assertEqual(cleanup[:2], [[first], [second]])

    def test_stop_during_readiness_cleans_up_and_does_not_report_startup_failure(self):
        child = Mock()
        calls, cleanup, output = self.run_generations([child], cancel_readiness=True)
        self.assertEqual(len(calls), 1)
        self.assertEqual(cleanup, [[child]])
        self.assertNotIn("Trusted Web Shell launch URL:", output)

    def test_failed_replacement_does_not_loop_or_leave_child_custody(self):
        first, second = Mock(), Mock()
        first.process.poll.return_value = 75
        with self.assertRaisesRegex(subject.WebShellLaunchError, "readiness origin"):
            self.run_generations([first, second], replacement_origin="http://127.0.0.1:49999")
        self.assertEqual(self.cleanup[-1], [second])

    def test_refuses_non_loopback_before_acquiring_home_or_starting_child(self):
        with (
            patch.object(subject, "_acquire_installed_runtime_lock") as lock,
            self.assertRaisesRegex(subject.WebShellLaunchError, "127.0.0.1"),
        ):
            subject.run_development_server(
                app_home=Path("/tmp/unused"),
                host="0.0.0.0",
                port=8765,
                plugin_source_roots=(),
                shell_launch_url="http://127.0.0.1:5173/",
            )
        lock.assert_not_called()

    def run_generations(
        self,
        children,
        *,
        replacement_origin="http://127.0.0.1:49153",
        cancel_readiness=False,
        storage_setup=False,
        browser_result=True,
        expected_exit=1,
    ):
        listener = Mock()
        listener.getsockname.return_value = ("127.0.0.1", 49153)
        ready = [
            WebShellCoreReadyV2(
                core_origin="http://127.0.0.1:49153",
                initial_trusted_launch=TrustedWebShellLaunch(
                    "http://127.0.0.1:5173/#branespace_handoff=first&branespace_presenter_handoff=second"
                ),
            )
        ]
        if len(children) > 1:
            ready.append(
                WebShellCoreReadyV2(core_origin=replacement_origin, initial_trusted_launch=None)
            )
        output = io.StringIO()
        self.errors = io.StringIO()
        self.cleanup = []

        def record_cleanup(current):
            # This runs between old-child shutdown and replacement admission,
            # including when neither child exists. Supervisor custody remains.
            with self.assertRaises(CoreStorageUnavailable), personal_storage_maintenance(home):
                self.fail("maintenance entered between supervised child generations")
            self.cleanup.append(list(current))

        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(subject, "_acquire_installed_runtime_lock") as runtime_lock,
            patch.object(subject, "_close_quietly") as close,
            patch.object(subject, "_reserve_loopback_listener", return_value=listener) as reserve,
            patch.object(subject, "run_storage_setup_server", return_value=True),
            patch.object(subject.webbrowser, "open", return_value=browser_result) as browser,
            patch.object(
                subject,
                "prepare_development_shell_binding",
                return_value=SimpleNamespace(
                    shell_port=5173,
                    installation_id="installation",
                ),
            ),
            patch.object(
                subject, "_spawn_core", side_effect=[(child, 1001) for child in children]
            ) as spawn,
            patch.object(
                subject,
                "receive_core_ready_v2_frame",
                side_effect=(
                    (lambda *args, **kwargs: signal.raise_signal(signal.SIGTERM))
                    if cancel_readiness
                    else ready
                ),
            ),
            patch.object(
                subject,
                "_shutdown_children",
                side_effect=record_cleanup,
            ),
            redirect_stdout(output),
            redirect_stderr(self.errors),
        ):
            self.browser = browser
            if isinstance(browser_result, Exception):
                browser.side_effect = browser_result
            home = ensure_home(Path(directory).resolve())
            initialize_selected_core(home)
            try:
                self.assertEqual(
                    subject.run_development_server(
                        app_home=home,
                        host="127.0.0.1",
                        port=49153,
                        plugin_source_roots=(),
                        shell_launch_url="http://127.0.0.1:5173/?session=fixture",
                        storage_setup=storage_setup,
                    ),
                    0 if cancel_readiness else expected_exit,
                )
            finally:
                if not storage_setup or cancel_readiness:
                    browser.assert_not_called()
                reserve.assert_called_once_with(49153, reuse_address=True)
                listener.close.assert_called_once_with()
                runtime_lock.return_value.close.assert_called_once_with()
                close.assert_not_called()
                with personal_storage_maintenance(home):
                    pass
        return spawn.call_args_list, self.cleanup, output.getvalue()
