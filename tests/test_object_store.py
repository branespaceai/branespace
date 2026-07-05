from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.objects import (
    ObjectId,
    ObjectIdValidationError,
    ObjectNotFoundError,
    ObjectValidationError,
    StoredObject,
)


class ObjectIdTests(unittest.TestCase):
    def test_object_id_is_sha256_of_content(self) -> None:
        content = b"brane content"

        object_id = ObjectId.from_bytes(content)

        self.assertEqual(object_id.value, hashlib.sha256(content).hexdigest())
        self.assertEqual(str(object_id), hashlib.sha256(content).hexdigest())

    def test_object_id_rejects_invalid_digest_values(self) -> None:
        invalid_values = (
            "",
            "abc",
            "g" * 64,
            hashlib.sha256(b"content").hexdigest().upper(),
            f" {hashlib.sha256(b'content').hexdigest()}",
        )

        for value in invalid_values:
            with self.subTest(value=value), self.assertRaises(ObjectIdValidationError):
                ObjectId(value)

    def test_stored_object_validates_object_id_and_size(self) -> None:
        object_id = ObjectId.from_bytes(b"content")

        with self.assertRaises(ObjectValidationError):
            StoredObject(
                object_id="not an object id",  # type: ignore[arg-type]
                size_bytes=1,
            )

        with self.assertRaises(ObjectValidationError):
            StoredObject(object_id=object_id, size_bytes=True)  # type: ignore[arg-type]

        with self.assertRaises(ObjectValidationError):
            StoredObject(object_id=object_id, size_bytes=-1)


class LocalObjectStoreTests(unittest.TestCase):
    def test_put_stores_content_addressed_object_and_get_reads_exact_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = LocalObjectStore(root=Path(tmpdir))
            content = b"exact bytes\x00\x01"

            stored_object = store.put(content)

            self.assertEqual(stored_object.object_id, ObjectId.from_bytes(content))
            self.assertEqual(stored_object.size_bytes, len(content))
            self.assertTrue(store.exists(stored_object.object_id))
            self.assertEqual(store.get(stored_object.object_id), content)

    def test_put_with_status_reports_creation_ownership(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            store = LocalObjectStore(root=root)
            content = b"owned bytes"

            first = store.put_with_status(content)
            second = store.put_with_status(content)

            self.assertTrue(first.created)
            self.assertFalse(second.created)
            self.assertEqual(second.stored_object, first.stored_object)
            self.assertEqual(count_files(root), 1)

    def test_put_with_status_reports_existing_when_object_appears_during_create(
        self,
    ) -> None:
        content = b"race bytes"
        object_id = ObjectId.from_bytes(content)
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            store = LocalObjectStore(root=root)

            def create_destination_then_fail(_source: object, destination: object) -> None:
                Path(destination).write_bytes(content)
                raise FileExistsError

            with patch(
                "branespace.bootstrap.adapters.object_store.local.store.os.link",
                side_effect=create_destination_then_fail,
            ):
                result = store.put_with_status(content)

            self.assertFalse(result.created)
            self.assertEqual(result.stored_object.object_id, object_id)
            self.assertEqual(store.get(object_id), content)
            self.assertEqual(count_files(root), 1)

    def test_duplicate_put_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            store = LocalObjectStore(root=root)
            content = b"same bytes"

            first = store.put(content)
            second = store.put(content)

            self.assertEqual(second, first)
            self.assertEqual(count_files(root), 1)

    def test_different_bytes_produce_different_object_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = LocalObjectStore(root=Path(tmpdir))

            first = store.put(b"first")
            second = store.put(b"second")

            self.assertNotEqual(second.object_id, first.object_id)

    def test_missing_object_fails_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = LocalObjectStore(root=Path(tmpdir))
            missing_object_id = ObjectId.from_bytes(b"missing")

            with self.assertRaises(ObjectNotFoundError):
                store.get(missing_object_id)

    def test_inspect_returns_metadata_without_returning_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = LocalObjectStore(root=Path(tmpdir))
            content = b"inspectable bytes"
            stored_object = store.put(content)

            inspected_object = store.inspect(stored_object.object_id)

            self.assertEqual(inspected_object, stored_object)

    def test_inspect_missing_object_fails_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = LocalObjectStore(root=Path(tmpdir))
            missing_object_id = ObjectId.from_bytes(b"missing metadata")

            with self.assertRaises(ObjectNotFoundError):
                store.inspect(missing_object_id)

    def test_delete_if_exists_removes_object_and_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = LocalObjectStore(root=Path(tmpdir))
            stored_object = store.put(b"temporary bytes")

            self.assertTrue(store.delete_if_exists(stored_object.object_id))

            self.assertFalse(store.exists(stored_object.object_id))
            with self.assertRaises(ObjectNotFoundError):
                store.get(stored_object.object_id)
            self.assertFalse(store.delete_if_exists(stored_object.object_id))


def count_files(path: Path) -> int:
    return sum(1 for item in path.rglob("*") if item.is_file())


if __name__ == "__main__":
    unittest.main()
