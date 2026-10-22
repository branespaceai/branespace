"""Windows participant admission using real selected SQLite and private custody.

Only Windows reservation/retirement and packaged-release verification are
substituted here; the separate native rehearsal exercises those OS boundaries.
"""

import json
import subprocess
import sys
import unittest
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.runtime.custody import native_resume, registration_update, storage, updates
from branespace.app.runtime.desktop import windows
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    is_locked,
    json_bytes,
    read_json,
    write_bytes,
)
from branespace.app.runtime.storage import maintenance as storage_maintenance
from branespace.app.runtime.storage import selection
from branespace.bootstrap.storage.maintenance import capture_settled_binding, read_maintenance
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.unit.release.web_shell_delivery.windows_tasks import test_package_preparation as fixtures


@unittest.skipUnless(sys.platform in {"linux", "darwin"}, "Native Windows uses the owner fixture")
class PackageAdmissionTests(unittest.TestCase):
    def setUp(self):
        selection.admitted_provider.cache_clear()
        self.addCleanup(selection.admitted_provider.cache_clear)
        # Synthetic prior code identity; real current schema and canonical receipt.
        with patch.object(selection, "_artifact_digest", return_value="0" * 64):
            fixtures.PackagePreparationTests.setUp(self)
        # The real update candidate runs in a fresh process with its own cache.
        selection.admitted_provider.cache_clear()
        self.after = replace(
            self.binding,
            artifact_digest=selection._binding_descriptor(
                self.binding, self.paths.home
            ).artifact_digest,
            selection_revision=self.binding.selection_revision + 1,
        )
        self.scope = storage.inspect_selected_core_update(
            self.paths.home, before=self.binding, after=self.after
        )
        self.plan = replace(self.plan, storage_after=self.after)
        self.snapshot.sha256 = "a" * 64
        self.enterContext(
            patch("branespace.app.runtime.custody.application.windows_update_reservation")
        )
        self.enterContext(patch.object(windows.WindowsUserTask, "require_retirement_ready"))
        self.release = self.enterContext(
            patch("branespace.app.runtime.web_shell.release_custody.verify_web_shell_release")
        )

    def owner(self, scope=None):
        with patch(
            "branespace.bootstrap.windows.custody.create_private_directory",
            side_effect=lambda path: path.mkdir(mode=0o700),
        ):
            owner = updates._WindowsPackagePreparation(
                self.paths,
                self.snapshot,
                ((self.plan,), (self.scope if scope is None else scope,)),
                b"fixture-request",
                self.update,
                "c" * 64,
                self.selected.spec.compatibility_record_path.parent.parent,
            )
        self.addCleanup(owner.close)
        return owner

    def stopped(self):
        owner = self.owner()
        self.assertEqual(owner.prepare(), "ready")
        self.assertEqual(owner.stop(), "stopped")
        self.assertEqual(owner.backup(), "backed_up")
        return owner

    def test_keepalive_is_not_fresh_inventory_or_backup_authority(self):
        owner = self.owner()
        owner.prepare()
        owner.stop()
        self.snapshot.require_current.side_effect = DesktopServiceError("registration_changed")
        self.assertEqual(owner.hold(), "held")
        with patch(
            "branespace.app.runtime.custody.personal_backup.capture_update_backups"
        ) as capture:
            with self.assertRaisesRegex(DesktopServiceError, "registration_changed"):
                owner.backup()
            capture.assert_not_called()
        self.assertEqual(owner.state, "stopped")

    def test_real_admission_preserves_identity_and_registration_until_completion(self):
        owner = self.stopped()
        selected = self.paths.selection.read_bytes()
        with patch.object(
            storage, "admit_selected_core_update", wraps=storage.admit_selected_core_update
        ) as admit:
            self.assertEqual(owner.admit(), "admitted")
            admit.assert_called_once_with(
                self.paths.home,
                custody=owner.preparation.storage[self.paths.home],
                expected=self.scope,
                source_migration_digest=self.scope.storage.applied_migration_digest,
            )
            with self.assertRaisesRegex(DesktopServiceError, "update_incomplete"):
                owner.admit()
            self.assertEqual(admit.call_count, 1)
        self.assertEqual(capture_settled_binding(self.paths.home), self.after)
        self.assertEqual(self.after.identity, self.binding.identity)
        self.assertEqual(selection.select_core_storage(self.paths.home).binding, self.after)
        self.assertEqual(self.paths.selection.read_bytes(), selected)
        self.assertTrue(is_locked(self.paths.directory / "runner.lock"))
        intent = read_json(owner.attempt / "intent.json")
        self.assertEqual(intent["schema"], "branespace.windows_package_preparation.v2")
        self.assertEqual(len(intent["storage_intents"]), 1)
        self.assertEqual(intent["storage_intents"][0]["before"]["artifact_digest"], "0" * 64)
        self.release.assert_called_once()
        with self.assertRaisesRegex(DesktopServiceError, "update_incomplete"):
            owner.cancel()
        owner.close()
        self.assertFalse(is_locked(self.paths.directory / "runner.lock"))
        self.assertEqual(read_json(owner.attempt / "state.json")["phase"], "storage_admitted")

    def test_fresh_process_reconstructs_original_plan_after_selection_is_replaced(self):
        owner = self.stopped()
        owner.admit()
        # Reproduce the lost old coordinates at the real private file boundary.
        # Windows native selection publication is exercised separately.
        write_bytes(self.paths.selection, json_bytes(self.plan.after.payload()), replace=True)
        owner.close()
        source = Path(__file__).resolve().parents[5]
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from branespace.app.runtime.custody.registration_update import RegistrationUpdatePlan
from branespace.app.runtime.desktop.files import read_json
from branespace.app.runtime.desktop.selection import parse
from branespace.bootstrap.storage.maintenance import capture_settled_binding
intent = read_json(Path(sys.argv[2]))
selected = parse(read_json(Path(sys.argv[3])))
entry = intent["registrations"][0]
plan = RegistrationUpdatePlan.from_recovery(
    entry, selected=selected, replacement=selected,
    binding=capture_settled_binding(selected.spec.app_home), update_id=intent["update_id"],
)
print(json.dumps(plan.recovery_record(migration_digest=entry["migration_digest"])))
""",
                str(source),
                str(owner.attempt / "intent.json"),
                str(self.paths.selection),
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(result.stdout),
            self.plan.recovery_record(migration_digest=self.scope.intent.migration_digest),
        )
        self.assertEqual(read_json(owner.attempt / "state.json")["phase"], "storage_admitted")
        self.assertEqual(capture_settled_binding(self.paths.home), self.after)

    def test_selection_requires_admission_and_retains_private_custody_after_reply(self):
        owner = self.stopped()
        with patch(
            "branespace.app.runtime.custody.registration_update.publish_registration_update"
        ) as publish:
            with self.assertRaisesRegex(DesktopServiceError, "update_incomplete"):
                owner.select()
            publish.assert_not_called()
            owner.admit()
            self.assertEqual(owner.select(), "selected")
            publish.assert_called_once_with(
                self.snapshot, self.plan, custody=owner.preparation.storage[self.paths.home]
            )
            for command in (owner.select, owner.admit, owner.cancel):
                with self.assertRaisesRegex(DesktopServiceError, "update_incomplete"):
                    command()
            self.assertEqual(publish.call_count, 1)
        self.assertTrue(is_locked(self.paths.directory / "runner.lock"))
        self.assertEqual(capture_settled_binding(self.paths.home), self.after)
        owner.close()
        self.assertEqual(read_json(owner.attempt / "state.json")["phase"], "selected")

    def test_unknown_selection_publication_never_repeats_or_cancels(self):
        owner = self.stopped()
        owner.admit()
        with patch(
            "branespace.app.runtime.custody.registration_update.publish_registration_update",
            side_effect=OSError("fixture lost selection acknowledgement"),
        ) as publish:
            with self.assertRaisesRegex(OSError, "lost selection acknowledgement"):
                owner.select()
            for command in (owner.select, owner.admit, owner.cancel):
                with self.assertRaisesRegex(DesktopServiceError, "update_incomplete"):
                    command()
            self.assertEqual(publish.call_count, 1)
        owner.close()
        self.assertEqual(read_json(owner.attempt / "state.json")["phase"], "registering")
        self.assertEqual(capture_settled_binding(self.paths.home), self.after)

    def test_publication_requires_selection_and_keeps_private_startup_custody(self):
        owner = self.stopped()
        with patch(
            "branespace.app.runtime.custody.registration_update.publish_windows_package_registration_update"
        ) as publish:
            with self.assertRaisesRegex(DesktopServiceError, "update_incomplete"):
                owner.publish()
            publish.assert_not_called()
            owner.admit()
            with patch(
                "branespace.app.runtime.custody.registration_update.publish_registration_update"
            ):
                owner.select()
            self.assertEqual(owner.publish(), "published")
            publish.assert_called_once_with(
                self.snapshot,
                self.plan,
                custody=owner.preparation.storage[self.paths.home],
                request=b"fixture-request",
            )
            self.assertTrue(is_locked(self.paths.directory / "runner.lock"))
            for command in (owner.publish, owner.select, owner.admit, owner.cancel):
                with self.assertRaisesRegex(DesktopServiceError, "update_incomplete"):
                    command()
            self.assertEqual(publish.call_count, 1)
        owner.close()
        self.assertEqual(read_json(owner.attempt / "state.json")["phase"], "published")

    def test_unknown_public_record_publication_is_not_replayed_or_cancelled(self):
        owner = self.stopped()
        owner.admit()
        with patch(
            "branespace.app.runtime.custody.registration_update.publish_registration_update"
        ):
            owner.select()
        with patch(
            "branespace.app.runtime.custody.registration_update.publish_windows_package_registration_update",
            side_effect=OSError("fixture lost public CAS acknowledgement"),
        ) as publish:
            with self.assertRaisesRegex(OSError, "lost public CAS acknowledgement"):
                owner.publish()
            for command in (owner.publish, owner.cancel):
                with self.assertRaisesRegex(DesktopServiceError, "update_incomplete"):
                    command()
            self.assertEqual(publish.call_count, 1)
        self.assertTrue(is_locked(self.paths.directory / "runner.lock"))
        owner.close()
        self.assertEqual(read_json(owner.attempt / "state.json")["phase"], "publishing")
        self.assertEqual(capture_settled_binding(self.paths.home), self.after)

    def published(self):
        owner = self.stopped()
        owner.admit()
        with (
            patch.object(registration_update, "publish_registration_update"),
            patch.object(registration_update, "publish_windows_package_registration_update"),
        ):
            owner.select()
            owner.publish()
        return owner

    def test_completion_is_one_attempt_and_releases_custody_only_when_participant_closes(self):
        owner = self.published()
        with patch.object(
            registration_update, "complete_windows_stopped_registration_update"
        ) as finish:
            self.assertEqual(owner.complete(), "completed")
            finish.assert_called_once_with(
                self.snapshot,
                self.plan,
                custody=owner.preparation.storage[self.paths.home],
                runtime_custody=owner.preparation.runtimes[self.paths.home],
                request=b"fixture-request",
            )
            self.assertTrue(is_locked(self.paths.directory / "runner.lock"))
            for command in (owner.complete, owner.publish, owner.cancel):
                with self.assertRaisesRegex(DesktopServiceError, "update_incomplete"):
                    command()
        owner.close()
        self.assertFalse(is_locked(self.paths.directory / "runner.lock"))
        self.assertEqual(read_json(owner.attempt / "state.json")["phase"], "completed")

    def test_uncertain_completion_is_not_repeated_or_cancelled(self):
        owner = self.published()
        with patch.object(
            registration_update,
            "complete_windows_stopped_registration_update",
            side_effect=OSError("fixture lost private completion reply"),
        ) as finish:
            with self.assertRaisesRegex(OSError, "lost private completion"):
                owner.complete()
            for command in (owner.complete, owner.cancel):
                with self.assertRaisesRegex(DesktopServiceError, "update_incomplete"):
                    command()
            self.assertEqual(finish.call_count, 1)
        owner.close()
        self.assertEqual(read_json(owner.attempt / "state.json")["phase"], "completing")

    def test_running_plan_cannot_be_finished_as_a_stopped_instance(self):
        owner = self.published()
        owner.preparation.plans = (replace(self.plan, was_running=True),)
        with patch.object(
            registration_update, "complete_windows_stopped_registration_update"
        ) as finish:
            with self.assertRaisesRegex(DesktopServiceError, "update_incomplete"):
                owner.complete()
            finish.assert_not_called()
        self.assertEqual(owner.state, "published")

    def test_running_completion_uses_original_service_and_never_the_stopped_path(self):
        owner = self.published()
        plan = replace(self.plan, was_running=True)
        owner.preparation.plans = (plan,)
        receipt = owner.received[self.paths.home] = Mock()
        with (
            patch.object(native_resume, "restart_windows_registered_consumer") as resume,
            patch.object(
                registration_update, "complete_windows_stopped_registration_update"
            ) as stopped,
        ):
            self.assertEqual(owner.complete(), "completed")
            resume.assert_called_once()
            self.assertEqual(
                resume.call_args.args, (owner.preparation, plan, receipt, owner.request)
            )
            self.assertGreater(resume.call_args.kwargs["deadline"], 0)
            stopped.assert_not_called()
            with self.assertRaisesRegex(DesktopServiceError, "update_incomplete"):
                owner.complete()
            self.assertEqual(resume.call_count, 1)

    def test_lost_running_completion_preserves_attempt_and_cannot_restart_again(self):
        owner = self.published()
        owner.preparation.plans = (replace(self.plan, was_running=True),)
        owner.received[self.paths.home] = Mock()
        with patch.object(
            native_resume, "restart_windows_registered_consumer", side_effect=OSError("lost reply")
        ) as resume:
            with self.assertRaises(OSError):
                owner.complete()
            with self.assertRaisesRegex(DesktopServiceError, "update_incomplete"):
                owner.complete()
            resume.assert_called_once()
        self.assertEqual(read_json(owner.attempt / "state.json")["phase"], "completing")

    def completion_fixture(self):
        owner = self.published()
        native_paths = SimpleNamespace(
            platform="win32",
            home=self.paths.home,
            directory=self.paths.directory,
            state=self.paths.state,
        )
        self.snapshot.consumers = (SimpleNamespace(paths=native_paths, selection=self.plan.before),)
        self.snapshot._current_consumers = (
            SimpleNamespace(paths=native_paths, selection=self.plan.after),
        )
        journal = native_paths.directory / "registration-update.json"
        write_bytes(journal, json_bytes({**self.plan.evidence(), "phase": "selected"}))
        proof = self.enterContext(
            patch.object(
                registration_update,
                "_windows_registration_completion",
                side_effect=lambda *args: nullcontext(lambda: None),
            )
        )
        shared = self.enterContext(
            patch.object(registration_update.SharedPackageRegistration, "for_selection")
        )
        self.enterContext(
            patch.object(type(owner.preparation.runtimes[self.paths.home]), "require_windows")
        )

        def complete(plan=None):
            return registration_update.complete_windows_stopped_registration_update(
                self.snapshot,
                self.plan if plan is None else plan,
                custody=owner.preparation.storage[self.paths.home],
                runtime_custody=owner.preparation.runtimes[self.paths.home],
                request=b"fixture-request",
            )

        return complete, journal, shared.return_value, proof

    def test_private_completion_reads_back_exact_public_record_and_preserves_stopped_state(self):
        complete, journal, shared, _ = self.completion_fixture()
        before = self.paths.state.read_bytes() if self.paths.state.exists() else None
        self.assertEqual(complete(), "completed")
        self.assertEqual(read_json(journal), {**self.plan.evidence(), "phase": "completed"})
        with patch.object(registration_update, "write_bytes") as write:
            self.assertEqual(complete(), "completed")
            write.assert_not_called()
        self.assertEqual(shared.require_active.call_count, 2)
        shared.publish_replacement.assert_not_called()
        self.assertEqual(
            self.paths.state.read_bytes() if self.paths.state.exists() else None, before
        )

    def test_missing_publication_or_foreign_private_journal_keeps_startup_hold(self):
        complete, journal, shared, _ = self.completion_fixture()
        shared.require_active.side_effect = DesktopServiceError("package_registration_incomplete")
        with self.assertRaisesRegex(DesktopServiceError, "package_registration_incomplete"):
            complete()
        self.assertEqual(read_json(journal)["phase"], "selected")
        shared.require_active.side_effect = None
        foreign = {**self.plan.evidence(), "phase": "selected", "after_sha256": "f" * 64}
        write_bytes(journal, json_bytes(foreign), replace=True)
        with self.assertRaisesRegex(DesktopServiceError, "update_registration_changed"):
            complete()
        self.assertEqual(read_json(journal), foreign)

    def test_selection_refuses_inventory_drift_before_publication(self):
        owner = self.stopped()
        owner.admit()
        self.snapshot.require_current.side_effect = DesktopServiceError("registration_changed")
        with patch(
            "branespace.app.runtime.custody.registration_update.publish_registration_update"
        ) as publish:
            with self.assertRaisesRegex(DesktopServiceError, "registration_changed"):
                owner.select()
            publish.assert_not_called()
        self.assertEqual(owner.state, "storage_admitted")

    def test_unverified_installed_release_cannot_admit_a_database(self):
        owner = self.stopped()
        self.release.side_effect = RuntimeError("fixture changed release")
        with patch.object(storage, "admit_selected_core_update") as admit:
            with self.assertRaisesRegex(RuntimeError, "changed release"):
                owner.admit()
            admit.assert_not_called()
        self.assertEqual(capture_settled_binding(self.paths.home), self.binding)
        self.assertIsNone(read_maintenance(self.paths.home))
        self.assertEqual(owner.state, "backed_up")
        owner.close()
        self.assertEqual(read_json(owner.attempt / "state.json")["phase"], "backed_up")

    def test_changed_selected_binding_blocks_admission_before_effect(self):
        owner = self.stopped()
        with (
            patch(
                "branespace.bootstrap.storage.maintenance.capture_settled_binding",
                return_value=self.after,
            ),
            patch.object(storage, "admit_selected_core_update") as admit,
            self.assertRaisesRegex(DesktopServiceError, "storage_selection_changed"),
        ):
            owner.admit()
        admit.assert_not_called()
        self.assertIsNone(read_maintenance(self.paths.home))

    def test_committed_but_unpublished_admission_retains_uncertainty_without_replay(self):
        owner = self.stopped()
        with (
            patch.object(
                storage_maintenance,
                "publish_maintained_binding",
                side_effect=OSError("lost publication"),
            ),
            self.assertRaisesRegex(OSError, "lost publication"),
        ):
            owner.admit()
        self.assertEqual(read_maintenance(self.paths.home), self.scope.intent)
        with patch.object(storage, "admit_selected_core_update") as again:
            with self.assertRaisesRegex(DesktopServiceError, "update_incomplete"):
                owner.admit()
            with self.assertRaisesRegex(DesktopServiceError, "update_incomplete"):
                owner.cancel()
            again.assert_not_called()
        owner.close()
        self.assertEqual(read_json(owner.attempt / "state.json")["phase"], "admitting_storage")
        self.assertFalse(is_locked(self.paths.directory / "runner.lock"))

    def test_released_storage_custody_cannot_admit(self):
        owner = self.stopped()
        owner.custody.close()
        with (
            patch.object(storage, "admit_selected_core_update") as admit,
            self.assertRaises(CoreStorageUnavailable),
        ):
            owner.admit()
        admit.assert_not_called()
        self.assertIsNone(read_maintenance(self.paths.home))

    def test_mismatched_scope_is_rejected_before_private_update_journal(self):
        with self.assertRaisesRegex(DesktopServiceError, "storage_selection_changed"):
            self.owner(scope=object())
        workspace = self.paths.directory.parent.parent / "package-updates" / self.update
        self.assertFalse(workspace.exists())
