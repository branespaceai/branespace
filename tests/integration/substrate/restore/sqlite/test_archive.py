"""Actual SQLite backup API, writer exclusion, exact bytes and failed capture custody."""

import hashlib
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.backups.admission import snapshot_storage_revision
from branespace.data_layer.sqlite.database import recovery_catalog
from branespace.data_layer.sqlite.database.manager import (
    Migration,
    connect_existing_database,
    database_path,
    load_migrations,
)
from branespace.data_layer.sqlite.database.native_snapshot import native_snapshot
from branespace.data_layer.sqlite.runtime import archive
from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryStore
from branespace.data_layer.sqlite.runtime.provider_selection import (
    maintain_personal_selection,
    migration_manifest_digest,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.storage import CoreAnchorEnrollment, CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionError
from branespace.plugin_api.infrastructure.maintenance_v1 import CoreStorageMigration


@unittest.skipUnless(os.name == "posix", "native archive custody currently requires POSIX")
class SQLiteNativeArchiveTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "home"
        initialize_selected_core(self.home)
        self.path = database_path(self.home)
        self.revision = snapshot_storage_revision(self.home)
        with closing(connect_existing_database(self.path)) as connection:
            transactions = SQLiteUnitOfWork(connection)
            with transactions.transaction() as scope:
                self.history = SQLiteHistoryStore(connection, transactions).enroll_anchor(
                    CoreAnchorEnrollment(self.revision.identity, str(uuid4()), "a" * 64),
                    scope=scope,
                )
        self.directory = self.root / "archive"
        self.directory.mkdir(mode=0o700)
        self.target = self.directory / "core.dump"

    def snapshot(self, **kwargs):
        return native_snapshot(self.path, self.revision, self.history, **kwargs)

    def capture(self):
        with self.snapshot() as snapshot:
            return archive.export_core(snapshot, self.target)

    def test_native_copy_excludes_writers_and_preserves_identity_and_allocator(self):
        with closing(connect_existing_database(self.path)) as connection:
            head = connection.execute("SELECT MAX(sequence) FROM events").fetchone()[0]
            connection.execute(
                "INSERT INTO sqlite_sequence(name,seq) VALUES('memory_corpus_retentions', ?)",
                (head + 40,),
            )
        with self.snapshot() as snapshot:
            with closing(connect_existing_database(self.path, busy_timeout_ms=0)) as competing:
                with self.assertRaises(sqlite3.OperationalError) as busy:
                    competing.execute("BEGIN IMMEDIATE")
                self.assertEqual(busy.exception.sqlite_errorcode, sqlite3.SQLITE_BUSY)
                with self.assertRaises(sqlite3.OperationalError):
                    competing.execute("CREATE TABLE unowned_probe(id INTEGER)")
            expected = snapshot.fingerprint()
            result = archive.export_core(snapshot, self.target)
            self.assertEqual(result.fingerprint, expected)
            self.assertEqual(
                archive.verify_core_archive(
                    self.target, result, self.revision, require_active=snapshot.require_active
                ),
                expected,
            )
        self.assertGreater(result.size, 1024 * 1024)
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)
        with closing(connect_existing_database(self.target)) as copied:
            self.assertEqual(copied.execute("PRAGMA quick_check").fetchone()[0], "ok")
            self.assertEqual(
                copied.execute(
                    "SELECT seq FROM sqlite_sequence WHERE name='memory_corpus_retentions'"
                ).fetchone()[0],
                head + 40,
            )
        with closing(connect_existing_database(self.path, busy_timeout_ms=0)) as source:
            source.execute("BEGIN IMMEDIATE")
            source.rollback()
        with self.assertRaises(CoreStorageUnavailable):
            snapshot.require_active()

    def test_archive_bytes_and_history_must_match(self):
        result = self.capture()
        wrong = replace(
            result,
            fingerprint=replace(
                result.fingerprint, history=replace(self.history, anchor_digest="b" * 64)
            ),
        )
        with self.assertRaises(CoreStorageUnavailable):
            archive.verify_core_archive(
                self.target, wrong, self.revision, require_active=lambda: None
            )
        with self.target.open("r+b") as output:
            output.seek(-1, 2)
            original = output.read(1)
            output.seek(-1, 2)
            output.write(bytes([original[0] ^ 1]))
        with self.assertRaisesRegex(CoreStorageUnavailable, "bytes differ"):
            archive.verify_core_archive(
                self.target, result, self.revision, require_active=lambda: None
            )

    def test_unknown_schema_is_not_a_successful_capture(self):
        with closing(connect_existing_database(self.path)) as connection:
            connection.execute("CREATE TABLE dr_unadmitted(id INTEGER PRIMARY KEY)")
        with self.assertRaisesRegex(CoreStorageUnavailable, "unexplained schema"):
            self.capture()
        self.assertFalse(self.target.exists())

    def test_changed_fixed_schema_is_not_a_successful_capture(self):
        with closing(connect_existing_database(self.path)) as connection:
            connection.execute("DROP TRIGGER core_bootstrap_no_update")
        with self.assertRaisesRegex(CoreStorageUnavailable, "schema differs"):
            self.capture()
        self.assertFalse(self.target.exists())

    def test_existing_symlink_and_hardlink_destinations_are_never_replaced(self):
        outside = self.root / "sentinel"
        outside.write_bytes(b"Existing owner file")
        outside.chmod(0o600)
        for kind in ("file", "symlink", "hardlink"):
            with self.subTest(kind=kind):
                if kind == "file":
                    self.target.write_bytes(b"Existing owner file")
                elif kind == "symlink":
                    self.target.symlink_to(outside)
                else:
                    os.link(outside, self.target)
                with self.assertRaises(CoreStorageUnavailable):
                    self.capture()
                self.assertEqual(outside.read_bytes(), b"Existing owner file")
                self.assertEqual(self.target.read_bytes(), b"Existing owner file")
                self.target.unlink()

    def test_cancelled_native_copy_returns_no_artifact_and_releases_exclusion(self):
        with self.snapshot() as snapshot:
            original = snapshot.require_active

            def interrupt():
                original()
                if self.target.exists() and self.target.stat().st_size > 0:
                    raise CoreStorageUnavailable("Synthetic capture interruption.")

            with (
                patch.object(snapshot, "require_active", side_effect=interrupt),
                self.assertRaisesRegex(CoreStorageUnavailable, "Synthetic capture interruption"),
            ):
                archive.export_core(snapshot, self.target)
        with closing(connect_existing_database(self.path, busy_timeout_ms=0)) as source:
            source.execute("BEGIN IMMEDIATE")
            source.rollback()
        self.assertFalse((self.directory / "manifest.json").exists())

    def test_lost_native_write_lock_cannot_complete_snapshot(self):
        with (
            self.assertRaises((CoreStorageUnavailable, TransactionError)),
            self.snapshot() as snapshot,
        ):
            snapshot._transactions._connection.rollback()
            archive.export_core(snapshot, self.target)
        self.assertFalse(self.target.exists())

    def test_expired_deadline_and_managed_namespace_are_rejected(self):
        with self.snapshot() as snapshot:
            snapshot._deadline = 0
            with self.assertRaises(CoreStorageUnavailable):
                archive.export_core(snapshot, self.target)
            snapshot._deadline = float("inf")
        with closing(connect_existing_database(self.path)) as connection:
            connection.execute("CREATE TABLE managed_namespace_history(revision INTEGER)")
        with self.assertRaisesRegex(CoreStorageUnavailable, "explicit namespace"):
            self.capture()
        self.assertFalse(self.target.exists())

    def test_prepared_plugin_tables_are_captured_from_canonical_receipts(self):
        from branespace.data_layer.sqlite.extensions.domain_records.preparation import (
            SQLiteRecordSchemaMaintenance,
        )
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from tests.unit.extensions.test_native_record_fields import PLUGIN, record_declaration

        request = RecordSchemaRequest(
            PLUGIN, "1.0.0", "sha256:" + "c" * 64, None, (record_declaration(),)
        )
        SQLiteRecordSchemaMaintenance(
            self.path, self.revision, expected_history=self.history
        ).prepare(request)
        result = self.capture()
        tables = [name for name, _ in result.fingerprint.table_counts if name.startswith("dr_")]
        self.assertGreater(len(tables), 1)
        self.assertEqual(
            archive.verify_core_archive(
                self.target, result, self.revision, require_active=lambda: None
            ),
            result.fingerprint,
        )

    def test_replacing_destination_during_native_copy_cannot_succeed(self):
        with self.snapshot() as snapshot:
            original = snapshot.require_active
            replaced = False

            def replace_file():
                nonlocal replaced
                if not replaced and self.target.exists() and self.target.stat().st_size > 0:
                    replaced = True
                    self.target.rename(self.directory / "detached.dump")
                    self.target.write_bytes(b"Replacement must not be adopted")
                    self.target.chmod(0o600)
                original()

            with (
                patch.object(snapshot, "require_active", side_effect=replace_file),
                self.assertRaisesRegex(CoreStorageUnavailable, "custody changed"),
            ):
                archive.export_core(snapshot, self.target)
        self.assertTrue(replaced)
        self.assertEqual(self.target.read_bytes(), b"Replacement must not be adopted")

    def test_loss_of_directory_privacy_prevents_success(self):
        with self.snapshot() as snapshot:
            original = snapshot.require_active

            def expose_directory():
                original()
                if self.target.exists() and self.target.stat().st_size > 0:
                    self.directory.chmod(0o755)

            try:
                with (
                    patch.object(snapshot, "require_active", side_effect=expose_directory),
                    self.assertRaisesRegex(CoreStorageUnavailable, "custody changed"),
                ):
                    archive.export_core(snapshot, self.target)
            finally:
                self.directory.chmod(0o700)

    def test_capture_does_not_silently_change_source_journal_mode(self):
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual(connection.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        with self.assertRaisesRegex(CoreStorageUnavailable, "DELETE journal mode"):
            self.capture()
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual(connection.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        self.assertFalse(self.target.exists())

    def test_fifo_archive_is_rejected_without_waiting_for_a_writer(self):
        import subprocess
        import sys

        fifo = self.directory / "pipe.dump"
        os.mkfifo(fifo, 0o600)
        # A subprocess timeout bounds regressions that accidentally block in open.
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                """
from pathlib import Path
import sys
from branespace.data_layer.sqlite.runtime.archive import _archive
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
try:
    with _archive(Path(sys.argv[1]), create=False):
        raise AssertionError("FIFO was accepted as an archive")
except CoreStorageUnavailable:
    pass
""",
                str(fifo),
            ],
            timeout=3,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode())

    def forward_catalog(self, *, sql=None, approved=True):
        current = load_migrations()
        migration = Migration(
            f"{max(int(item.version) for item in current) + 1:04}",
            "disposable_recovery_probe",
            sql
            if sql is not None
            else (
                "CREATE TABLE recovery_probe(id TEXT PRIMARY KEY REFERENCES events(id));"
                "INSERT INTO recovery_probe SELECT id FROM events ORDER BY sequence LIMIT 1;"
            ),
        )
        self.enterContext(
            patch.object(recovery_catalog, "load_migrations", return_value=(*current, migration))
        )
        if approved:
            self.enterContext(
                patch.object(
                    recovery_catalog,
                    "APPROVED_FORWARD_RECOVERY_MIGRATIONS",
                    (CoreStorageMigration(migration.version, migration.name, migration.checksum),),
                )
            )
        return migration

    @staticmethod
    def file_digest(path):
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()

    def prepare_forward(self, captured, prepared, *, check=lambda: None):
        return archive.prepare_forward_archive(
            self.target, captured, self.revision, prepared, require_active=check
        )

    def test_forward_preparation_preserves_original_archive_live_database_and_admission(self):
        # Revision two proves that target schema and source canonical admission
        # remain distinct; initialization-only fixtures would miss that mismatch.
        after = replace(
            self.revision, revision=2, artifact_digest="b" * 64, binding_digest="c" * 64
        )
        maintain_personal_selection(
            self.path,
            before=self.revision,
            after=after,
            migration_digest=migration_manifest_digest(),
            expected_history=self.history,
        )
        self.revision = after
        captured = self.capture()
        live_digest = self.file_digest(self.path)
        migration = self.forward_catalog()
        prepared = self.directory / "prepared.dump"
        result = self.prepare_forward(captured, prepared)
        self.assertEqual(result.source, captured)
        self.assertEqual(
            result.transformations,
            (CoreStorageMigration(migration.version, migration.name, migration.checksum),),
        )
        self.assertNotEqual(
            result.prepared.fingerprint.migration_digest, captured.fingerprint.migration_digest
        )
        self.assertEqual(result.prepared.fingerprint.history, captured.fingerprint.history)
        self.assertEqual(result.prepared.fingerprint.event_id, captured.fingerprint.event_id)
        self.assertEqual(self.file_digest(self.target), captured.archive_digest)
        self.assertEqual(self.file_digest(self.path), live_digest)
        with closing(connect_existing_database(prepared)) as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM recovery_probe").fetchone()[0], 1
            )
            self.assertIsNone(connection.execute("PRAGMA foreign_key_check").fetchone())
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM events WHERE event_type='kernel.storage.provider_admitted.v1'"
                ).fetchone()[0],
                1,
            )
        self.assertEqual(
            archive.verify_prepared_archive(
                prepared, result, self.revision, require_active=lambda: None
            ),
            result.prepared.fingerprint,
        )
        with self.snapshot() as snapshot:
            self.assertEqual(snapshot.fingerprint(), captured.fingerprint)
        with self.assertRaises(CoreStorageUnavailable):
            # The prepared copy is not yet a database admitted at the new schema.
            archive.verify_core_archive(
                prepared,
                result.prepared,
                self.revision,
                require_active=lambda: None,
                migrations=(*load_migrations(), migration),
            )

    def test_forward_preparation_refuses_undeclared_route_before_creating_workspace(self):
        captured = self.capture()
        self.forward_catalog(approved=False)
        prepared = self.directory / "prepared.dump"
        with self.assertRaisesRegex(CoreStorageUnavailable, "no declared"):
            self.prepare_forward(captured, prepared)
        self.assertFalse(prepared.exists())
        self.assertEqual(self.file_digest(self.target), captured.archive_digest)

    def test_forward_preparation_requires_exact_declared_sql_checksum(self):
        captured = self.capture()
        migration = self.forward_catalog()
        wrong = CoreStorageMigration(migration.version, migration.name, "d" * 64)
        prepared = self.directory / "prepared.dump"
        with (
            patch.object(recovery_catalog, "APPROVED_FORWARD_RECOVERY_MIGRATIONS", (wrong,)),
            self.assertRaisesRegex(CoreStorageUnavailable, "declarations differ"),
        ):
            self.prepare_forward(captured, prepared)
        self.assertFalse(prepared.exists())

    def test_forward_preparation_rejects_changed_original_before_creating_workspace(self):
        captured = self.capture()
        self.forward_catalog()
        prepared = self.directory / "prepared.dump"
        with self.assertRaisesRegex(CoreStorageUnavailable, "bytes differ"):
            self.prepare_forward(replace(captured, archive_digest="e" * 64), prepared)
        self.assertFalse(prepared.exists())

    def test_failed_forward_transformation_retains_workspace_without_replay(self):
        captured = self.capture()
        live_digest = self.file_digest(self.path)
        self.forward_catalog(
            sql="CREATE TABLE recovery_probe(id TEXT); INSERT INTO nonexistent_probe VALUES(1);"
        )
        prepared = self.directory / "prepared.dump"
        with patch.object(archive, "run_migrations", wraps=archive.run_migrations) as migrate:
            with self.assertRaisesRegex(CoreStorageUnavailable, "workspace retained"):
                self.prepare_forward(captured, prepared)
            self.assertTrue(prepared.is_file())
            retained = self.file_digest(prepared)
            with self.assertRaisesRegex(CoreStorageUnavailable, "workspace retained"):
                self.prepare_forward(captured, prepared)
            self.assertEqual(migrate.call_count, 1)
            self.assertEqual(self.file_digest(prepared), retained)
        self.assertEqual(self.file_digest(self.target), captured.archive_digest)
        self.assertEqual(self.file_digest(self.path), live_digest)
        with closing(connect_existing_database(prepared)) as connection:
            self.assertIsNone(
                connection.execute(
                    "SELECT name FROM sqlite_schema WHERE name='recovery_probe'"
                ).fetchone()
            )

    def test_cancelled_forward_preparation_preserves_source_and_retains_partial_output(self):
        captured = self.capture()
        live_digest = self.file_digest(self.path)
        self.forward_catalog()
        prepared = self.directory / "prepared.dump"

        def cancel():
            if prepared.exists() and prepared.stat().st_size > 0:
                raise CoreStorageUnavailable("Synthetic preparation cancellation.")

        with self.assertRaisesRegex(CoreStorageUnavailable, "cancellation"):
            self.prepare_forward(captured, prepared, check=cancel)
        self.assertTrue(prepared.is_file())
        self.assertEqual(self.file_digest(self.target), captured.archive_digest)
        self.assertEqual(self.file_digest(self.path), live_digest)

    def test_prepared_archive_verification_rejects_changed_bytes_route_and_history(self):
        captured = self.capture()
        self.forward_catalog()
        prepared = self.directory / "prepared.dump"
        result = self.prepare_forward(captured, prepared)
        with (
            patch.object(recovery_catalog, "APPROVED_FORWARD_RECOVERY_MIGRATIONS", ()),
            self.assertRaisesRegex(CoreStorageUnavailable, "no declared"),
        ):
            archive.verify_prepared_archive(
                prepared, result, self.revision, require_active=lambda: None
            )
        changed = replace(
            result,
            source=replace(
                captured, fingerprint=replace(captured.fingerprint, event_id=str(uuid4()))
            ),
        )
        with self.assertRaisesRegex(CoreStorageUnavailable, "route changed"):
            archive.verify_prepared_archive(
                prepared, changed, self.revision, require_active=lambda: None
            )
        with prepared.open("r+b") as stream:
            stream.seek(-1, 2)
            old = stream.read(1)
            stream.seek(-1, 2)
            stream.write(bytes([old[0] ^ 1]))
        with self.assertRaisesRegex(CoreStorageUnavailable, "bytes differ"):
            archive.verify_prepared_archive(
                prepared, result, self.revision, require_active=lambda: None
            )

    def test_forward_preparation_detects_change_between_fingerprint_and_hash(self):
        captured = self.capture()
        self.forward_catalog()
        prepared = self.directory / "prepared.dump"
        inspect = archive._inspect

        def change_after_fingerprint(path, *args, **kwargs):
            actual = inspect(path, *args, **kwargs)
            if path == prepared:
                with prepared.open("ab") as stream:
                    stream.write(b"Changed after fingerprint")
            return actual

        with (
            patch.object(archive, "_inspect", side_effect=change_after_fingerprint),
            self.assertRaisesRegex(CoreStorageUnavailable, "changed during verification"),
        ):
            self.prepare_forward(captured, prepared)
        self.assertTrue(prepared.is_file())
        self.assertEqual(self.file_digest(self.target), captured.archive_digest)
