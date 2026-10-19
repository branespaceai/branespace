"""Native physical-object backup/restore through the ordinary selected file adapter."""

import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.backup_objects import (
    capture_objects,
    restore_objects,
    verify_objects,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.windows.custody import ensure_private_home
from branespace.bootstrap.windows.files import WindowsBootstrapApi
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
)


class ChunkedInput(io.BytesIO):
    def read(self, size=-1):
        if not 0 <= size <= 1024 * 1024:
            raise AssertionError("Object transfer attempted an unbounded read.")
        return super().read(size)


@unittest.skipUnless(os.name == "nt", "requires native Windows NTFS custody")
class WindowsObjectTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.home = ensure_home(self.root / "home")
        self.target_home = ensure_home(self.root / "target-home")
        self.source = LocalObjectStore(root=self.home / "objects")
        self.target = LocalObjectStore(root=self.target_home / "objects")

    def location(self, store, identity):
        return store._root / "sha256" / identity.value[:2] / identity.value

    def test_first_object_creates_private_missing_root(self):
        store = LocalObjectStore(root=self.root / "new-root")
        stored = store.put(b"first physical file")
        self.assertEqual(store.get(stored.object_id), b"first physical file")

    def test_large_physical_file_archive_round_trip_preserves_newer_objects(self):
        content = bytes(range(256)) * 32768
        identity = ObjectId.from_bytes(content)
        self.source.import_from(identity, ChunkedInput(content), size_bytes=len(content))
        other = self.target.put(b"created after backup")
        archive = self.root / "archive"
        ensure_private_home(archive, ())
        roster = ((str(uuid4()), identity.value),)
        manifest = capture_objects(self.home, archive, roster)
        self.assertEqual(manifest.total_bytes, len(content))
        self.assertEqual(verify_objects(archive, manifest), (1, len(content)))
        restore_objects(self.target_home, archive, manifest, excluded_resources=())
        self.assertEqual(self.target.get(identity), content)
        self.assertEqual(self.target.get(other.object_id), b"created after backup")
        original = self.location(self.target, identity).stat().st_ino
        restore_objects(self.target_home, archive, manifest, excluded_resources=())
        self.assertEqual(self.location(self.target, identity).stat().st_ino, original)

    def test_empty_bounded_inspection_and_explicit_deletion(self):
        for content in (b"", b"physical object"):
            stored = self.source.put(content)
            identity = stored.object_id
            self.assertTrue(self.source.exists(identity))
            self.assertEqual(self.source.inspect_metadata(identity), stored)
            self.assertEqual(self.source.inspect(identity), stored)
            self.assertEqual(self.source.get_bounded(identity, max_bytes=len(content)), content)
            if content:
                self.assertIsNone(self.source.get_bounded(identity, max_bytes=len(content) - 1))
            self.assertTrue(self.source.delete(identity))
            self.assertFalse(self.source.delete(identity))
            self.assertFalse(self.source.exists(identity))
            with self.assertRaises(ObjectNotFoundError):
                self.source.get(identity)

    def test_invalid_or_incomplete_import_does_not_publish_or_leave_temporary(self):
        content = b"expected" * 1000
        identity = ObjectId.from_bytes(content)
        for invalid in (b"bad", content[:-1], content + b"extra"):
            with self.assertRaises(ObjectStoreIntegrityError):
                self.target.import_from(identity, ChunkedInput(invalid), size_bytes=len(content))
            self.assertFalse(self.target.exists(identity))
            self.assertEqual(list(self.location(self.target, identity).parent.iterdir()), [])
        for size in (-1, True, 1.5):
            with self.assertRaises(TypeError):
                self.target.import_from(identity, ChunkedInput(content), size_bytes=size)

    def test_bad_existing_object_is_preserved_and_good_object_does_not_hide_bad_source(self):
        content = b"existing content"
        stored = self.target.put(content)
        target = self.location(self.target, stored.object_id)
        with self.assertRaises(ObjectStoreIntegrityError):
            self.target.import_from(stored.object_id, ChunkedInput(b"bad"), size_bytes=len(content))
        self.assertEqual(target.read_bytes(), content)
        target.write_bytes(b"different bytes!")
        with self.assertRaises(ObjectStoreIntegrityError):
            self.target.import_from(
                stored.object_id, ChunkedInput(content), size_bytes=len(content)
            )
        self.assertEqual(target.read_bytes(), b"different bytes!")

    def test_concurrent_same_object_publication_preserves_the_first_file(self):
        content = b"same physical content"
        identity = ObjectId.from_bytes(content)
        original = WindowsBootstrapApi.publish
        published = []

        def publish(api, handle, parent, name, *, replace=True):
            with patch.object(WindowsBootstrapApi, "publish", original):
                self.target.import_from(identity, ChunkedInput(content), size_bytes=len(content))
            published.append(self.location(self.target, identity).stat().st_ino)
            return original(api, handle, parent, name, replace=replace)

        with patch.object(WindowsBootstrapApi, "publish", publish):
            self.target.import_from(identity, ChunkedInput(content), size_bytes=len(content))
        self.assertEqual(published, [self.location(self.target, identity).stat().st_ino])
        self.assertEqual(self.target.get(identity), content)
        self.assertEqual(
            [p.name for p in self.location(self.target, identity).parent.iterdir()],
            [identity.value],
        )

    def test_lost_publication_ack_preserves_exact_object_for_idempotent_readback(self):
        content = b"publication happened"
        identity = ObjectId.from_bytes(content)
        original = WindowsBootstrapApi.publish

        def lost_ack(*args, **kwargs):
            self.assertTrue(original(*args, **kwargs))
            raise OSError("injected lost acknowledgement")

        with patch.object(WindowsBootstrapApi, "publish", lost_ack), self.assertRaises(OSError):
            self.target.import_from(identity, ChunkedInput(content), size_bytes=len(content))
        target = self.location(self.target, identity)
        original_inode = target.stat().st_ino
        self.target.import_from(identity, ChunkedInput(content), size_bytes=len(content))
        self.assertEqual(target.stat().st_ino, original_inode)
        self.assertEqual(target.read_bytes(), content)

    def test_linked_files_alternate_streams_and_short_archive_writes_are_rejected(self):
        content = b"owned file"
        stored = self.source.put(content)
        target = self.location(self.source, stored.object_id)
        alias = target.parent / "alias"
        os.link(target, alias)
        with self.assertRaises(ObjectStoreIntegrityError):
            self.source.get(stored.object_id)
        alias.unlink()

        class ShortOutput:
            def write(self, content):
                return len(content) - 1

        with self.assertRaises(OSError):
            self.source.export_to(stored.object_id, ShortOutput())
        Path(str(target) + ":hidden").write_bytes(b"not admitted")
        with self.assertRaises(ObjectStoreIntegrityError):
            self.source.inspect(stored.object_id)
