import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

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
