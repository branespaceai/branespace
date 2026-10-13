import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage import history
from branespace.bootstrap.storage.files import read_bindings
from branespace.bootstrap.storage.history_files import anchor_directory
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)


class HistoryAnchorTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.home = ensure_home(self.root / "home")
        read_bindings(self.home, initializing=True)
        self.identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        self.external = self.root / "admission"
        with personal_storage_maintenance(self.home) as custody:
            self.binding = history.stage_history_anchor(
                self.home, custody=custody, identity=self.identity, directory=self.external
            )

    def settle(self):
        with (
            personal_storage_maintenance(self.home) as custody,
            history.exclusive_history(self.home, custody=custody, binding=self.binding) as lease,
        ):
            self.binding = lease.publish_admission(self.binding.admission)

    def restored(self):
        return CoreHistoryAdmission(
            self.identity,
            str(uuid4()),
            str(uuid4()),
            100,
            "b" * 64,
            1000,
            self.binding.admission.anchor_id,
            self.binding.admission.anchor_digest,
        )

    def test_partial_enrollment_is_closed_and_exact_reconciliation_retains_identity(self):
        with self.assertRaises(CoreStorageUnavailable), history.admitted_history(self.binding):
            self.fail("Unsettled enrollment admitted a runtime.")
        with personal_storage_maintenance(self.home) as custody:
            repeated = history.stage_history_anchor(
                self.home, custody=custody, identity=self.identity, directory=self.external
            )
            self.assertEqual(repeated, self.binding)
        self.settle()
        with history.admitted_history(self.binding) as admitted:
            self.assertEqual(admitted.identity, self.identity)
            self.assertEqual(admitted.history_id, self.identity.history_id)
        self.assertEqual(os.stat(self.external).st_mode & 0o777, 0o700)
        for path in self.external.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_shared_reader_blocks_restore_and_closed_anchor_blocks_old_handle(self):
        self.settle()
        with personal_storage_maintenance(self.home) as custody:
            with (
                history.admitted_history(self.binding),
                self.assertRaises(CoreStorageUnavailable),
                history.exclusive_history(self.home, custody=custody, binding=self.binding),
            ):
                self.fail("Restore overlapped admitted reader.")
            with history.exclusive_history(
                self.home, custody=custody, binding=self.binding
            ) as lease:
                closed = lease.close_admission(restore_id=str(uuid4()), intent_digest="c" * 64)
                self.assertEqual(closed.phase, "closed")
        with self.assertRaises(CoreStorageUnavailable), history.admitted_history(self.binding):
            self.fail("Retained handle ignored external closure.")

    def test_another_restore_cannot_replace_unresolved_intent(self):
        self.settle()
        with (
            personal_storage_maintenance(self.home) as custody,
            history.exclusive_history(self.home, custody=custody, binding=self.binding) as lease,
        ):
            first = lease.close_admission(restore_id=str(uuid4()), intent_digest="c" * 64)
            self.assertEqual(
                lease.close_admission(
                    restore_id=first.restore_id, intent_digest=first.intent_digest
                ),
                first,
            )
            with self.assertRaises(CoreStorageUnavailable):
                lease.close_admission(restore_id=str(uuid4()), intent_digest="c" * 64)
            with self.assertRaises(CoreStorageUnavailable):
                lease.publish_admission(
                    self.restored(), restore_id=first.restore_id, intent_digest="d" * 64
                )

    def test_home_publication_without_anchor_ack_stays_closed_then_settles_same_receipt(self):
        self.settle()
        original = self.binding
        restored = self.restored()
        publish = history._publish_bytes

        def crash_before_anchor(directory, filename, raw, **kwargs):
            if filename == history._STATE_FILE:
                raise OSError("injected after native receipt and home publication")
            return publish(directory, filename, raw, **kwargs)

        with (
            personal_storage_maintenance(self.home) as custody,
            history.exclusive_history(self.home, custody=custody, binding=self.binding) as lease,
        ):
            closed = lease.close_admission(restore_id=str(uuid4()), intent_digest="c" * 64)
            with (
                patch.object(history, "_publish_bytes", crash_before_anchor),
                self.assertRaises(OSError),
            ):
                lease.publish_admission(
                    restored,
                    restore_id=closed.restore_id,
                    intent_digest=closed.intent_digest,
                )
        advanced = history.read_history_binding(self.home, self.identity)
        self.assertEqual(advanced.admission, restored)
        for binding in (original, advanced):
            with self.assertRaises(CoreStorageUnavailable), history.admitted_history(binding):
                self.fail("Mismatched three-way publication admitted.")
        with (
            personal_storage_maintenance(self.home) as custody,
            history.exclusive_history(self.home, custody=custody, binding=advanced) as lease,
        ):
            settled = lease.publish_admission(
                restored, restore_id=closed.restore_id, intent_digest=closed.intent_digest
            )
            revision = lease.inspect().revision
            self.assertEqual(
                lease.publish_admission(
                    restored, restore_id=closed.restore_id, intent_digest=closed.intent_digest
                ),
                settled,
            )
            self.assertEqual(lease.inspect().revision, revision)
        with history.admitted_history(settled):
            pass
        with self.assertRaises(CoreStorageUnavailable), history.admitted_history(original):
            self.fail("Old history was silently rebound.")
        self.assertEqual(settled.admission.identity, original.admission.identity)

    def test_missing_or_repointed_anchor_and_home_records_do_not_adopt_native_history(self):
        self.settle()
        state = self.external / history._STATE_FILE
        data = state.read_bytes()
        state.unlink()
        with self.assertRaises(CoreStorageUnavailable), history.admitted_history(self.binding):
            pass
        state.write_bytes(data)
        state.chmod(0o600)
        home_record = self.home / "config" / history._HOME_FILE
        home_record.unlink()
        with self.assertRaises(CoreStorageUnavailable), history.admitted_history(self.binding):
            pass

    def test_nonprivate_linked_or_inside_home_anchor_is_rejected(self):
        self.external.chmod(0o755)
        with (
            self.assertRaises(CoreStorageUnavailable),
            anchor_directory(self.home, self.external, exclusive=False),
        ):
            pass
        self.external.chmod(0o700)
        lock = self.external / "admission.lock"
        os.link(lock, self.external / "lock-copy")
        with (
            self.assertRaises(CoreStorageUnavailable),
            anchor_directory(self.home, self.external, exclusive=False),
        ):
            pass
        with (
            personal_storage_maintenance(self.home) as custody,
            self.assertRaises(CoreStorageUnavailable),
        ):
            history.stage_history_anchor(
                self.home,
                custody=custody,
                identity=self.identity,
                directory=self.home / "admission",
            )
        self.assertFalse((self.home / "admission").exists())

    def test_lease_expires_and_duplicate_json_keys_fail_closed(self):
        with personal_storage_maintenance(self.home) as custody:
            with history.exclusive_history(
                self.home, custody=custody, binding=self.binding
            ) as lease:
                pass
            with self.assertRaises(CoreStorageUnavailable):
                lease.inspect()
        state = self.external / history._STATE_FILE
        value = json.loads(state.read_bytes())
        state.write_text(json.dumps(value)[:-1] + ',"phase":"ready"}')
        with self.assertRaises(CoreStorageUnavailable), history.admitted_history(self.binding):
            pass

    def test_exact_home_and_anchor_descriptor_are_bound(self):
        other = ensure_home(self.root / "other")
        read_bindings(other, initializing=True)
        with (
            personal_storage_maintenance(other) as custody,
            self.assertRaises(CoreStorageUnavailable),
        ):
            history.stage_history_anchor(
                other, custody=custody, identity=self.identity, directory=self.external
            )
        with self.assertRaises(CoreStorageUnavailable):
            replace(self.binding, admission=replace(self.binding.admission, anchor_digest="e" * 64))

    def test_backup_authority_is_retained_outside_editable_archive_manifest(self):
        self.settle()
        receipt = history.RetainedCoreBackup(
            str(uuid4()), self.binding.admission, "c" * 64, "d" * 64, "e" * 64
        )
        with (
            personal_storage_maintenance(self.home) as custody,
            history.exclusive_history(self.home, custody=custody, binding=self.binding) as lease,
        ):
            self.assertIsNone(lease.retained_backup(receipt.backup_id))
            self.assertEqual(lease.retain_backup(receipt), receipt)
            self.assertEqual(lease.retain_backup(receipt), receipt)
            with self.assertRaises(CoreStorageUnavailable):
                lease.retain_backup(replace(receipt, manifest_digest="f" * 64))
            lease.close_admission(restore_id=str(uuid4()), intent_digest="a" * 64)
            self.assertEqual(lease.retained_backup(receipt.backup_id), receipt)
            with self.assertRaises(CoreStorageUnavailable):
                lease.retain_backup(replace(receipt, backup_id=str(uuid4())))
