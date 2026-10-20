"""Native Windows recovery-anchor scenarios; portable parsing is checked separately."""

import os
import subprocess
import sys
import unittest

from branespace.bootstrap.storage import history, restore
from branespace.bootstrap.storage.history_files import anchor_directory, anchor_names
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.substrate.restore.custody import test_history_anchor as anchors
from tests.integration.substrate.restore.custody import test_restore_intent as intents


@unittest.skipUnless(os.name == "nt", "requires native Windows NTFS custody")
class WindowsHistoryAnchorTests(intents.RestoreIntentTests):
    restored = anchors.HistoryAnchorTests.restored

    def test_reader_excludes_restore(self):
        anchors.HistoryAnchorTests.test_shared_reader_blocks_restore_and_closed_anchor_blocks_old_handle(
            self
        )

    def test_partial_publication_stays_closed(self):
        anchors.HistoryAnchorTests.test_home_publication_without_anchor_ack_stays_closed_then_settles_same_receipt(
            self
        )

    def child(self, *, exclusive):
        code = """
import sys
from pathlib import Path
from branespace.bootstrap.storage.history_files import anchor_directory
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
try:
    with anchor_directory(Path(sys.argv[1]), Path(sys.argv[2]), exclusive=sys.argv[3]=='1'):
        pass
except CoreStorageUnavailable:
    sys.exit(23)
"""
        child = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                code,
                str(self.home),
                str(self.external),
                str(int(exclusive)),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(child.stderr, "")
        return child.returncode

    def test_native_cross_process_shared_and_exclusive_custody(self):
        self.settle()
        with anchor_directory(self.home, self.external, exclusive=False):
            self.assertEqual(self.child(exclusive=False), 0)
            self.assertEqual(self.child(exclusive=True), 23)
        with anchor_directory(self.home, self.external, exclusive=True):
            self.assertEqual(self.child(exclusive=False), 23)
            self.assertEqual(self.child(exclusive=True), 23)
        self.assertEqual(self.child(exclusive=True), 0)

    def test_retained_inventory_and_recovery_record_survive_reopening(self):
        self.settle()
        with (
            personal_storage_maintenance(self.home) as custody,
            history.exclusive_history(self.home, custody=custody, binding=self.binding) as lease,
        ):
            intent = self.prepare(lease)
        # Enough long names to exercise more than one native enumeration page.
        extra = {f"note-{i:04d}-" + "n" * 180 for i in range(400)}
        for name in extra:
            (self.external / name).write_bytes(b"test-only")
        with anchor_directory(self.home, self.external, exclusive=False) as directory:
            names = set(anchor_names(directory))
            self.assertTrue(extra <= names)
            self.assertEqual(names, set(anchor_names(directory)))
        with self.assertRaises(CoreStorageUnavailable):
            tuple(anchor_names(directory))
        with (
            personal_storage_maintenance(self.home) as custody,
            history.exclusive_history(self.home, custody=custody, binding=self.binding) as lease,
        ):
            records = restore.list_restore_records(lease)
            self.assertEqual([item.intent for item in records], [intent])
            self.assertEqual(records[0].phase, "prepared")
            self.assertEqual(lease.inspect().phase, "closed")

    def test_inside_home_creation_and_linked_lock_are_rejected(self):
        inside = self.home / "unwanted-anchor"
        with (
            self.assertRaises(CoreStorageUnavailable),
            anchor_directory(self.home, inside, exclusive=True, create=True),
        ):
            self.fail("Inside-home anchor was admitted.")
        self.assertFalse(inside.exists())
        os.link(self.external / "admission.lock", self.external / "lock-alias")
        with (
            self.assertRaises(CoreStorageUnavailable),
            anchor_directory(self.home, self.external, exclusive=False),
        ):
            self.fail("Hard-linked lock was admitted.")
