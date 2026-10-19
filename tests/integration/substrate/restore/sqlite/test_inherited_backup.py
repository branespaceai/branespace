"""Real database/file backup through a native owner's inherited exclusive gate."""

import os
import subprocess
import sys
import unittest
from unittest.mock import patch

from branespace.app.runtime.storage.backup_archive import CoreBackupManifest
from branespace.app.services.backups import personal_restore
from branespace.bootstrap.storage.runtime import (
    borrow_native_storage_maintenance,
    personal_storage_maintenance,
    personal_storage_runtime,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.substrate.restore.sqlite import test_personal_backup as backup_fixture
from tests.integration.substrate.restore.sqlite import test_personal_restore as restore_fixture

_CAPTURE = """
import sys
from pathlib import Path
from branespace.app.services.backups.personal import create_personal_backup_under_maintenance
from branespace.app.services.backups.personal_restore import verify_personal_backup_under_maintenance
from branespace.bootstrap.storage.runtime import borrow_native_storage_maintenance
home, directory, anchor = map(Path, sys.argv[1:4])
with borrow_native_storage_maintenance(home, directory=int(sys.argv[4]), descriptor=int(sys.argv[5])) as custody:
    manifest = create_personal_backup_under_maintenance(
        home=home, custody=custody, directory=directory, admission_directory=anchor,
    )
    verified = verify_personal_backup_under_maintenance(
        home=home, custody=custody, backup_directory=directory,
    )
    assert verified == manifest
    print(manifest.backup_id)
"""


@unittest.skipUnless(os.name == "posix" and os.getuid() != 0, "Native OS-user handle custody")
class InheritedPersonalBackupTests(unittest.TestCase):
    setUp = backup_fixture.SQLitePersonalBackupTests.setUp
    artifact = backup_fixture.SQLitePersonalBackupTests.artifact
    create = backup_fixture.SQLitePersonalBackupTests.create
    verify_completion = backup_fixture.SQLitePersonalBackupTests.verify_completion
    later_message = restore_fixture.SQLitePersonalRestoreTests.later_message

    def assert_excluded(self):
        for enter in (personal_storage_runtime, personal_storage_maintenance):
            with self.assertRaises(CoreStorageUnavailable), enter(self.home, require_existing=True):
                self.fail("the receiver released the native owner's storage gate")

    def test_receiver_captures_and_verifies_then_explicit_recovery_restores_database_and_files(
        self,
    ):
        from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
        from branespace.kernel.domain.substrate.objects import ObjectId

        content = bytes(range(256)) * 16385
        artifact = self.artifact(content)
        with personal_storage_runtime(self.home, require_existing=True) as owner:
            directory, descriptor = owner.duplicate_native_update_handles()
        try:
            result = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-c",
                    _CAPTURE,
                    str(self.home),
                    str(self.directory),
                    str(self.external),
                    str(directory),
                    str(descriptor),
                ],
                pass_fds=(directory, descriptor),
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assert_excluded()
        finally:
            os.close(descriptor)
            os.close(directory)
        manifest = CoreBackupManifest.from_bytes((self.directory / "manifest.json").read_bytes())
        self.assertEqual(result.stdout.strip(), manifest.backup_id)
        self.verify_completion(manifest)
        later = self.later_message()
        record = personal_restore.prepare_personal_restore(
            home=self.home,
            backup_directory=self.directory,
            safety_directory=self.root / "safety",
        )
        objects = LocalObjectStore(root=self.home / "objects")
        objects.delete(ObjectId(artifact.content_object_id))
        finished = personal_restore.apply_personal_restore(
            home=self.home,
            restore_id=record.intent.restore_id,
            review_digest=record.intent.review_ack_digest,
        )
        self.assertEqual(finished.phase, "settled")
        from branespace.app.runtime.storage.selection import select_core_storage

        selected = select_core_storage(self.home)
        self.assertEqual(selected.binding.identity, manifest.revision.identity)
        with selected.conversation_storage().session(readonly=True) as session:
            self.assertIsNotNone(session.branes.get_brane(self.message.message_id))
            self.assertIsNone(session.branes.get_brane(later.message_id))
        self.assertEqual(objects.get(ObjectId(artifact.content_object_id)), content)

    def test_corrupt_archive_is_refused_without_releasing_inherited_custody(self):
        self.create()
        with (self.directory / "core.dump").open("r+b") as stream:
            stream.seek(128)
            stream.write(b"corrupt")
        with personal_storage_runtime(self.home, require_existing=True) as owner:
            directory, descriptor = owner.duplicate_native_update_handles()
        try:
            with borrow_native_storage_maintenance(
                self.home, directory=directory, descriptor=descriptor
            ) as custody:
                with self.assertRaises(CoreStorageUnavailable):
                    personal_restore.verify_personal_backup_under_maintenance(
                        home=self.home, custody=custody, backup_directory=self.directory
                    )
                self.assert_excluded()
            self.assert_excluded()
            with (
                patch.object(
                    personal_restore,
                    "capture_settled_binding",
                    side_effect=AssertionError("expired custody reached storage selection"),
                ),
                self.assertRaises(CoreStorageUnavailable),
            ):
                personal_restore.verify_personal_backup_under_maintenance(
                    home=self.home, custody=custody, backup_directory=self.directory
                )
        finally:
            os.close(descriptor)
            os.close(directory)
