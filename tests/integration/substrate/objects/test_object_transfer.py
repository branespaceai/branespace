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
