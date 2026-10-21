"""Windows participant admission using real selected SQLite and private custody.

Only Windows reservation/retirement and packaged-release verification are
substituted here; the separate native rehearsal exercises those OS boundaries.
"""

import sys
import unittest
from dataclasses import replace
from unittest.mock import patch

from branespace.app.runtime.custody import storage, updates
from branespace.app.runtime.desktop import windows
from branespace.app.runtime.desktop.files import DesktopServiceError, is_locked, read_json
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
        return owner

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
        self.assertEqual(len(intent["storage_intents"]), 1)
        self.assertEqual(intent["storage_intents"][0]["before"]["artifact_digest"], "0" * 64)
        self.release.assert_called_once()
        with self.assertRaisesRegex(DesktopServiceError, "update_incomplete"):
            owner.cancel()
        owner.close()
        self.assertFalse(is_locked(self.paths.directory / "runner.lock"))
        self.assertEqual(read_json(owner.attempt / "state.json")["phase"], "storage_admitted")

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
        self.assertEqual(owner.state, "stopped")
        owner.close()
        self.assertEqual(read_json(owner.attempt / "state.json")["phase"], "stopped")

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
