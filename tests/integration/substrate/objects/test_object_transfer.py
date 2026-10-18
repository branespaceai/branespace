"""Streaming backup members retain the existing local object's integrity rules."""

import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.bootstrap.adapters.object_store.local import transfer
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError


class ObjectTransferTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.source = LocalObjectStore(root=self.root / "source")
        self.target = LocalObjectStore(root=self.root / "target")
        self.source._root.mkdir(mode=0o700)
        self.target._root.mkdir(mode=0o700)
        self.content = b"exact binary\x00\xff" * 180_000
        self.object_id = self.source.put(self.content).object_id

    def path(self, owner, object_id=None):
        value = (object_id or self.object_id).value
        return owner._root / "sha256" / value[:2] / value

    def restore(self, content=None, *, size=None):
        content = self.content if content is None else content
        return self.target.import_from(
            self.object_id,
            io.BytesIO(content),
            size_bytes=len(self.content) if size is None else size,
        )

    def test_streamed_round_trip_and_duplicate_preserve_inode(self):
        output = io.BytesIO()
        self.assertEqual(
            self.source.export_to(self.object_id, output).size_bytes, len(self.content)
        )
        self.assertEqual(output.getvalue(), self.content)
        self.restore(output.getvalue())
        inode = self.path(self.target).stat().st_ino
        self.restore()
        self.assertEqual(self.path(self.target).stat().st_ino, inode)
        self.assertEqual(self.target.get(self.object_id), self.content)
        self.assertEqual(list(self.target._root.rglob(".tmp-*")), [])

    def test_empty_object_round_trip(self):
        empty = self.source.put(b"").object_id
        output = io.BytesIO()
        self.assertEqual(self.source.export_to(empty, output).size_bytes, 0)
        self.target.import_from(empty, io.BytesIO(b""), size_bytes=0)
        self.assertEqual(self.target.get(empty), b"")

    def test_bad_source_hash_and_short_archive_write_fail(self):
        path = self.path(self.source)
        with path.open("r+b") as stream:
            stream.write(b"corrupt")
        with self.assertRaises(ObjectStoreIntegrityError):
            self.source.export_to(self.object_id, io.BytesIO())

        class ShortWriter:
            def write(self, chunk):
                return len(chunk) - 1

        with self.assertRaises(OSError):
            self.source.export_to(self.object_id, ShortWriter())

    def test_source_growth_and_name_replacement_during_export_fail(self):
        path = self.path(self.source)

        class ChangingWriter(io.BytesIO):
            def __init__(self, change):
                super().__init__()
                self.change = change

            def write(self, chunk):
                if self.change is not None:
                    change, self.change = self.change, None
                    change()
                return super().write(chunk)

        def grow():
            with path.open("ab") as stream:
                stream.write(b"extra")

        with self.assertRaises(ObjectStoreIntegrityError):
            self.source.export_to(self.object_id, ChangingWriter(grow))
        path.write_bytes(self.content)

        def replace():
            path.rename(path.with_suffix(".previous"))
            path.write_bytes(self.content)

        with self.assertRaises(ObjectStoreIntegrityError):
            self.source.export_to(self.object_id, ChangingWriter(replace))

    def test_corrupt_truncated_or_overlong_archive_cannot_publish(self):
        for content in (self.content[:-1], self.content + b"x", b"x" * len(self.content)):
            with self.subTest(size=len(content)), self.assertRaises(ObjectStoreIntegrityError):
                self.restore(content)
            self.assertFalse(self.target.exists(self.object_id))
            self.assertEqual(list(self.target._root.rglob(".tmp-*")), [])

    def test_failed_write_cleans_private_temporary_and_allows_fresh_attempt(self):
        write = transfer._write_all

        def fail_after_partial(descriptor, chunk):
            write(descriptor, chunk[:1])
            raise OSError("injected disk full")

        with patch.object(transfer, "_write_all", fail_after_partial), self.assertRaises(OSError):
            self.restore()
        self.assertFalse(self.target.exists(self.object_id))
        self.assertEqual(list(self.target._root.rglob(".tmp-*")), [])
        self.restore()
        self.assertEqual(self.target.get(self.object_id), self.content)

    def test_existing_corrupt_target_is_preserved_and_good_target_cannot_hide_bad_archive(self):
        self.restore()
        with self.assertRaises(ObjectStoreIntegrityError):
            self.restore(b"bad backup")
        self.assertEqual(self.target.get(self.object_id), self.content)
        self.path(self.target).write_bytes(b"existing corruption")
        with self.assertRaises(ObjectStoreIntegrityError):
            self.restore()
        self.assertEqual(self.path(self.target).read_bytes(), b"existing corruption")

    def test_concurrent_identical_publication_is_verified_without_replacement(self):
        link = os.link
        winner = []

        def publish_first(*args, **kwargs):
            self.target.put(self.content)
            winner.append(self.path(self.target).stat().st_ino)
            return link(*args, **kwargs)

        with patch.object(transfer.os, "link", publish_first):
            self.restore()
        self.assertEqual(self.path(self.target).stat().st_ino, winner[0])
        self.assertEqual(self.target.get(self.object_id), self.content)
        self.assertEqual(list(self.target._root.rglob(".tmp-*")), [])

    def test_source_links_and_target_symlink_are_refused(self):
        source = self.path(self.source)
        linked = self.root / "linked-source"
        os.link(source, linked)
        with self.assertRaises(ObjectStoreIntegrityError):
            self.source.export_to(self.object_id, io.BytesIO())
        linked.unlink()
        source.rename(linked)
        source.symlink_to(linked)
        with self.assertRaises(ObjectStoreIntegrityError):
            self.source.export_to(self.object_id, io.BytesIO())

        self.target.put(self.content)
        target = self.path(self.target)
        outside = self.root / "outside"
        outside.write_bytes(b"preserve")
        target.unlink()
        target.symlink_to(outside)
        with self.assertRaises(ObjectStoreIntegrityError):
            self.restore()
        self.assertEqual(outside.read_bytes(), b"preserve")

    def test_bad_declared_size_is_refused(self):
        for size in (-1, True, None):
            with self.subTest(size=size), self.assertRaises(TypeError):
                self.target.import_from(self.object_id, io.BytesIO(self.content), size_bytes=size)
        with self.assertRaises(ObjectStoreIntegrityError):
            self.restore(size=len(self.content) - 1)
        self.assertFalse(self.target.exists(self.object_id))
