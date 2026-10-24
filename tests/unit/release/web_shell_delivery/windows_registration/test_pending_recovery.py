"""Original pending request inspection with real private records and SQLite.

Native pending proof, Windows identity/task inspection and release verification
are substituted here; recovery_gap_probe exercises the native read separately.
"""

import json
from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.runtime.custody import application as native_application
from branespace.app.runtime.custody import direct_update, personal_backup, registrations
from branespace.app.runtime.desktop.files import DesktopServiceError, json_bytes, write_bytes
from branespace.app.runtime.inspection import windows_update
from branespace.data_layer.sqlite.database.manager import database_path

from .test_completed_repair import CompletedWindowsRepairFixture


class PendingWindowsRecoveryFixture(CompletedWindowsRepairFixture):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(direct_update, "sys", SimpleNamespace(platform="win32")))
        self.phase("backed_up")
        write_bytes(self.paths.selection, json_bytes(self.before.payload()), replace=True)
        (self.paths.directory / "registration-update.json").unlink()
        personal_backup.stage_update_backups(self.attempt, (self.plan,), (None,))
        self.raw_request = (self.attempt / "request").read_bytes()
        self.pending_proof = Mock()
        self.pending_read = self.enterContext(
            patch.object(
                native_application,
                "windows_update_recovery_reservation",
                side_effect=lambda *args: nullcontext(self.pending_proof),
            )
        )

    def inspect(self):
        return windows_update.pending_package_recovery(
            self.raw_request, self.update_id, self.after.spec
        )


class PendingWindowsRecoveryTests(PendingWindowsRecoveryFixture):
    def test_stopped_early_attempt_requires_protected_unmoved_checkpoint(self):
        self.phase("stopping")
        with patch.object(
            native_application,
            "windows_update_prepublication",
            side_effect=lambda *args: nullcontext(self.pending_proof),
            create=True,
        ) as checkpoint:
            with self.inspect() as pending:
                self.assertTrue(pending.prepublication)
                self.assertEqual(pending.bindings, (self.plan.storage_before,))
                self.assertEqual(pending.publications, (None,))
            checkpoint.assert_called_with(self.app, self.update_id, self.intent["selection_sha256"])
        self.start.assert_not_called()
        self.admit.assert_not_called()

    def test_early_repair_refuses_missing_or_changed_native_checkpoint(self):
        original = self.paths.selection.read_bytes(), database_path(self.home).read_bytes()
        for phase in ("prepared", "stopping", "stopped", "backing_up"):
            self.phase(phase)
            with (
                self.subTest(phase=phase),
                patch.object(
                    native_application,
                    "windows_update_prepublication",
                    side_effect=native_application.ApplicationCustodyError("checkpoint changed"),
                ),
                self.assertRaisesRegex(DesktopServiceError, "update_storage_recovery_required"),
                self.inspect(),
            ):
                self.fail("Missing or changed checkpoint admitted early repair")
        self.assertEqual(
            (self.paths.selection.read_bytes(), database_path(self.home).read_bytes()), original
        )
        self.start.assert_not_called()
        self.admit.assert_not_called()

    def test_missing_application_keeps_exact_private_inventory_without_effects(self):
        self.app.rename(self.root / "previous")
        original = (
            database_path(self.home).read_bytes(),
            self.paths.selection.read_bytes(),
            (self.attempt / "state.json").read_bytes(),
        )
        with (
            self.assertRaises(FileNotFoundError),
            registrations.registered_consumers(self.paths, self.app),
        ):
            self.fail("Normal inspection admitted a missing application")
        with self.inspect() as pending:
            self.assertEqual(pending.plans, (self.plan,))
            self.assertEqual(pending.scopes, (None,))
            self.assertEqual(pending.bindings, (self.plan.storage_before,))
            self.assertEqual(pending.publications, (None,))
            self.assertFalse(pending.backups[0]["backup_required"])
            self.assertEqual(pending.snapshot.sha256, self.intent["private_registrations_sha256"])
            self.assertFalse(self.app.exists())
        self.assertEqual(
            (
                database_path(self.home).read_bytes(),
                self.paths.selection.read_bytes(),
                (self.attempt / "state.json").read_bytes(),
            ),
            original,
        )
        self.start.assert_not_called()
        self.admit.assert_not_called()
        self.request.assert_not_called()
        self.pending_read.assert_called_with(
            self.app, self.update_id, self.intent["selection_sha256"]
        )
        self.pending_proof.assert_called()

    def test_snapshot_requires_hold_while_absent_then_normal_admission_after_placement(self):
        previous = self.root / "previous"
        self.app.rename(previous)
        with registrations.registered_consumers(
            self.paths,
            self.app,
            pending_update=(self.update_id, self.intent["selection_sha256"]),
        ) as snapshot:
            snapshot.require_current()
            self.pending_read.side_effect = native_application.ApplicationCustodyError("changed")
            with self.assertRaises(native_application.ApplicationCustodyError):
                snapshot.require_current()
            previous.rename(self.app)
            snapshot.require_current()  # Present application uses its ordinary custody.
        with self.assertRaises(DesktopServiceError):
            snapshot.require_current()

    def test_missing_or_different_pending_proof_never_admits_recovery(self):
        self.pending_read.side_effect = native_application.ApplicationCustodyError("different hold")
        with self.assertRaises(native_application.ApplicationCustodyError), self.inspect():
            self.fail("Foreign pending hold admitted")
        self.idle.assert_not_called()

    def test_request_must_equal_retained_original_and_current_private_subset(self):
        original = self.raw_request
        self.raw_request = original.replace(b"d" * 64, b"e" * 64, 1)
        with self.assertRaises(DesktopServiceError), self.inspect():
            self.fail("Changed archive admitted")
        self.raw_request = original
        self.parse_records.return_value = (self.paths, (self.public.replace(b"active", b"other!"),))
        with self.assertRaises(DesktopServiceError), self.inspect():
            self.fail("Changed original public subset admitted")

    def test_selected_private_progress_requires_matching_journal(self):
        self.phase("selected")
        write_bytes(self.paths.selection, json_bytes(self.after.payload()), replace=True)
        with self.assertRaises(DesktopServiceError), self.inspect():
            self.fail("Changed private selection lacks its journal")
        self.journal("selected")
        with self.inspect() as pending:
            self.assertEqual(pending.plans, (self.plan,))
        self.journal("completed")
        with self.assertRaises(DesktopServiceError), self.inspect():
            self.fail("Completed private state cannot borrow a pending file hold")

    def test_late_phases_and_unsettled_task_refuse_before_repair(self):
        for phase in ("stopping", "backing_up", "publishing", "completed"):
            self.phase(phase)
            with self.subTest(phase=phase), self.assertRaises(DesktopServiceError), self.inspect():
                self.fail("Unsupported retained state admitted")
        self.phase("backed_up")
        self.idle.side_effect = DesktopServiceError("service_running")
        with self.assertRaises(DesktopServiceError), self.inspect():
            self.fail("Live task admitted to file recovery")
        self.start.assert_not_called()

    def test_backup_record_and_storage_identity_remain_required(self):
        path = personal_backup._update_backup_path(self.attempt, self.plan)
        original = path.read_bytes()
        path.unlink()
        with self.assertRaises(FileNotFoundError), self.inspect():
            self.fail("Missing backup requirement was assumed optional")
        write_bytes(path, original)
        foreign = replace(
            self.plan.storage_before,
            selection_revision=self.plan.storage_before.selection_revision + 2,
        )
        with (
            patch.object(windows_update, "capture_maintenance_state", return_value=(foreign, None)),
            self.assertRaises(DesktopServiceError),
            self.inspect(),
        ):
            self.fail("A different storage revision was admitted")

    def test_inspection_rechecks_private_records_before_releasing_snapshot(self):
        with self.assertRaises(DesktopServiceError), self.inspect():
            self.phase("admitting_storage")

    def test_existing_unsafe_application_and_permission_errors_are_not_absence(self):
        previous = self.root / "previous"
        self.app.rename(previous)
        self.app.symlink_to(previous, target_is_directory=True)
        with self.assertRaises(DesktopServiceError):
            native_application.require_windows_recovery_application(
                self.app, (self.update_id, "a" * 64)
            )
        self.pending_read.assert_not_called()
        with (
            patch.object(type(self.app), "lstat", side_effect=PermissionError),
            self.assertRaises(PermissionError),
        ):
            native_application.require_windows_recovery_application(
                self.app, (self.update_id, "a" * 64)
            )
        self.pending_read.assert_not_called()

    def test_schema_change_cannot_continue_file_moves_without_retained_backup_proof(self):
        from branespace.app.runtime.custody import storage
        from branespace.app.runtime.desktop.files import read_json
        from branespace.bootstrap.storage.maintenance import CoreStorageMaintenance

        before = self.plan.storage_before
        after = replace(
            before, artifact_digest="f" * 64, selection_revision=before.selection_revision + 1
        )
        self.plan = replace(self.plan, storage_after=after)
        maintenance = CoreStorageMaintenance(before, after, "c" * 64)
        self.intent["registrations"] = [self.plan.recovery_record(migration_digest="c" * 64)]
        self.intent["storage_intents"] = [json.loads(maintenance.to_bytes())]
        write_bytes(self.attempt / "intent.json", json_bytes(self.intent), replace=True)
        backup_path = personal_backup._update_backup_path(self.attempt, self.plan)
        backup_path.unlink()
        scope = SimpleNamespace(
            intent=maintenance,
            storage=SimpleNamespace(
                applied_migration_digest="a" * 64,
                database_backup_required=True,
                require_compatible_forward=Mock(),
            ),
        )
        personal_backup.stage_update_backups(self.attempt, (self.plan,), (scope,))
        with patch.object(storage, "inspect_selected_core_update", return_value=scope):
            with self.assertRaises(DesktopServiceError), self.inspect():
                self.fail("Required backup without a receipt admitted file recovery")
            # Inspection requires the receipt. Apply must separately verify its
            # archive under exclusive custody; this test does not assert that proof.
            backup = read_json(backup_path)
            backup["manifest_digest"] = "d" * 64
            write_bytes(backup_path, json_bytes(backup), replace=True)
            with self.inspect() as pending:
                self.assertEqual(pending.plans, (self.plan,))
                self.assertEqual(pending.scopes, (scope,))
                self.assertEqual(pending.backups[0]["manifest_digest"], "d" * 64)
            write_bytes(self.paths.selection, json_bytes(self.after.payload()), replace=True)
            self.journal("pending")
            with self.assertRaises(DesktopServiceError), self.inspect():
                self.fail("A new private selection was admitted before storage completion")
            write_bytes(self.paths.selection, json_bytes(self.before.payload()), replace=True)
            (self.paths.directory / "registration-update.json").unlink()
            scope.intent = replace(maintenance, migration_digest="e" * 64)
            with self.assertRaises(DesktopServiceError), self.inspect():
                self.fail("A changed migration plan borrowed the earlier backup")
        self.admit.assert_not_called()
        self.start.assert_not_called()
