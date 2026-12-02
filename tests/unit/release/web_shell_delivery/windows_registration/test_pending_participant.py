"""Explicit pending repair through framed commands and real private/SQLite custody.

Native identity, protected file receipts, Task Scheduler and release authentication
use the same doubles as the inspection tests; the file journal has native coverage.
"""

import hashlib
import io
import json
import runpy
import sys
import unittest
import warnings
from contextlib import nullcontext
from dataclasses import replace
from unittest.mock import patch

from branespace.app.runtime.custody import application as native_application
from branespace.app.runtime.custody import (
    native_resume,
    personal_backup,
    registration_update,
    storage,
    updates,
)
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    is_locked,
    json_bytes,
    read_json,
    write_bytes,
)
from branespace.app.runtime.storage import selection
from branespace.app.runtime.web_shell.installed_endpoints import _acquire_installed_runtime_lock
from branespace.bootstrap.storage.maintenance import capture_settled_binding, stage_maintenance
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.data_layer.sqlite.database.manager import database_path

from .test_pending_recovery import PendingWindowsRecoveryFixture


class PendingWindowsParticipantFixture(PendingWindowsRecoveryFixture):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(registration_update, "verify_web_shell_release"))
        self.enterContext(
            patch("branespace.app.runtime.web_shell.release_custody.verify_web_shell_release")
        )
        self.enterContext(
            patch.object(
                native_application,
                "windows_update_reservation",
                side_effect=lambda *args: nullcontext(self.pending_proof),
            )
        )

    def protocol(self, commands, *, binding=None):
        digest = hashlib.sha256(self.raw_request).hexdigest().encode("ascii")

        def frame(body):
            return len(body).to_bytes(4, "big") + body

        incoming = frame(self.raw_request) + b"".join(
            frame(command.encode() + b"\n" + (binding or digest) + b"\n") for command in commands
        )
        output = io.BytesIO()
        status = updates._windows_preparation_session(
            io.BytesIO(incoming), output, self.app, self.update_id, repair=True
        )
        responses, encoded = [], io.BytesIO(output.getvalue())
        while length := encoded.read(4):
            phase, observed, empty = encoded.read(int.from_bytes(length, "big")).split(b"\n")
            self.assertEqual((observed, empty), (digest, b""))
            responses.append(phase.decode())
        return status, responses


class UpdateOnlyWindowsPendingParticipantTests(PendingWindowsParticipantFixture):
    update_only_workspace = True

    def test_pending_stopped_update_finishes_with_only_task_inspection(self):
        original = database_path(self.home).read_bytes()
        with patch.object(native_resume.WindowsPackageRecoveryCustody, "_reserve_origin") as origin:
            status, replies = self.protocol(
                ("prepare", "stop", "backup", "admit", "select", "publish", "complete")
            )
        self.assertEqual((status, replies[-1]), (0, "completed"))
        self.assertEqual(database_path(self.home).read_bytes(), original)
        self.assertEqual(read_json(self.attempt / "state.json")["phase"], "completed")
        self.assertEqual({call.args[1] for call in self.scheduler.call_args_list}, {"inspect"})
        self.start.assert_not_called()
        self.idle.assert_not_called()
        origin.assert_not_called()


class PendingWindowsParticipantTests(PendingWindowsParticipantFixture):
    def test_early_idle_repair_rechecks_checkpoint_and_preserves_instance(self):
        self.phase("stopped")
        original = database_path(self.home).read_bytes()
        with (
            patch.object(
                native_application,
                "windows_update_prepublication",
                side_effect=lambda *args: nullcontext(self.pending_proof),
            ) as checkpoint,
            patch.object(
                personal_backup,
                "recover_update_backups",
                wraps=personal_backup.recover_update_backups,
            ) as recover,
        ):
            status, responses = self.protocol(
                ("prepare", "stop", "backup", "admit", "select", "publish", "complete")
            )
        self.assertEqual(status, 0, responses)
        self.assertEqual(responses[-1], "completed")
        self.assertGreaterEqual(checkpoint.call_count, 4)
        recover.assert_called_once()
        self.assertEqual(database_path(self.home).read_bytes(), original)
        self.assertEqual(read_json(self.attempt / "state.json")["phase"], "completed")
        self.admit.assert_not_called()
        self.start.assert_not_called()

    def test_checkpoint_loss_during_prepare_preserves_original_early_phase(self):
        self.phase("stopped")
        with patch.object(
            native_application,
            "windows_update_prepublication",
            side_effect=[
                nullcontext(self.pending_proof),
                native_application.ApplicationCustodyError("lost"),
            ],
        ):
            self.assertEqual(self.protocol(("prepare",)), (1, ["inspected", "unavailable"]))
        self.assertEqual(read_json(self.attempt / "state.json")["phase"], "stopped")
        self.assertFalse(is_locked(self.paths.directory / "runner.lock"))
        self.admit.assert_not_called()
        self.start.assert_not_called()

    def test_protocol_failure_records_source_locations_without_private_error_text(self):
        with patch.object(
            native_resume.WindowsPackageRepair,
            "stop",
            side_effect=DesktopServiceError("synthetic-private-credential"),
        ):
            self.assertEqual(
                self.protocol(("prepare", "stop")),
                (1, ["inspected", "ready", "unavailable"]),
            )
        failures = tuple(self.attempt.glob("failure-*.json"))
        self.assertEqual(len(failures), 1)
        raw = failures[0].read_bytes()
        self.assertNotIn(b"synthetic-private-credential", raw)
        self.assertNotIn(str(self.root).encode(), raw)
        record = json.loads(raw)
        self.assertEqual(record["exception"], "DesktopServiceError")
        self.assertEqual(record["phase"], "prepared")
        self.assertLessEqual(len(record["frames"]), 8)
        self.assertTrue(all(set(frame) == {"file", "line"} for frame in record["frames"]))
        self.assertEqual(read_json(self.attempt / "state.json")["phase"], "repairing")
        self.start.assert_not_called()
        self.admit.assert_not_called()

    def test_unwritable_failure_record_preserves_closed_protocol_and_original_state(self):
        from branespace.app.runtime.desktop import files

        original = files.write_bytes

        def write(path, value, **options):
            if path.name.startswith("failure-"):
                raise PermissionError("diagnostic unavailable")
            return original(path, value, **options)

        with (
            patch.object(files, "write_bytes", side_effect=write),
            patch.object(native_resume.WindowsPackageRepair, "stop", side_effect=ValueError),
        ):
            self.assertEqual(
                self.protocol(("prepare", "stop")),
                (1, ["inspected", "ready", "unavailable"]),
            )
        self.assertEqual(tuple(self.attempt.glob("failure-*.json")), ())
        self.assertEqual(read_json(self.attempt / "state.json")["phase"], "repairing")
        self.assertFalse(is_locked(self.paths.directory / "runner.lock"))

    def test_complete_stopped_repair_keeps_original_intent_and_database_bytes(self):
        original = (
            database_path(self.home).read_bytes(),
            (self.attempt / "request").read_bytes(),
            (self.attempt / "intent.json").read_bytes(),
        )
        status, responses = self.protocol(
            ("prepare", "stop", "backup", "admit", "select", "publish", "complete")
        )
        self.assertEqual(status, 0, responses)
        self.assertEqual(
            responses,
            [
                "inspected",
                "ready",
                "stopped",
                "backed_up",
                "admitted",
                "selected",
                "published",
                "completed",
            ],
        )
        self.assertEqual(read_json(self.attempt / "state.json")["phase"], "completed")
        self.assertEqual(read_json(self.paths.selection), self.after.payload())
        self.assertEqual(registration_update._read(self.paths)["phase"], "completed")
        self.assertEqual(self.changes, 1)
        self.assertEqual(
            (
                database_path(self.home).read_bytes(),
                (self.attempt / "request").read_bytes(),
                (self.attempt / "intent.json").read_bytes(),
            ),
            original,
        )
        self.assertFalse(is_locked(self.paths.directory / "runner.lock"))
        self.admit.assert_not_called()
        self.start.assert_not_called()

    def test_eof_preserves_attempt_and_releases_locks_for_separate_explicit_repair(self):
        original = (self.attempt / "intent.json").read_bytes()
        self.assertEqual(
            self.protocol(("prepare", "stop", "backup")),
            (
                1,
                ["inspected", "ready", "stopped", "backed_up", "unavailable"],
            ),
        )
        self.assertEqual(read_json(self.attempt / "state.json")["phase"], "backed_up")
        self.assertEqual((self.attempt / "intent.json").read_bytes(), original)
        self.assertFalse(is_locked(self.paths.directory / "runner.lock"))
        self.assertEqual(self.changes, 0)
        self.assertEqual(
            self.protocol(("prepare", "stop", "backup", "admit", "select", "publish", "complete"))[
                0
            ],
            0,
        )
        self.assertEqual(self.changes, 1)

    def test_busy_runtime_refuses_before_private_progress_or_any_effect(self):
        original = (self.attempt / "state.json").read_bytes()
        with _acquire_installed_runtime_lock(self.home):
            self.assertEqual(self.protocol(("prepare",)), (1, ["inspected", "unavailable"]))
        self.assertEqual((self.attempt / "state.json").read_bytes(), original)
        self.assertFalse(is_locked(self.paths.directory / "runner.lock"))
        self.assertEqual(self.changes, 0)
        self.admit.assert_not_called()
        self.start.assert_not_called()

    def test_cancel_cannot_clear_an_earlier_pending_hold(self):
        self.assertEqual(
            self.protocol(("prepare", "cancel")),
            (
                1,
                ["inspected", "ready", "unavailable"],
            ),
        )
        self.assertEqual(read_json(self.attempt / "state.json")["phase"], "repairing")
        self.assertEqual(self.changes, 0)
        self.assertFalse(is_locked(self.paths.directory / "runner.lock"))
        self.assertEqual(
            self.protocol(("prepare", "prepare")),
            (
                1,
                ["inspected", "ready", "unavailable"],
            ),
        )
        self.assertEqual(read_json(self.attempt / "state.json")["phase"], "repairing")

    def test_foreign_command_binding_is_refused_before_custody_acquisition(self):
        original = (self.attempt / "state.json").read_bytes()
        self.assertEqual(
            self.protocol(("prepare",), binding=b"0" * 64),
            (
                1,
                ["inspected", "unavailable"],
            ),
        )
        self.assertEqual((self.attempt / "state.json").read_bytes(), original)
        self.assertEqual(self.changes, 0)

    def test_private_phase_drift_is_not_overwritten_or_retried(self):
        with self.inspect() as pending:
            owner = native_resume.WindowsPackageRepair(pending)
            try:
                self.phase("admitting_storage")
                with self.assertRaisesRegex(DesktopServiceError, "update_selection_changed"):
                    owner.prepare()
                self.assertEqual(owner.state, "inspected")
                self.assertEqual(self.changes, 0)
            finally:
                owner.close()
            # Restore only the fixture's diagnostic mutation for its read-only context.
            self.phase("backed_up")


class PendingWindowsStorageParticipantTests(PendingWindowsParticipantFixture):
    def setUp(self):
        selection.admitted_provider.cache_clear()
        self.addCleanup(selection.admitted_provider.cache_clear)
        actual_admit = storage.admit_selected_core_update
        with patch.object(selection, "_artifact_digest", return_value="0" * 64):
            super().setUp()
        selection.admitted_provider.cache_clear()
        self.admit.side_effect = actual_admit
        before = self.plan.storage_before
        after = replace(
            before,
            artifact_digest=selection._binding_descriptor(before, self.home).artifact_digest,
            selection_revision=before.selection_revision + 1,
        )
        self.plan = replace(self.plan, storage_after=after)
        self.scope = storage.inspect_selected_core_update(self.home, before=before, after=after)
        self.intent["registrations"] = [
            self.plan.recovery_record(migration_digest=self.scope.intent.migration_digest)
        ]
        self.intent["storage_intents"] = [json.loads(self.scope.intent.to_bytes())]
        write_bytes(self.attempt / "intent.json", json_bytes(self.intent), replace=True)
        personal_backup._update_backup_path(self.attempt, self.plan).unlink()
        personal_backup.stage_update_backups(self.attempt, (self.plan,), (self.scope,))

    def finish(self):
        result, phases = self.protocol(
            ("prepare", "stop", "backup", "admit", "select", "publish", "complete")
        )
        self.assertEqual(result, 0, phases)
        self.assertEqual(capture_settled_binding(self.home), self.plan.storage_after)
        self.assertEqual(self.changes, 1)
        self.start.assert_not_called()

    def test_unstarted_original_admission_is_performed_once_under_fresh_custody(self):
        self.finish()
        self.assertEqual(self.admit.call_count, 1)
        self.assertEqual(self.admit.call_args.kwargs["expected"], self.scope)

    def test_pending_uncommitted_admission_requires_adapter_proof(self):
        stage_maintenance(self.home, self.scope.intent)
        self.phase("admitting_storage")
        with patch.object(
            storage, "resume_selected_core_update", wraps=storage.resume_selected_core_update
        ) as resume:
            self.finish()
        resume.assert_called_once()
        self.admit.assert_not_called()

    def test_committed_admission_is_observed_without_reentering_adapter_maintenance(self):
        with personal_storage_maintenance(self.home, require_existing=True) as custody:
            self.admit(self.home, custody=custody, expected=self.scope)
        self.admit.reset_mock()
        self.phase("admitting_storage")
        with patch.object(
            storage, "resume_selected_core_update", side_effect=AssertionError("Already committed")
        ) as resume:
            self.finish()
        self.admit.assert_not_called()
        resume.assert_not_called()


class WindowsPackageEntryTests(unittest.TestCase):
    def test_module_dispatches_each_windows_owner_operation_to_its_native_receiver(self):
        # The entry deliberately imports the canonical module to preserve class
        # identities. Reexecute only that entry with both receivers substituted.
        with warnings.catch_warnings():
            warnings.filterwarnings(
                "ignore",
                message="'branespace.app.runtime.custody.updates' found in sys.modules.*",
                category=RuntimeWarning,
            )
            for operation in ("prepare", "retire", "repair"):
                with self.subTest(operation=operation):
                    with (
                        patch.object(
                            sys,
                            "argv",
                            ["updates", "--package-owner-" + operation, "candidate", "id"],
                        ),
                        patch.object(
                            updates, "_windows_package_preparation_main", return_value=42
                        ) as native,
                        patch.object(
                            updates, "_package_owner_retirement_main", return_value=43
                        ) as legacy,
                        self.assertRaises(SystemExit) as ended,
                    ):
                        runpy.run_module(updates.__name__, run_name="__main__")
                    self.assertEqual(ended.exception.code, 42)
                    native.assert_called_once_with()
                    legacy.assert_not_called()
