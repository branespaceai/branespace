from __future__ import annotations

import errno
import hashlib
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.bootstrap.adapters.object_store.local import store as object_store_module
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.runtime.initialization import SQLiteCoreStorageBootstrap
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectIdValidationError,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
    ObjectValidationError,
    StoredObject,
)
from branespace.kernel.domain.substrate.storage import CoreStoreIdentity
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED, OracleFixture
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED
from tests.support.substrate.structured_content import StructuredContentContract

STORE_MODULE = "branespace.bootstrap.adapters.object_store.local.store"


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

    def test_duplicate_put_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            store = LocalObjectStore(root=root)
            content = b"same bytes"

            first = store.put(content)
            second = store.put(content)

            self.assertEqual(second, first)
            self.assertEqual(count_files(root), 1)

    def test_delete_removes_one_exact_object_and_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = LocalObjectStore(root=Path(tmpdir))
            stored = store.put(b"content to let go")

            self.assertTrue(store.delete(stored.object_id))
            self.assertFalse(store.exists(stored.object_id))
            self.assertFalse(store.delete(stored.object_id))

    @unittest.skipUnless(os.name == "posix", "directory fsync requires a POSIX host")
    def test_first_object_persists_new_ancestors_before_file_publication(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            store = LocalObjectStore(root=root)
            content = b"durable bytes"
            digest = ObjectId.from_bytes(content).value
            events: list[str] = []
            real_replace = os.replace

            def record_file_fsync(_descriptor: int) -> None:
                events.append("file fsync")

            def record_directory_fsync(descriptor: int) -> None:
                events.append(
                    "directory fsync:"
                    + directory_label(
                        descriptor,
                        root=root,
                        digest_prefix=digest[:2],
                    )
                )

            def record_replace(
                source: str,
                target: str,
                *,
                src_dir_fd: int,
                dst_dir_fd: int,
            ) -> None:
                events.append("replace")
                real_replace(
                    source,
                    target,
                    src_dir_fd=src_dir_fd,
                    dst_dir_fd=dst_dir_fd,
                )

            with (
                patch(f"{STORE_MODULE}.os.fsync", side_effect=record_file_fsync),
                patch(
                    f"{STORE_MODULE}._fsync_directory_descriptor",
                    side_effect=record_directory_fsync,
                ),
                patch(f"{STORE_MODULE}.os.replace", side_effect=record_replace),
            ):
                stored_object = store.put(content)

            self.assertEqual(
                events,
                [
                    "directory fsync:.",
                    "directory fsync:sha256",
                    "file fsync",
                    "replace",
                    f"directory fsync:sha256/{digest[:2]}",
                ],
            )
            self.assertEqual(store.get(stored_object.object_id), content)

    @unittest.skipUnless(os.name == "posix", "directory fsync requires a POSIX host")
    def test_existing_prefix_reacknowledges_ancestors_and_new_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            store = LocalObjectStore(root=root)
            store.put(b"same-prefix-15")
            content = b"same-prefix-32"
            digest = ObjectId.from_bytes(content).value
            events: list[str] = []
            real_replace = os.replace

            def record_file_fsync(_descriptor: int) -> None:
                events.append("file fsync")

            def record_directory_fsync(descriptor: int) -> None:
                events.append(
                    "directory fsync:"
                    + directory_label(
                        descriptor,
                        root=root,
                        digest_prefix=digest[:2],
                    )
                )

            def record_replace(
                source: str,
                target: str,
                *,
                src_dir_fd: int,
                dst_dir_fd: int,
            ) -> None:
                events.append("replace")
                real_replace(
                    source,
                    target,
                    src_dir_fd=src_dir_fd,
                    dst_dir_fd=dst_dir_fd,
                )

            with (
                patch(f"{STORE_MODULE}.os.fsync", side_effect=record_file_fsync),
                patch(
                    f"{STORE_MODULE}._fsync_directory_descriptor",
                    side_effect=record_directory_fsync,
                ),
                patch(f"{STORE_MODULE}.os.replace", side_effect=record_replace),
            ):
                stored_object = store.put(content)

            self.assertEqual(
                events,
                [
                    "directory fsync:.",
                    "directory fsync:sha256",
                    "file fsync",
                    "replace",
                    f"directory fsync:sha256/{digest[:2]}",
                ],
            )
            self.assertEqual(digest[:2], ObjectId.from_bytes(b"same-prefix-15").value[:2])
            self.assertEqual(store.get(stored_object.object_id), b"same-prefix-32")

    @unittest.skipUnless(os.name == "posix", "directory fsync requires a POSIX host")
    def test_unsupported_directory_fsync_does_not_reject_published_object(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            content = b"portable durable bytes"
            prepare_object_directory(root, content)
            store = LocalObjectStore(root=root)
            real_fsync = os.fsync

            def reject_directory_fsync(descriptor: int) -> None:
                if stat_is_directory(descriptor):
                    raise OSError(errno.EINVAL, "directory fsync unsupported")
                real_fsync(descriptor)

            with patch(
                f"{STORE_MODULE}.os.fsync",
                side_effect=reject_directory_fsync,
            ):
                stored_object = store.put(content)

            self.assertEqual(store.get(stored_object.object_id), content)

    @unittest.skipUnless(os.name == "posix", "directory fsync requires a POSIX host")
    def test_directory_io_failure_is_reported_and_retry_observes_published_object(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            content = b"publication with uncertain directory durability"
            prepare_object_directory(root, content)
            store = LocalObjectStore(root=root)

            with (
                patch(
                    f"{STORE_MODULE}._fsync_directory_descriptor",
                    side_effect=(
                        None,
                        None,
                        OSError(errno.EIO, "directory I/O failure"),
                    ),
                ),
                self.assertRaises(OSError),
            ):
                store.put(content)

            retry_events: list[str] = []
            digest = ObjectId.from_bytes(content).value

            def record_retry_file_fsync(_descriptor: int) -> None:
                retry_events.append("file fsync")

            def record_retry_directory_fsync(descriptor: int) -> None:
                retry_events.append(
                    "directory fsync:"
                    + directory_label(
                        descriptor,
                        root=root,
                        digest_prefix=digest[:2],
                    )
                )

            with (
                patch(
                    f"{STORE_MODULE}.os.fsync",
                    side_effect=record_retry_file_fsync,
                ),
                patch(
                    f"{STORE_MODULE}._fsync_directory_descriptor",
                    side_effect=record_retry_directory_fsync,
                ),
            ):
                retried = store.put(content)

            self.assertEqual(retried.object_id, ObjectId.from_bytes(content))
            self.assertEqual(
                retry_events,
                [
                    "directory fsync:.",
                    "directory fsync:sha256",
                    "file fsync",
                    f"directory fsync:sha256/{digest[:2]}",
                ],
            )
            self.assertEqual(store.get(retried.object_id), content)

    @unittest.skipUnless(os.name == "posix", "directory fsync requires a POSIX host")
    def test_directory_fsync_error_without_errno_is_not_misclassified(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            content = b"published but durability acknowledgement unavailable"
            prepare_object_directory(root, content)
            store = LocalObjectStore(root=root)

            with (
                patch(
                    f"{STORE_MODULE}._fsync_directory_descriptor",
                    side_effect=(None, None, OSError("directory fsync failed")),
                ),
                self.assertRaisesRegex(OSError, "directory fsync failed"),
            ):
                store.put(content)

    def test_file_fsync_failure_removes_unpublished_temporary_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            content = b"not published"
            prepare_object_directory(root, content)
            store = LocalObjectStore(root=root)

            with (
                patch(f"{STORE_MODULE}._fsync_directory_descriptor"),
                patch(
                    f"{STORE_MODULE}.os.fsync",
                    side_effect=OSError(errno.ENOSPC, "disk full"),
                ),
                self.assertRaises(OSError),
            ):
                store.put(content)

            self.assertEqual(count_files(root), 0)

    def test_duplicate_put_still_rejects_corrupt_content_address(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            store = LocalObjectStore(root=root)
            content = b"expected bytes"
            stored_object = store.put(content)
            digest = stored_object.object_id.value
            object_path = root / "sha256" / digest[:2] / digest
            object_path.write_bytes(b"tampered bytes")

            with self.assertRaises(ObjectStoreIntegrityError):
                store.put(content)

    @unittest.skipUnless(hasattr(os, "symlink"), "symbolic links are unavailable")
    def test_put_rejects_symlinked_object_store_ancestor(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            external = root / "external"
            external.mkdir()
            (root / "sha256").symlink_to(external, target_is_directory=True)

            with self.assertRaises(NotADirectoryError):
                LocalObjectStore(root=root).put(b"must stay inside the object store")

            self.assertEqual(tuple(external.iterdir()), ())

    @unittest.skipUnless(hasattr(os, "symlink"), "symbolic links are unavailable")
    def test_all_reads_reject_symlinked_sha256_or_prefix_ancestors(self) -> None:
        content = b"must not escape descriptor custody"
        object_id = ObjectId.from_bytes(content)
        for ancestor in ("sha256", "prefix"):
            with self.subTest(ancestor=ancestor), tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                external = root / "external"
                external.mkdir()
                if ancestor == "sha256":
                    (root / "sha256").symlink_to(external, target_is_directory=True)
                    external_prefix = external / object_id.value[:2]
                else:
                    (root / "sha256").mkdir()
                    (root / "sha256" / object_id.value[:2]).symlink_to(
                        external,
                        target_is_directory=True,
                    )
                    external_prefix = external
                external_prefix.mkdir(exist_ok=True)
                (external_prefix / object_id.value).write_bytes(content)
                store = LocalObjectStore(root=root)

                operations = (
                    lambda store=store: store.put(content),
                    lambda store=store: store.get(object_id),
                    lambda store=store: store.get_bounded(
                        object_id,
                        max_bytes=len(content),
                    ),
                    lambda store=store: store.inspect(object_id),
                    lambda store=store: store.inspect_metadata(object_id),
                    lambda store=store: store.exists(object_id),
                )
                for operation in operations:
                    with self.assertRaises(NotADirectoryError):
                        operation()

    @unittest.skipUnless(hasattr(os, "symlink"), "symbolic links are unavailable")
    def test_put_and_reads_reject_a_symlinked_object_store_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            parent = Path(tmpdir)
            external = parent / "external"
            external.mkdir()
            content = b"root symlink escape"
            external_store = LocalObjectStore(root=external)
            stored = external_store.put(content)
            linked_root = parent / "objects"
            linked_root.symlink_to(external, target_is_directory=True)
            store = LocalObjectStore(root=linked_root)

            operations = (
                lambda: store.put(content),
                lambda: store.get(stored.object_id),
                lambda: store.get_bounded(stored.object_id, max_bytes=len(content)),
                lambda: store.inspect(stored.object_id),
                lambda: store.inspect_metadata(stored.object_id),
                lambda: store.exists(stored.object_id),
            )
            for operation in operations:
                with self.assertRaises(NotADirectoryError):
                    operation()

    @unittest.skipUnless(hasattr(os, "symlink"), "symbolic links are unavailable")
    def test_put_and_reads_reject_a_symlinked_object_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            content = b"object-file symlink escape"
            object_id = ObjectId.from_bytes(content)
            prefix = prepare_object_directory(root, content)
            external = root / "external-content"
            external.write_bytes(content)
            (prefix / object_id.value).symlink_to(external)
            store = LocalObjectStore(root=root)

            operations = (
                lambda: store.put(content),
                lambda: store.get(object_id),
                lambda: store.get_bounded(object_id, max_bytes=len(content)),
                lambda: store.inspect(object_id),
                lambda: store.inspect_metadata(object_id),
                lambda: store.exists(object_id),
            )
            for operation in operations:
                with self.assertRaises(ObjectStoreIntegrityError):
                    operation()

    def test_put_rolls_back_publication_if_prefix_linkage_changes_after_rename(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            root = workspace / "objects"
            root.mkdir()
            external = workspace / "external"
            external.mkdir()
            moved_prefix = external / "moved-prefix"
            victim = external / "victim"
            victim.mkdir()
            content = b"publication must stay linked"
            object_id = ObjectId.from_bytes(content)
            prefix = root / "sha256" / object_id.value[:2]
            real_replace = os.replace

            def replace_then_detach_prefix(
                source: str,
                target: str,
                *,
                src_dir_fd: int,
                dst_dir_fd: int,
            ) -> None:
                real_replace(
                    source,
                    target,
                    src_dir_fd=src_dir_fd,
                    dst_dir_fd=dst_dir_fd,
                )
                prefix.rename(moved_prefix)
                prefix.symlink_to(victim, target_is_directory=True)

            with (
                patch(
                    f"{STORE_MODULE}.os.replace",
                    side_effect=replace_then_detach_prefix,
                ),
                self.assertRaisesRegex(ObjectStoreIntegrityError, "directory custody"),
            ):
                LocalObjectStore(root=root).put(content)

            self.assertTrue(prefix.is_symlink())
            self.assertFalse((moved_prefix / object_id.value).exists())
            self.assertFalse((victim / object_id.value).exists())

    def test_every_read_surface_rejects_a_prefix_detached_after_open(self) -> None:
        operation_names = ("get", "get_bounded", "inspect", "inspect_metadata", "exists")
        for operation_name in operation_names:
            with self.subTest(operation=operation_name), tempfile.TemporaryDirectory() as tmpdir:
                workspace = Path(tmpdir)
                root = workspace / "objects"
                root.mkdir()
                content = b"read must remain linked"
                store = LocalObjectStore(root=root)
                stored = store.put(content)
                prefix = root / "sha256" / stored.object_id.value[:2]
                moved_prefix = workspace / "moved-prefix"
                victim = workspace / "victim"
                victim.mkdir()
                real_validate = object_store_module._validate_object_file_custody
                swapped = False

                def detach_then_validate(
                    custody: object,
                    name: str,
                    descriptor: int,
                    prefix_to_move: Path = prefix,
                    moved_destination: Path = moved_prefix,
                    symlink_target: Path = victim,
                    validate: object = real_validate,
                ) -> None:
                    nonlocal swapped
                    if not swapped:
                        prefix_to_move.rename(moved_destination)
                        prefix_to_move.symlink_to(symlink_target, target_is_directory=True)
                        swapped = True
                    validate(custody, name, descriptor)  # type: ignore[operator]

                object_id = stored.object_id
                maximum_bytes = len(content)
                operations = {
                    "get": lambda store=store, object_id=object_id: store.get(object_id),
                    "get_bounded": lambda store=store, object_id=object_id, maximum_bytes=maximum_bytes: (
                        store.get_bounded(
                            object_id,
                            max_bytes=maximum_bytes,
                        )
                    ),
                    "inspect": lambda store=store, object_id=object_id: store.inspect(object_id),
                    "inspect_metadata": lambda store=store, object_id=object_id: (
                        store.inspect_metadata(object_id)
                    ),
                    "exists": lambda store=store, object_id=object_id: store.exists(object_id),
                }
                with (
                    patch(
                        f"{STORE_MODULE}._validate_object_file_custody",
                        side_effect=detach_then_validate,
                    ),
                    self.assertRaisesRegex(ObjectStoreIntegrityError, "directory custody"),
                ):
                    operations[operation_name]()

                self.assertTrue(swapped)
                self.assertTrue((moved_prefix / stored.object_id.value).is_file())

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


def count_files(path: Path) -> int:
    return sum(1 for item in path.rglob("*") if item.is_file())


def prepare_object_directory(root: Path, content: bytes) -> Path:
    object_id = ObjectId.from_bytes(content)
    directory = root / "sha256" / object_id.value[:2]
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def directory_label(descriptor: int, *, root: Path, digest_prefix: str) -> str:
    descriptor_status = os.fstat(descriptor)
    candidates = (
        (root, "."),
        (root / "sha256", "sha256"),
        (root / "sha256" / digest_prefix, f"sha256/{digest_prefix}"),
    )
    for path, label in candidates:
        if path.exists():
            status = path.stat()
            if (status.st_dev, status.st_ino) == (
                descriptor_status.st_dev,
                descriptor_status.st_ino,
            ):
                return label
    raise AssertionError("directory descriptor is outside the expected object-store tree")


def stat_is_directory(descriptor: int) -> bool:
    return stat.S_ISDIR(os.fstat(descriptor).st_mode)


class SQLiteStructuredContentTests(StructuredContentContract, unittest.TestCase):
    def setUp(self):
        import sqlite3

        self.constraint_error = sqlite3.IntegrityError
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = self.home / "instance.sqlite3"
        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "1" * 64)
        SQLiteCoreStorageBootstrap(path).initialize(identity)
        self.provider = SQLiteConversationStorageProvider(path, expected_identity=identity)

    def body_count(self, object_id):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session._connection.execute(
                "SELECT count(*) FROM structured_content_objects WHERE object_id=?",
                (object_id.value,),
            ).fetchone()[0]

    def native_update(self, session, table, column, value, key, selected):
        session._connection.execute(
            f"UPDATE {table} SET {column}=? WHERE {key}=?", (value, selected)
        )

    def native_delete(self, session, table, column, value):
        session._connection.execute(f"DELETE FROM {table} WHERE {column}=?", (value,))


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleStructuredContentTests(StructuredContentContract, OracleFixture, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.runtime.identity import publish_initial_identity
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

        with open_connection(cls.owner) as connection:
            transactions = OracleUnitOfWork(connection)
            with transactions.transaction() as scope:
                publish_initial_identity(
                    connection, transactions, cls.initialization_identity, scope=scope
                )

    def setUp(self):
        import oracledb

        from branespace.data_layer.oracle.agents.composition.session import (
            OracleConversationProofProvider,
        )

        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.constraint_error = oracledb.DatabaseError
        self.provider = OracleConversationProofProvider(
            self.runtime, self.initialization_identity.store_id
        )

    def body_count(self, object_id):
        from branespace.data_layer.oracle.database.statements import row

        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return row(
                session._connection,
                "SELECT count(*) AS total FROM structured_content_objects WHERE object_id=:1",
                (object_id.value,),
            )["total"]

    def native_update(self, session, table, column, value, key, selected):
        from branespace.data_layer.oracle.database.statements import execute

        execute(
            session._connection, f"UPDATE {table} SET {column}=:1 WHERE {key}=:2", (value, selected)
        )

    def native_delete(self, session, table, column, value):
        from branespace.data_layer.oracle.database.statements import execute

        execute(session._connection, f"DELETE FROM {table} WHERE {column}=:1", (value,))


class PostgreSQLStructuredContentTests(StructuredContentContract, PostgreSQLRestoreFixture):
    def setUp(self):
        import psycopg

        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.constraint_error = psycopg.IntegrityError
        self.provider = self.provider()

    def body_count(self, object_id):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session._connection.execute(
                "SELECT count(*) AS total FROM structured_content_objects WHERE object_id=%s",
                (object_id.value,),
            ).fetchone()["total"]

    def native_update(self, session, table, column, value, key, selected):
        session._connection.execute(
            f"UPDATE {table} SET {column}=%s WHERE {key}=%s", (value, selected)
        )

    def native_delete(self, session, table, column, value):
        session._connection.execute(f"DELETE FROM {table} WHERE {column}=%s", (value,))


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLStructuredContentTests(StructuredContentContract, unittest.TestCase):
    def setUp(self):
        import pymysql

        from branespace.data_layer.mysql.agents.composition.session import (
            MySQLConversationProofProvider,
        )
        from tests.support.substrate.mysql import initialize_fixture

        native = initialize_fixture(self)
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.constraint_error = pymysql.IntegrityError
        self.check_constraint_error = pymysql.OperationalError
        self.check_constraint_code = 3819
        self.provider = MySQLConversationProofProvider(native.runtime, native.identity.store_id)

    def body_count(self, object_id):
        from branespace.data_layer.mysql.database.statements import row

        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return row(
                session._connection,
                "SELECT count(*) AS total FROM structured_content_objects WHERE object_id=%s",
                (object_id.value,),
            )["total"]

    def native_update(self, session, table, column, value, key, selected):
        from branespace.data_layer.mysql.database.statements import execute

        execute(
            session._connection,
            f"UPDATE {table} SET {column}=%(1)s WHERE {key}=%(2)s",
            (value, selected),
        )

    def native_delete(self, session, table, column, value):
        from branespace.data_layer.mysql.database.statements import execute

        execute(session._connection, f"DELETE FROM {table} WHERE {column}=%s", (value,))


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerStructuredContentTests(StructuredContentContract, unittest.TestCase):
    def setUp(self):
        import pyodbc

        from branespace.data_layer.sqlserver.agents.composition.session import (
            SQLServerConversationProofProvider,
        )
        from tests.support.substrate.sqlserver import initialize_fixture

        native = initialize_fixture(self)
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.constraint_error = pyodbc.IntegrityError
        self.provider = SQLServerConversationProofProvider(native.runtime, native.identity.store_id)

    def body_count(self, object_id):
        from branespace.data_layer.sqlserver.database.statements import row

        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return row(
                session._connection,
                "SELECT count(*) AS total FROM structured_content_objects WHERE object_id=%(1)s",
                (object_id.value,),
            )["total"]

    def native_update(self, session, table, column, value, key, selected):
        from branespace.data_layer.sqlserver.database.statements import execute

        execute(
            session._connection,
            f"UPDATE {table} SET {column}=%(1)s WHERE {key}=%(2)s",
            (value, selected),
        )

    def native_delete(self, session, table, column, value):
        from branespace.data_layer.sqlserver.database.statements import execute

        execute(session._connection, f"DELETE FROM {table} WHERE {column}=%(1)s", (value,))


class StructuredContentMigrationContinuityTests(unittest.TestCase):
    """The 2026-10-16 ownership correction must preserve already-applied receipts."""

    def require_prefix(self, engine, count, expected, driver=None):
        import json
        from importlib import import_module
        from importlib.util import find_spec

        if driver is not None and find_spec(driver) is None:
            self.skipTest("requires optional " + driver)
        module = "manager" if engine == "sqlite" else "migrations"
        migrations = import_module(f"branespace.data_layer.{engine}.database.{module}")
        current = migrations.load_migrations()
        self.assertGreater(len(current), count)
        prefix = [(m.version, m.name, m.checksum) for m in current[:count]]
        self.assertEqual(
            hashlib.sha256(json.dumps(prefix, separators=(",", ":")).encode()).hexdigest(), expected
        )
        self.assertEqual(len({m.version for m in current}), len(current))

    def test_sqlite_directory_reorganization_preserves_receipts(self):
        self.require_prefix(
            "sqlite", 110, "10cfa421556ce37697579f0e973182ec0529b5400fa7e240cdfb73e465a35cda"
        )

    def test_postgresql_receipts_remain_exact(self):
        self.require_prefix(
            "postgresql",
            54,
            "cc16a8159b555863829675dcb125c7e5d964148050dcdd5cddc83b3a66e07b61",
            "psycopg",
        )

    def test_oracle_generated_mutation_guards_do_not_renumber_old_receipts(self):
        self.require_prefix(
            "oracle",
            309,
            "ee9cfa7de6775fda4afaa7c06c60e108c24e53c438646a08622a26f2b5ed0736",
            "oracledb",
        )

    def test_mysql_generated_mutation_guards_do_not_renumber_old_receipts(self):
        self.require_prefix(
            "mysql",
            519,
            "d4997b692361f26ccbc087707ec25576d5365d791d5bbac5cb112ca26b80588a",
            "pymysql",
        )

    def test_sqlserver_generated_mutation_guards_do_not_renumber_old_receipts(self):
        self.require_prefix(
            "sqlserver",
            408,
            "aa77455c9202e5218c59955158d771ea1b5fe7f9bb78c57a6499a1c952f2eb62",
            "pyodbc",
        )


if __name__ == "__main__":
    unittest.main()
