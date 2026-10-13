import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage import backup_objects as objects
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import ensure_home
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
        put = LocalObjectStore.put
        failed = False

        def fail_after_publication(owner, content):
            nonlocal failed
            value = put(owner, content)
            if owner._root == self.target / "objects" and not failed:
                failed = True
                raise OSError("injected content acknowledgement loss")
            return value

        with (
            patch.object(LocalObjectStore, "put", fail_after_publication),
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
        body = self.archive / "objects" / "sha256" / self.shared.value[:2] / self.shared.value
        body.write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            objects.restore_objects(self.target, self.archive, manifest, excluded_resources=())

    def test_size_failure_has_no_success_manifest_and_old_exclusions_cannot_be_dropped(self):
        with (
            patch.object(objects, "MAX_OBJECT_BYTES", 2),
            self.assertRaises(CoreStorageUnavailable),
        ):
            objects.capture_objects(self.home, self.archive, self.roster)
        self.assertFalse((self.archive / "objects-000000.json").exists())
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
