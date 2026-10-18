import hashlib
import json
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage import backup_archive as archive
from branespace.app.runtime.storage.backup_objects import ObjectArchiveManifest
from branespace.bootstrap.storage import history
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.kernel.domain.substrate.storage import (
    CoreRestoreRetention,
    CoreStorageFingerprint,
    CoreStorageRevision,
    CoreStorageUnavailable,
    RetainedWorkFact,
)
from branespace.kernel.ports.substrate.namespace import CapturedCoreBackup
from tests.integration.substrate.restore.custody import test_history_anchor as anchors


class BackupArchiveTests(unittest.TestCase):
    setUp = anchors.HistoryAnchorTests.setUp
    settle = anchors.HistoryAnchorTests.settle

    def retention(self, count):
        return CoreRestoreRetention(
            self.binding.admission,
            self.binding.admission.history_id,
            str(uuid4()),
            1,
            str(uuid4()),
            2000,
            2000,
            "a" * 64,
            tuple(
                RetainedWorkFact(
                    self.binding.admission.history_id,
                    "job",
                    str(uuid4()),
                    str(uuid4()),
                    n + 1,
                    "outcome_unknown",
                    "b" * 64,
                )
                for n in range(count)
            ),
            (),
        )

    def manifest(self, directory):
        fingerprint = CoreStorageFingerprint(
            self.binding.admission,
            "b" * 64,
            "c" * 64,
            "d" * 64,
            "e" * 64,
            str(uuid4()),
            10,
            (("events", 10),),
        )
        return archive.CoreBackupManifest(
            str(uuid4()),
            CoreStorageRevision(self.identity, 1, "c" * 64, self.identity.bootstrap_digest),
            fingerprint,
            "f" * 64,
            "17.11",
            ObjectArchiveManifest((), 0, 0, 0, ()),
            archive.write_retention(directory, self.retention(2)),
        )

    def test_complete_review_is_chunked_and_digest_bound_without_truncation(self):
        directory = self.root / "archive"
        directory.mkdir(mode=0o700)
        retention = self.retention(500)
        index = archive.write_retention(directory, retention)
        self.assertGreater(len(index.part_digests), 1)
        restored = archive.read_retention(directory, index)
        self.assertEqual(restored, retention)
        self.assertEqual(len(restored.review), 500)
        self.assertEqual(restored.review_digest, retention.review_digest)
        (directory / "review-000001.part").unlink()
        with self.assertRaises(CoreStorageUnavailable):
            archive.read_retention(directory, index)

    def test_arbitrary_valid_archive_manifest_cannot_authenticate_itself(self):
        self.settle()
        directory = self.root / "archive"
        directory.mkdir(mode=0o700)
        manifest = self.manifest(directory)
        archive.publish_manifest(directory, manifest)
        with (
            personal_storage_maintenance(self.home) as custody,
            history.exclusive_history(self.home, custody=custody, binding=self.binding) as lease,
        ):
            with self.assertRaises(CoreStorageUnavailable):
                archive.read_retained_manifest(directory, lease)
            lease.retain_backup(manifest.receipt())
            self.assertEqual(archive.read_retained_manifest(directory, lease), manifest)
            tampered = replace(manifest, archive_digest="1" * 64)
            (directory / "manifest.json").write_bytes(tampered.to_bytes())
            self.assertEqual(
                hashlib.sha256(tampered.to_bytes()).hexdigest(), tampered.receipt().manifest_digest
            )
            with self.assertRaises(CoreStorageUnavailable):
                archive.read_retained_manifest(directory, lease)

    def test_manifest_canonical_decoding_rejects_unknown_fields_and_duplicate_keys(self):
        directory = self.root / "archive"
        directory.mkdir(mode=0o700)
        manifest = self.manifest(directory)
        raw = manifest.to_bytes()
        self.assertEqual(archive.CoreBackupManifest.from_bytes(raw), manifest)
        # Exact tool compatibility belongs to the selected adapter. The host
        # retains a bounded label and provenance, not a global engine/version.
        different = replace(manifest, tool_version="other-native-runtime-2")
        self.assertEqual(archive.CoreBackupManifest.from_bytes(different.to_bytes()), different)
        for invalid in (None, "", "x" * 129, "version\nsecret", "non-ascii-\u00e9"):
            with self.subTest(invalid=invalid), self.assertRaises(CoreStorageUnavailable):
                replace(manifest, tool_version=invalid)
        values = json.loads(raw)
        values["extra"] = "untrusted"
        with self.assertRaises(CoreStorageUnavailable):
            archive.CoreBackupManifest.from_bytes(json.dumps(values).encode())
        with self.assertRaises(CoreStorageUnavailable):
            archive.CoreBackupManifest.from_bytes(raw[:-1] + b',"schema":1}')

    def test_incoherent_capture_cannot_publish_objects_or_backup_provenance(self):
        from branespace.app.runtime.storage import managed_restore

        directory = self.root / "archive"
        directory.mkdir(mode=0o700)
        manifest = self.manifest(directory)
        captured = CapturedCoreBackup(
            manifest.fingerprint,
            manifest.archive_digest,
            manifest.tool_version,
            self.retention(2),
            (),
        )
        selected = SimpleNamespace(
            home=self.home,
            binding=SimpleNamespace(admitted_revision=manifest.revision),
            history_binding=self.binding,
        )
        with patch.object(archive, "capture_objects") as objects:
            with self.assertRaises(CoreStorageUnavailable):
                managed_restore._capture_archive(selected, captured, directory)
            objects.assert_not_called()
        self.assertFalse((directory / "manifest.json").exists())
