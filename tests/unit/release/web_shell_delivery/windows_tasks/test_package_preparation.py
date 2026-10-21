"""Private package preparation, using actual runtime and selected-storage locks."""

import hashlib
import sys
import unittest
from contextlib import ExitStack
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from branespace.app.runtime.custody import direct_update, updates
from branespace.app.runtime.custody.registration_update import RegistrationUpdatePlan
from branespace.app.runtime.desktop.files import DesktopServiceError, is_locked, locked
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.runtime.web_shell.installed_endpoints import _acquire_installed_runtime_lock
from branespace.app.runtime.web_shell.processes import WebShellRuntimeAlreadyActiveError
from branespace.bootstrap.storage import maintenance
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.data_layer.sqlite.database.manager import database_path
from tests.unit.app.desktop.fixtures import prepared


@unittest.skipUnless(
    sys.platform in {"linux", "darwin"}, "Windows uses the native ordinary-account fixture"
)
class PackagePreparationTests(unittest.TestCase):
    def setUp(self):
        self.paths, self.selected = prepared(self, platform=sys.platform)
        initialize_selected_core(self.paths.home)
        self.binding = maintenance.capture_settled_binding(self.paths.home)
        self.update = str(uuid4())
        self.plan = RegistrationUpdatePlan(
            self.update,
            self.selected,
            replace(
                self.selected,
                spec=replace(
                    self.selected.spec, expected_compatibility_record_sha256="sha256:" + "b" * 64
                ),
            ),
            self.binding,
            self.binding,
            False,
        )
        self.snapshot = SimpleNamespace(
            consumers=(SimpleNamespace(paths=self.paths, selection=self.selected),),
            require_current=MagicMock(),
        )
        self.custody = self.enterContext(ExitStack())

    def preparation(self, plan=None):
        return updates.PackagePreparationCustody(
            self.snapshot,
            (self.plan if plan is None else plan,),
            update_id=self.update,
            selection_digest="c" * 64,
            custody=self.custody,
        )

    def assert_released(self):
        self.assertFalse(is_locked(self.paths.directory / "runner.lock"))
        with _acquire_installed_runtime_lock(self.paths.home):
            pass
        with personal_storage_maintenance(self.paths.home, require_existing=True):
            pass
        self.assertEqual(maintenance.capture_settled_binding(self.paths.home), self.binding)
        self.assertIsNone(maintenance.read_maintenance(self.paths.home))

    def test_stopped_preparation_holds_every_lock_and_release_preserves_data(self):
        database = database_path(self.paths.home)
        before = hashlib.sha256(database.read_bytes()).digest()
        selected = self.paths.selection.read_bytes()
        participant = self.preparation()
        with patch.object(updates, "InstanceUpdateGroup") as running:
            self.assertEqual(participant.prepare(), "ready")
        running.assert_not_called()
        self.assertTrue(is_locked(self.paths.directory / "runner.lock"))
        self.assertEqual(set(participant.storage), {self.paths.home})
        self.assertEqual(set(participant.runtimes), {self.paths.home})
        with (
            self.assertRaisesRegex(DesktopServiceError, "service_busy"),
            locked(self.paths.directory / "runner.lock"),
        ):
            self.fail("A competing runner acquired preparation's gate")
        self.custody.close()
        self.assert_released()
        self.assertEqual(hashlib.sha256(database.read_bytes()).digest(), before)
        self.assertEqual(self.paths.selection.read_bytes(), selected)

    def test_busy_runtime_keeps_acquired_gate_until_caller_cancels_without_replay(self):
        participant = self.preparation()
        with (
            _acquire_installed_runtime_lock(self.paths.home),
            self.assertRaises(WebShellRuntimeAlreadyActiveError),
        ):
            participant.prepare()
        self.assertTrue(is_locked(self.paths.directory / "runner.lock"))
        with self.assertRaisesRegex(DesktopServiceError, "update_incomplete"):
            participant.prepare()
        self.custody.close()
        self.assert_released()

    def test_changed_storage_after_acquisition_cannot_report_ready(self):
        participant = self.preparation()
        with (
            patch.object(maintenance, "capture_settled_binding", return_value=object()),
            self.assertRaisesRegex(DesktopServiceError, "storage_selection_changed"),
        ):
            participant.prepare()
        self.assertTrue(is_locked(self.paths.directory / "runner.lock"))
        self.custody.close()
        self.assert_released()

    def test_private_inventory_drift_before_preparation_acquires_nothing(self):
        participant = self.preparation()
        self.snapshot.require_current.side_effect = DesktopServiceError("registration_changed")
        with self.assertRaisesRegex(DesktopServiceError, "registration_changed"):
            participant.prepare()
        self.assertFalse(participant.started)
        self.assertFalse(participant.runner_gates)
        self.assert_released()

    def test_plan_must_match_update_and_original_consumer_before_acquiring(self):
        for plan in (replace(self.plan, update_id=str(uuid4())), SimpleNamespace()):
            with (
                self.subTest(plan=type(plan)),
                self.assertRaisesRegex(DesktopServiceError, "invalid_update_registration"),
            ):
                self.preparation(plan)
        self.assert_released()

    def test_failed_running_prepare_remains_available_to_owner_cancellation(self):
        group = MagicMock()
        group.prepare.return_value = "unavailable"
        group.cancel.return_value = "postponed"
        owner = direct_update._PackageOwnerUpdate.__new__(direct_update._PackageOwnerUpdate)
        owner.snapshot = self.snapshot
        owner.inspected = SimpleNamespace(
            plans=(replace(self.plan, was_running=True),),
            intent=SimpleNamespace(update_id=self.update, selection_digest="c" * 64),
        )
        owner._custody = self.custody
        owner._require, owner._phase, owner._unchanged = MagicMock(), MagicMock(), MagicMock()
        with patch.object(updates, "InstanceUpdateGroup", return_value=group):
            with self.assertRaisesRegex(DesktopServiceError, "update_postponed"):
                owner.prepare()
            self.assertIs(owner._group, group)
            self.assertEqual(owner.cancel(), "postponed")
        group.prepare.assert_called_once_with(timeout_seconds=15)
        group.cancel.assert_called_once_with(timeout_seconds=15)
        group.stop.assert_not_called()
        owner._phase.assert_any_call("cancelled")
        self.assert_released()

    def test_unknown_cancellation_cannot_be_journalled_as_cancelled(self):
        owner = direct_update._PackageOwnerUpdate.__new__(direct_update._PackageOwnerUpdate)
        owner._require, owner._phase, owner._group = MagicMock(), MagicMock(), MagicMock()
        owner._group.cancel.return_value = "unavailable"
        with self.assertRaisesRegex(DesktopServiceError, "update_incomplete"):
            owner.cancel()
        owner._phase.assert_called_once_with("cancelling")


if __name__ == "__main__":
    unittest.main()
