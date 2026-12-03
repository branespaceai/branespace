"""Explicit Windows continuation after completed files and lost process custody."""

import socket
import sys
import time
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.custody import direct_update, native_resume, registration_update
from branespace.app.runtime.custody.handoff import WindowsListenerCustody
from branespace.app.runtime.desktop import runner, windows
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    json_bytes,
    read_json,
    write_bytes,
)
from branespace.app.runtime.web_shell.installed_endpoints import _reserve_loopback_listener
from branespace.bootstrap.storage import runtime
from branespace.bootstrap.storage.maintenance import capture_settled_binding
from branespace.data_layer.sqlite.database.manager import database_path
from tests.unit.release.web_shell_delivery.windows_tasks import test_service_resume as resume_tests

from .test_completed_repair import CompletedWindowsRepairFixture


class RunningWindowsRepairTests(CompletedWindowsRepairFixture):
    def setUp(self):
        super().setUp()
        self.plan = replace(self.plan, was_running=True)
        self.intent["registrations"] = [self.plan.recovery_record()]
        write_bytes(self.attempt / "intent.json", json_bytes(self.intent), replace=True)
        self.journal("selected")
        self.phase("completing")
        self.public = self.shared(self.paths, self.after)._record("active")

    def test_inspection_admits_exact_completed_files_with_idle_prior_running_instance(self):
        observed = self.repair()
        self.assertEqual(observed["state"], "package_update_repair_ready")
        self.assertEqual(observed["running_instances"], 1)
        task = self.idle.call_args.args[0]
        self.assertIsInstance(task, windows.WindowsUserTask)
        self.assertEqual(task.paths, self.paths)
        self.idle.assert_called_with(task, self.after)
        self.start.assert_not_called()
        self.assertTrue(registration_update.registration_update_pending(self.paths))
        self.assertEqual(self.changes, 0)

    def test_live_task_still_refuses_recovery_without_touching_it(self):
        self.idle.side_effect = DesktopServiceError("service_stop_unverified")
        with self.assertRaisesRegex(DesktopServiceError, "service_stop_unverified"):
            self.repair()
        self.start.assert_not_called()
        self.assertEqual(self.changes, 0)

    def simulate_continuation(self):
        @contextmanager
        def transfer(home):
            with runtime.personal_storage_maintenance(home, require_existing=True) as held:
                yield SimpleNamespace(claim=lambda: held)

        def listeners(holder, home):
            self.assertEqual(holder.home, home)
            self.assertEqual(holder.metadata.installation_id, self.after.installation_id)
            self.assertEqual(holder._listeners[1].getsockname()[1], holder.metadata.shell_port)
            for listener in holder._listeners:
                self.assertEqual(listener.getsockname()[0], "127.0.0.1")
                with socket.create_connection(listener.getsockname(), timeout=1):
                    accepted, _ = listener.accept()
                    accepted.close()
            return holder._listeners

        def complete(custody, plan, retained, request, *, deadline):
            runtime.require_storage_maintenance(custody.storage[self.home], self.home)
            custody.runtimes[self.home].require_windows(self.home)
            listeners(retained, self.home)
            self.assertEqual(plan, self.plan)
            self.assertEqual(self.public, self.shared(self.paths, self.after)._record("active"))
            self.journal("completed")
            return "completed"

        self.enterContext(patch.object(runtime, "windows_storage_transfer", side_effect=transfer))
        # macOS/Linux sockets are real; only the Windows-exclusive socket probe
        # and native continuation are substituted in these coordinator tests.
        self.enterContext(patch.object(WindowsListenerCustody, "require", new=listeners))
        self.continue_service = self.enterContext(
            patch.object(
                native_resume, "_continue_windows_registered_consumer", side_effect=complete
            )
        )

    def test_explicit_repair_binds_saved_origin_and_finishes_without_database_replay(self):
        self.simulate_continuation()
        before = database_path(self.home).read_bytes()
        observed = self.repair()
        result = self.repair(apply=True, expected=observed["expected_update"])
        self.assertEqual(result["restarted_instances"], 1)
        self.assertEqual(read_json(self.attempt / "state.json")["phase"], "completed")
        self.assertFalse(registration_update.registration_update_pending(self.paths))
        self.assertEqual(database_path(self.home).read_bytes(), before)
        self.continue_service.assert_called_once()
        self.admit.assert_not_called()
        current = self.repair()
        self.assertEqual(
            self.repair(apply=True, expected=current["expected_update"])["restarted_instances"], 0
        )
        self.continue_service.assert_called_once()

    def test_busy_origin_preserves_hold_without_start_or_new_port(self):
        self.simulate_continuation()
        observed = self.repair()
        with (
            _reserve_loopback_listener(self.shell_port),
            self.assertRaises(direct_update.DirectUpdateIncomplete),
        ):
            self.repair(apply=True, expected=observed["expected_update"])
        self.assertEqual(read_json(self.attempt / "state.json")["phase"], "completing")
        self.assertTrue(registration_update.registration_update_pending(self.paths))
        self.continue_service.assert_not_called()
        self.admit.assert_not_called()

    def test_lost_completion_ack_is_observed_without_second_continuation(self):
        self.simulate_continuation()
        complete = self.continue_service.side_effect

        def lost(*args, **kwargs):
            complete(*args, **kwargs)
            raise OSError("fixture lost final reply")

        self.continue_service.side_effect = lost
        observed = self.repair()
        with self.assertRaises(direct_update.DirectUpdateIncomplete):
            self.repair(apply=True, expected=observed["expected_update"])
        current = self.repair()
        result = self.repair(apply=True, expected=current["expected_update"])
        self.assertEqual((result["state"], result["restarted_instances"]), ("updated", 0))
        self.continue_service.assert_called_once()


class WindowsRecoveredResumeNativeTests(resume_tests.WindowsRunningResumeNativeTests):
    """Reuse the real Core/Shell scenario, after losing every updater resource."""

    def recovery(self, *, keep_listeners=False):
        self.stack.close()
        if not keep_listeners:
            self.receipt.listeners.close()
        self.stack = self.enterContext(ExitStack())
        snapshot = self.preparation.snapshot
        snapshot.consumers = snapshot._current_consumers
        self.plan.storage_after = capture_settled_binding(self.paths.home)
        pending = SimpleNamespace(
            snapshot=snapshot,
            plans=(self.plan,),
            unfinished=(True,),
            request=b"fixture-public-request",
        )
        runner.record(
            self.paths, "needs_attention", attempts=[time.time()], reason="startup_failed"
        )
        custody = native_resume.WindowsPackageRecoveryCustody(pending, self.stack)
        custody.acquire()
        return custody

    def invoke(self, mode="core"):
        custody = self.recovery()
        self.start_task.side_effect = lambda: self.start(mode)
        return custody.complete(
            self.plan, deadline=time.monotonic() + native_resume.WINDOWS_PACKAGE_COMPLETION_SECONDS
        )

    def test_live_saved_origin_refuses_recovery_before_starting_a_task(self):
        with self.assertRaises(OSError):
            self.recovery(keep_listeners=True)
        self.scheduler.assert_called_once_with(self.paths, "inspect", self.selected)
        self.start_task.assert_not_called()
        self.assertEqual(registration_update._read(self.paths)["phase"], "selected")


def exercise_native_recovery():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(WindowsRecoveredResumeNativeTests)
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=2).run(suite)
    if result.testsRun != 2 or result.skipped or not result.wasSuccessful():
        raise AssertionError("Native Windows explicit continuation recovery did not pass")
