import hashlib
import json
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage import backup_archive as archive
from branespace.app.runtime.storage.backup_configuration import ConfigurationArchive
from branespace.app.runtime.storage.backup_objects import ObjectArchiveManifest
from branespace.bootstrap.storage import history
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.kernel.domain.substrate.storage import (
    BackupCapacityExceeded,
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

    def test_large_native_table_roster_round_trips_without_truncation(self):
        directory = self.root / "archive"
        directory.mkdir(mode=0o700)
        manifest = self.manifest(directory)
        # Native record projections add 55-character names to the Core table list.
        tables = tuple((f"dr_{n:052d}", 2**63 - 1) for n in range(512))
        fingerprint = replace(manifest.fingerprint, table_counts=tables)
        expanded = replace(manifest, fingerprint=fingerprint)
        self.assertEqual(archive.CoreBackupManifest.from_bytes(expanded.to_bytes()), expanded)

        payload = json.loads(expanded.to_bytes())
        for invalid in (
            (),
            tables + (("events", 1),),
            tables[:-1] + (tables[-2],),
            tables[:-2] + (tables[-1], tables[-2]),
            tables[:-1] + (("invalid-name", 0),),
            tables[:-1] + (("events", True),),
        ):
            payload["fingerprint"]["table_counts"] = invalid
            with self.assertRaises(CoreStorageUnavailable):
                archive.CoreBackupManifest.from_bytes(json.dumps(payload).encode())

    def test_large_object_index_and_deletion_exclusions_survive_retained_readback(self):
        self.settle()
        directory = self.root / "archive"
        directory.mkdir(mode=0o700)
        manifest = self.manifest(directory)
        excluded = tuple(f"00000000-0000-0000-0000-{n:012d}" for n in range(10_000))
        objects = ObjectArchiveManifest(("a" * 64,) * 1_000, 100_000, 1, 1, excluded)
        tables = tuple((f"dr_{n:052d}", 2**63 - 1) for n in range(512))
        expanded = replace(
            manifest,
            objects=objects,
            fingerprint=replace(manifest.fingerprint, table_counts=tables),
            retention=archive.RetentionArchiveIndex(8 * 1024**2, "c" * 64, ("b" * 64,) * 140),
            # Only the digest and size of the separate boot file occupy the manifest.
            configuration=ConfigurationArchive("d" * 64, 65_536),
            tool_version="v" * 128,
        )
        self.assertLessEqual(len(expanded.to_bytes()), 512 * 1024)

        # All counts still fit, but longer table names can exhaust the shared byte budget.
        longer = tuple((name.ljust(128, "_"), count) for name, count in tables)
        oversized = replace(
            expanded, fingerprint=replace(expanded.fingerprint, table_counts=longer)
        )
        with self.assertRaises(BackupCapacityExceeded):
            archive.publish_manifest(directory, oversized)
        self.assertFalse((directory / "manifest.json").exists())

        archive.publish_manifest(directory, expanded)
        with self.assertRaises(CoreStorageUnavailable):
            archive.CoreBackupManifest.from_bytes(expanded.to_bytes().ljust(512 * 1024 + 1))
        with (
            personal_storage_maintenance(self.home) as custody,
            history.exclusive_history(self.home, custody=custody, binding=self.binding) as lease,
        ):
            lease.retain_backup(expanded.receipt())
            self.assertEqual(archive.read_retained_manifest(directory, lease), expanded)
        with self.assertRaises(CoreStorageUnavailable):
            replace(
                objects, reference_count=100_001, page_digests=objects.page_digests + ("f" * 64,)
            )
        with self.assertRaises(CoreStorageUnavailable):
            replace(
                objects, excluded_resources=excluded + ("ffffffff-ffff-ffff-ffff-ffffffffffff",)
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
