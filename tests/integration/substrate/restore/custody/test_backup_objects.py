import hashlib
import struct
import tempfile
import tracemalloc
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from branespace.app.runtime.storage import backup_objects as objects
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


class BackupObjectsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.home, self.target = (
            ensure_home(self.root / "source"),
            ensure_home(self.root / "target"),
        )
        self.archive = self.root / "backup"
        self.archive.mkdir(mode=0o700)
        self.source = LocalObjectStore(root=self.home / "objects")
        self.destination = LocalObjectStore(root=self.target / "objects")
        self.a, self.b = str(uuid4()), str(uuid4())
        self.private = self.source.put(b"private deleted text").object_id
        self.shared = self.source.put(b"shared content address").object_id
        self.roster = tuple(
            sorted(
                (
                    (self.a, self.private.value),
                    (self.a, self.shared.value),
                    (self.b, self.shared.value),
                )
            )
        )

    def test_archive_past_page_one_hundred_verifies_every_reference(self):
        roster = tuple(
            (f"00000000-0000-0000-0000-{n:012d}", self.shared.value) for n in range(10_001)
        )
        manifest = objects.capture_objects(self.home, self.archive, roster)
        self.assertEqual(len(manifest.page_digests), 101)
        self.assertEqual(objects.inspect_object_roster(self.archive, manifest), roster)
        self.assertEqual(
            objects.verify_objects(self.archive, manifest), (1, len(b"shared content address"))
        )

        def assert_rejected():
            with self.assertRaises(CoreStorageUnavailable):
                objects.verify_objects(self.archive, manifest)
            with self.assertRaises(CoreStorageUnavailable):
                objects.restore_objects(self.target, self.archive, manifest, excluded_resources=())
            self.assertFalse(self.destination.exists(self.shared))

        page = self.archive / "objects-000100.json"
        original = page.read_bytes()
        with self.subTest("corrupt_tail"):
            page.write_bytes(b"[]")
            assert_rejected()
        with self.subTest("missing_tail"):
            page.unlink()
            assert_rejected()
        with self.subTest("truncated_zip"):
            page.write_bytes(original)
            page.chmod(0o600)
            self.assertEqual(objects.inspect_object_roster(self.archive, manifest), roster)
            path = self.archive / "objects.zip"
            with path.open("r+b") as stream:
                stream.truncate(path.stat().st_size - 1)
            assert_rejected()

    def test_known_deletion_excludes_only_sole_reference_body_and_preserves_newer_objects(self):
        manifest = objects.capture_objects(self.home, self.archive, self.roster)
        newer = self.destination.put(b"newer retained local content").object_id
        result = objects.restore_objects(
            self.target, self.archive, manifest, excluded_resources=(self.a,)
        )
        self.assertEqual(result, (1, len(b"shared content address")))
        self.assertFalse(self.destination.exists(self.private))
        self.assertEqual(self.destination.get(self.shared), b"shared content address")
        self.assertEqual(self.destination.get(newer), b"newer retained local content")
        self.assertEqual(objects.inspect_object_roster(self.archive, manifest), self.roster)

    def test_lost_content_put_ack_reconciles_idempotently_without_overwrite_or_deletion(self):
        manifest = objects.capture_objects(self.home, self.archive, self.roster)
        restore = LocalObjectStore.import_from
        failed = False

        def fail_after_publication(owner, object_id, source, *, size_bytes):
            nonlocal failed
            value = restore(owner, object_id, source, size_bytes=size_bytes)
            if owner._root == self.target / "objects" and not failed:
                failed = True
                raise OSError("injected content acknowledgement loss")
            return value

        with (
            patch.object(LocalObjectStore, "import_from", fail_after_publication),
            self.assertRaises(OSError),
        ):
            objects.restore_objects(self.target, self.archive, manifest, excluded_resources=())
        self.assertEqual(
            objects.restore_objects(self.target, self.archive, manifest, excluded_resources=()),
            (manifest.object_count, manifest.total_bytes),
        )
        self.assertEqual(self.destination.get(self.private), b"private deleted text")

    def test_roster_tamper_and_corrupt_body_deny_before_complete_observation(self):
        manifest = objects.capture_objects(self.home, self.archive, self.roster)
        page = self.archive / "objects-000000.json"
        original = page.read_bytes()
        page.write_bytes(original + b" ")
        with self.assertRaises(CoreStorageUnavailable):
            objects.restore_objects(self.target, self.archive, manifest, excluded_resources=())
        self.assertFalse(self.destination.exists(self.shared))
        page.write_bytes(original)
        with ZipFile(self.archive / "objects.zip") as archive:
            offset = archive.getinfo(self.shared.value).header_offset
        with (self.archive / "objects.zip").open("r+b") as stream:
            stream.seek(offset + 26)
            name_size, extra_size = struct.unpack("<HH", stream.read(4))
            stream.seek(offset + 30 + name_size + extra_size)
            stream.write(b"corrupt")
        with self.assertRaises(CoreStorageUnavailable):
            objects.restore_objects(self.target, self.archive, manifest, excluded_resources=())

    def test_copy_failure_has_no_success_manifest_and_old_exclusions_cannot_be_dropped(self):
        with (
            patch.object(LocalObjectStore, "export_to", side_effect=OSError("injected disk full")),
            self.assertRaises(OSError),
        ):
            objects.capture_objects(self.home, self.archive, self.roster)
        self.assertFalse((self.archive / "objects-000000.json").exists())
        self.assertFalse((self.archive / "objects.zip").exists())
        manifest = objects.capture_objects(
            self.home, self.archive, self.roster, excluded_resources=(self.a,)
        )
        self.assertEqual(manifest.object_count, 1)
        with self.assertRaises(CoreStorageUnavailable):
            objects.restore_objects(self.target, self.archive, manifest, excluded_resources=())
        self.assertFalse(self.destination.exists(self.shared))

    def test_symlinked_or_nonprivate_archive_is_refused(self):
        self.archive.chmod(0o755)
        with self.assertRaises(CoreStorageUnavailable):
            objects.capture_objects(self.home, self.archive, self.roster)
        self.archive.chmod(0o700)
        link = self.root / "linked-backup"
        link.symlink_to(self.archive, target_is_directory=True)
        with self.assertRaises(CoreStorageUnavailable):
            objects.capture_objects(self.home, link, self.roster)

    def test_one_gibibyte_round_trip_uses_zip64_and_bounded_memory(self):
        chunk = bytes(1024 * 1024)
        digest = hashlib.sha256()
        for _ in range(1024):
            digest.update(chunk)
        object_id = ObjectId(digest.hexdigest())
        size = 1024**3
        source = self.home / "objects" / "sha256" / object_id.value[:2] / object_id.value
        source.parent.mkdir(mode=0o700, exist_ok=True)
        with source.open("xb") as stream:
            stream.truncate(size)
        source.chmod(0o600)
        roster = ((str(uuid4()), object_id.value),)
        tracemalloc.start()
        try:
            with (
                patch.object(
                    LocalObjectStore, "get", side_effect=AssertionError("whole-file read")
                ),
                patch.object(
                    LocalObjectStore, "get_bounded", side_effect=AssertionError("whole-file read")
                ),
                patch.object(
                    LocalObjectStore, "put", side_effect=AssertionError("whole-file write")
                ),
                patch.object(
                    LocalObjectStore, "inspect", side_effect=AssertionError("whole-file read")
                ),
            ):
                manifest = objects.capture_objects(self.home, self.archive, roster)
                self.assertEqual(manifest.total_bytes, size)
                self.assertEqual(objects.verify_objects(self.archive, manifest), (1, size))
                self.assertEqual(
                    objects.restore_objects(
                        self.target, self.archive, manifest, excluded_resources=()
                    ),
                    (1, size),
                )
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 16 * 1024**2)
        with ZipFile(self.archive / "objects.zip") as archive:
            self.assertEqual(archive.namelist(), [object_id.value])
            member = archive.getinfo(object_id.value)
            self.assertEqual(member.file_size, size)
            self.assertEqual(member.extract_version, 45)
        restored = self.target / "objects" / "sha256" / object_id.value[:2] / object_id.value
        with restored.open("rb") as stream:
            self.assertEqual(hashlib.file_digest(stream, "sha256").hexdigest(), object_id.value)

    def test_extra_zip_path_is_refused_without_extracting_any_member(self):
        manifest = objects.capture_objects(self.home, self.archive, self.roster)
        with ZipFile(self.archive / "objects.zip", "a") as archive:
            archive.writestr("../escaped", b"untrusted")
        with self.assertRaises(CoreStorageUnavailable):
            objects.restore_objects(self.target, self.archive, manifest, excluded_resources=())
        self.assertFalse((self.root / "escaped").exists())
        self.assertFalse(self.destination.exists(self.shared))

    def test_duplicate_zip_member_and_changed_total_are_refused(self):
        import warnings
        from dataclasses import replace

        manifest = objects.capture_objects(self.home, self.archive, self.roster)
        with self.assertRaises(CoreStorageUnavailable):
            objects.restore_objects(
                self.target,
                self.archive,
                replace(manifest, total_bytes=manifest.total_bytes + 1),
                excluded_resources=(),
            )
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with ZipFile(self.archive / "objects.zip", "a") as archive:
                archive.writestr(self.shared.value, b"duplicate")
        with self.assertRaises(CoreStorageUnavailable):
            objects.restore_objects(self.target, self.archive, manifest, excluded_resources=())
        self.assertFalse(self.destination.exists(self.shared))

    def test_zip_symlink_is_refused_and_existing_archive_is_never_replaced(self):
        manifest = objects.capture_objects(self.home, self.archive, self.roster)
        zipped = self.archive / "objects.zip"
        before = zipped.read_bytes()
        with self.assertRaises(FileExistsError):
            objects.capture_objects(self.home, self.archive, self.roster)
        self.assertEqual(zipped.read_bytes(), before)
        original = self.root / "original.zip"
        zipped.rename(original)
        zipped.symlink_to(original)
        with self.assertRaises(OSError):
            objects.restore_objects(self.target, self.archive, manifest, excluded_resources=())
        self.assertEqual(original.read_bytes(), before)

    def test_empty_roster_produces_ordinary_empty_zip_and_restores(self):
        manifest = objects.capture_objects(self.home, self.archive, ())
        with ZipFile(self.archive / "objects.zip") as archive:
            self.assertEqual(archive.namelist(), [])
        self.assertEqual(
            objects.restore_objects(self.target, self.archive, manifest, excluded_resources=()),
            (0, 0),
        )

    def test_verification_writes_nothing_and_rejects_content_with_recomputed_zip_crc(self):
        manifest = objects.capture_objects(self.home, self.archive, self.roster)
        with patch.object(
            LocalObjectStore, "import_from", side_effect=AssertionError("verification writes")
        ):
            self.assertEqual(
                objects.verify_objects(self.archive, manifest),
                (manifest.object_count, manifest.total_bytes),
            )
        self.assertFalse(self.destination.exists(self.shared))
        with ZipFile(self.archive / "objects.zip") as archive:
            members = [(member, archive.read(member)) for member in archive.infolist()]
        with ZipFile(self.archive / "objects.zip", "w") as archive:
            for member, content in members:
                altered = b"x" * len(content) if member.filename == self.shared.value else content
                archive.writestr(member, altered)
        with self.assertRaises(CoreStorageUnavailable):
            objects.verify_objects(self.archive, manifest)
