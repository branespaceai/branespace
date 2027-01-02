import unittest
from contextlib import nullcontext
from dataclasses import replace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.runtime.storage import managed_restore as managed
from branespace.bootstrap.storage import history, restore
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.substrate.restore.custody import test_history_anchor as anchors


class RestoreIntentTests(unittest.TestCase):
    setUp = anchors.HistoryAnchorTests.setUp
    settle = anchors.HistoryAnchorTests.settle

    def prepare(self, lease):
        backup = history.RetainedCoreBackup(
            str(uuid4()), self.binding.admission, "b" * 64, "c" * 64, "d" * 64
        )
        lease.retain_backup(backup)
        intent = restore.CoreRestoreIntent(
            str(uuid4()),
            self.binding.admission,
            3,
            backup,
            str(uuid4()),
            10,
            str(self.root / "backup"),
            str(self.root / "safety"),
            "e" * 64,
            "f" * 64,
            "a" * 64,
            "b" * 64,
            str(uuid4()),
            1000,
        )
        restore.prepare_restore_record(lease, intent)
        lease.close_admission(restore_id=intent.restore_id, intent_digest=intent.digest)
        return intent

    def test_replacement_entry_is_single_use_even_after_lost_ack(self):
        self.settle()
        publish = restore._publish_bytes

        def lost_ack(*args, **kwargs):
            publish(*args, **kwargs)
            raise OSError("injected uncertain acknowledgement")

        with (
            personal_storage_maintenance(self.home) as custody,
            history.exclusive_history(self.home, custody=custody, binding=self.binding) as lease,
        ):
            intent = self.prepare(lease)
            with patch.object(restore, "_publish_bytes", lost_ack), self.assertRaises(OSError):
                restore.enter_restore_replacement(lease, intent)
            self.assertEqual(restore.read_restore_record(lease, intent.restore_id).phase, "entered")
            with self.assertRaisesRegex(CoreStorageUnavailable, "without replay"):
                restore.enter_restore_replacement(lease, intent)
            self.assertEqual(lease.inspect().phase, "closed")

    def test_restore_plan_cannot_be_repointed_after_admission_closure(self):
        self.settle()
        with (
            personal_storage_maintenance(self.home) as custody,
            history.exclusive_history(self.home, custody=custody, binding=self.binding) as lease,
        ):
            intent = self.prepare(lease)
            for altered in (
                replace(intent, cutover_iat=1001),
                replace(intent, review_digest="f" * 64),
                replace(intent, history_id=str(uuid4())),
            ):
                with self.assertRaises(CoreStorageUnavailable):
                    restore.enter_restore_replacement(lease, altered)
            self.assertEqual(
                restore.read_restore_record(lease, intent.restore_id).phase, "prepared"
            )

    def test_publication_and_settlement_require_the_exact_canonical_receipt(self):
        self.settle()
        with (
            personal_storage_maintenance(self.home) as custody,
            history.exclusive_history(self.home, custody=custody, binding=self.binding) as lease,
        ):
            intent = self.prepare(lease)
            admission = intent.transition().admission(str(uuid4()), 15)
            with self.assertRaises(CoreStorageUnavailable):
                restore.observe_restore_publication(lease, intent, admission)
            restore.enter_restore_replacement(lease, intent)
            with self.assertRaises(CoreStorageUnavailable):
                restore.observe_restore_publication(
                    lease, intent, replace(admission, cutover_iat=1001)
                )
            published = restore.observe_restore_publication(lease, intent, admission)
            self.assertEqual(
                restore.observe_restore_publication(lease, intent, admission), published
            )
            with self.assertRaises(CoreStorageUnavailable):
                restore.settle_restore_record(lease, intent, admission)
            lease.publish_admission(
                admission, restore_id=intent.restore_id, intent_digest=intent.digest
            )
            settled = restore.settle_restore_record(lease, intent, admission)
            self.assertEqual(settled.phase, "settled")
            self.assertEqual(restore.settle_restore_record(lease, intent, admission), settled)
            self.assertEqual(settled.intent.departed, self.binding.admission)

    def managed_readback(self, *, journal="published"):
        self.settle()
        custody = self.enterContext(personal_storage_maintenance(self.home))
        with history.exclusive_history(self.home, custody=custody, binding=self.binding) as anchor:
            intent = self.prepare(anchor)
            restore.enter_restore_replacement(anchor, intent)
            admission = intent.transition().admission(str(uuid4()), 15)
            if journal != "entered":
                receipt = (
                    replace(admission, transition_sequence=16) if journal == "other" else admission
                )
                restore.observe_restore_publication(anchor, intent, receipt)
            binding = anchor.publish_admission(
                admission, restore_id=intent.restore_id, intent_digest=intent.digest
            )
        selected = Mock(home=self.home, history_binding=binding)
        backup = Mock(revision=selected.binding.admitted_revision, objects=())
        self.enterContext(
            patch.object(managed, "_captain", return_value=nullcontext((selected, custody)))
        )
        self.enterContext(
            patch.object(managed, "_artifacts", return_value=(backup, None, Mock(exclusions=())))
        )
        objects = self.enterContext(patch.object(managed, "restore_objects"))

        def reconcile():
            return managed.reconcile_managed_restore(
                home=self.home,
                configuration_file=self.root / "service",
                restore_id=intent.restore_id,
            )

        return intent, admission, selected, objects, reconcile

    def test_managed_ready_readback_finishes_only_the_exact_receipt_without_file_replay(self):
        intent, admission, selected, objects, reconcile = self.managed_readback()
        native = selected.restoration_storage()
        native.current_history.return_value = replace(admission, transition_event_id=str(uuid4()))
        with self.assertRaises(CoreStorageUnavailable):
            reconcile()
        self.assertEqual((objects.call_count, native.finish_restoration.call_count), (0, 0))
        native.current_history.return_value = admission
        self.assertEqual(reconcile().phase, "settled")
        native.finish_restoration.assert_called_once_with(intent.transition(), admission)
        objects.assert_not_called()

    def test_managed_ready_readback_requires_the_published_journal_receipt(self):
        _, admission, selected, objects, reconcile = self.managed_readback(journal="other")
        native = selected.restoration_storage()
        native.current_history.return_value = admission
        selected.with_history.return_value = nullcontext(selected)
        with self.assertRaises(CoreStorageUnavailable):
            reconcile()
        self.assertEqual((objects.call_count, native.finish_restoration.call_count), (0, 0))

    def test_managed_entered_readback_requires_closed_admission_before_publication(self):
        intent, admission, selected, objects, reconcile = self.managed_readback(journal="entered")
        native = selected.restoration_storage()
        native.current_history.return_value = intent.backup.admission
        lease = Mock()
        lease.publish_history.return_value = admission
        native.restoration.return_value = nullcontext(lease)
        with (
            patch.object(managed, "_with_history", return_value=nullcontext(selected)),
            self.assertRaises(CoreStorageUnavailable),
        ):
            reconcile()
        self.assertEqual(
            (
                lease.confirm_replacement.call_count,
                lease.publish_history.call_count,
                objects.call_count,
            ),
            (0, 0, 0),
        )

    def test_editable_manifest_cannot_create_independent_backup_provenance(self):
        self.settle()
        with (
            personal_storage_maintenance(self.home) as custody,
            history.exclusive_history(self.home, custody=custody, binding=self.binding) as lease,
        ):
            intent = self.prepare(lease)
            # Even an otherwise valid value cannot change a retained backup's identity/digest.
            forged = replace(intent, backup=replace(intent.backup, manifest_digest="f" * 64))
            with self.assertRaises(CoreStorageUnavailable):
                restore.prepare_restore_record(lease, forged)
            self.assertEqual(restore.read_restore_record(lease, intent.restore_id).intent, intent)
