"""SQLServer composition/history contracts and native same-deployment replacement."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.substrate.restore.native.fixture import HistorySessionContract
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class SQLServerHistoryCompositionTests(HistorySessionContract, SQLServerRestoreFixture):
    pass


class SQLServerNativeRecoveryTests(SQLServerRestoreFixture):
    def test_service_custody_admits_and_closes_from_other_threads(self):
        from concurrent.futures import ThreadPoolExecutor

        service = self.namespace.start_service()
        self.addCleanup(service.close)

        def admitted():
            with (
                self.provider().session() as session,
                service.admission(session),
                session.transaction() as scope,
            ):
                service.validate_transaction(session, scope)
                return session.events.head_sequence()

        with ThreadPoolExecutor(max_workers=1) as caller:
            self.assertGreaterEqual(caller.submit(admitted).result(), 0)
            caller.submit(service.close).result()
            with self.assertRaises(NamespaceAdmissionError):
                caller.submit(admitted).result()
        replacement = self.namespace.start_service()
        self.addCleanup(replacement.close)
        self.assertGreater(replacement.stamp.generation, service.stamp.generation)

    def prepare(self):
        history = self.enroll()
        namespace = self.bound_namespace(history)
        return history, namespace, namespace.drain()

    def test_catalog_and_snapshot_are_complete_exact_and_lifetime_bound(self):
        from branespace.data_layer.sqlserver.database.catalog import require_catalog
        from branespace.data_layer.sqlserver.database.connection import _SUBSTRATE_TABLES

        history, namespace, departed = self.prepare()
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            catalog = require_catalog(snapshot._connection)
            first = snapshot.fingerprint()
            self.assertEqual(first, snapshot.fingerprint())
            self.assertEqual({name for name, _ in first.table_counts}, _SUBSTRATE_TABLES)
            self.assertEqual(len(catalog["tables"]), len(_SUBSTRATE_TABLES))
            with self.assertRaises(NamespaceAdmissionError):
                namespace.start_service()
        with self.assertRaises((NamespaceAdmissionError, CoreStorageUnavailable)):
            snapshot.fingerprint()

    def test_duplicate_service_drain_and_current_writer_authority(self):
        first = self.namespace.start_service()
        self.addCleanup(first.close)
        with self.assertRaises(NamespaceAdmissionError):
            self.namespace.start_service()
        with self.provider().session() as session, first.admission(session):
            self.namespace.drain()
            with self.assertRaises(NamespaceAdmissionError), self.namespace.maintenance():
                self.fail("DDL overtook an admitted disclosure")
            with session.transaction() as scope, self.assertRaises(NamespaceAdmissionError):
                first.validate_transaction(session, scope)
        first.close()
        self.namespace.resume_after_drain()
        second = self.namespace.start_service()
        self.addCleanup(second.close)
        self.assertGreater(second.stamp.generation, first.stamp.generation)

    def test_runtime_privileges_exclude_operator_tables_and_ddl(self):
        import pyodbc

        from branespace.data_layer.sqlserver.database.statements import execute
        from branespace.data_layer.sqlserver.runtime.privileges import require_runtime_privileges

        with self.provider().session() as session:
            require_runtime_privileges(session._connection, self.runtime)
            for statement in (
                "CREATE TABLE runtime_ddl (id BIGINT)",
                "DELETE FROM managed_namespace_history",
                "UPDATE core_storage_identity SET singleton=singleton",
                "DELETE FROM events",
            ):
                with self.subTest(statement=statement), self.assertRaises(pyodbc.Error):
                    execute(session._connection, statement)
                execute(session._connection, "IF @@TRANCOUNT>0 ROLLBACK TRANSACTION")
        with (
            self.provider().session(readonly=True) as session,
            self.assertRaises(TransactionScopeError),
            session.transaction(),
        ):
            self.fail("read-only session acquired a writer")

    def test_corrupt_archive_fails_before_replacement_and_correct_archive_is_held_once(self):
        from branespace.data_layer.sqlserver.runtime.archive import export_core, prepare_replacement

        history, namespace, departed = self.prepare()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "core.archive"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            artifact = export_core(snapshot, path)
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with (
                self.assertRaises(CoreStorageUnavailable),
                prepare_replacement(
                    lease,
                    archive_path=path,
                    expected_archive_digest="0" * 64,
                    expected_fingerprint=artifact.fingerprint,
                ),
            ):
                self.fail("a corrupt archive was prepared")
            with prepare_replacement(
                lease,
                archive_path=path,
                expected_archive_digest=artifact.archive_digest,
                expected_fingerprint=artifact.fingerprint,
            ) as prepared:
                path.write_bytes(b"replaced after preparation")
                self.assertEqual(prepared.replace(), artifact.fingerprint)
                with self.assertRaises(CoreStorageUnavailable):
                    prepared.replace()
        self.assertEqual(namespace.inspect()[1], "draining")

    def test_replacement_publishes_new_history_and_never_replays_newer_work(self):
        from branespace.data_layer.sqlserver.runtime.restoration import (
            SQLServerManagedStorageRestoration,
        )

        history = self.enroll()
        provider = self.provider(history)
        key = dict(scope_type="test", scope_id="restore", key="document")
        with provider.session() as session, session.transaction():
            session.settings_registry.set_value(
                **key, value={"body": "Unicode 🧠", "empty": "", "missing": None}
            )
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        restoration = SQLServerManagedStorageRestoration(
            self.operator, self.runtime, self.revision, expected_history=history
        )
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with restoration.capture(
            expected_history=history,
            departed=departed,
            native_tool_directory=None,
            archive_path=home / "backup",
        ) as backup:
            self.assertEqual(backup.object_roster, ())
        namespace.resume_after_drain()
        with provider.session() as session, session.transaction():
            session.settings_registry.set_value(**key, value={"body": "newer"})
            newer = session.events.append(
                event_type="test.newer.fact",
                actor_id=None,
                source="test",
                payload={"value": "not replayed"},
            )
        departed = namespace.drain()
        boundary = (
            backup.fingerprint.history.history_id,
            backup.fingerprint.event_id,
            backup.fingerprint.event_sequence,
        )
        with restoration.capture(
            expected_history=history,
            departed=departed,
            native_tool_directory=None,
            archive_path=home / "safety",
            boundary=boundary,
        ) as current:
            retention = current.retention
        transition = replace(
            self.transition(history, departed),
            backup_event_id=backup.fingerprint.event_id,
            backup_event_sequence=backup.fingerprint.event_sequence,
            backup_digest=backup.archive_digest,
            fingerprint_digest=backup.fingerprint.digest,
            tail_digest=retention.tail_digest,
            review_digest=retention.review_digest,
            exclusions_digest=retention.exclusions_digest,
        )
        with restoration.restoration(expected_history=history, departed=departed) as lease:
            with lease.prepare_replacement(
                native_tool_directory=None,
                archive_path=home / "backup",
                archive_digest=backup.archive_digest,
                fingerprint=backup.fingerprint,
                tool_version=backup.tool_version,
            ) as prepared:
                self.assertEqual(prepared.replace(), backup.fingerprint)
            admission = lease.publish_history(transition, retention)
        restoration.verify_publication(admission, retention)
        stamp = restoration.finish_restoration(transition, admission)
        self.assertEqual(stamp.history_id, transition.history_id)
        with self.provider(admission).session() as session, session.read_snapshot():
            self.assertIsNone(session.events.get_event(newer.id))
            self.assertEqual(session.settings_registry.get(**key).value["body"], "Unicode 🧠")
            self.assertEqual(session.history.current(), admission)
        with self.assertRaises(CoreStorageUnavailable), provider.session():
            self.fail("old history reopened after restoration")

    def test_unknown_native_replacement_cannot_retry_or_reopen(self):
        from branespace.data_layer.sqlserver.runtime import archive

        history, namespace, departed = self.prepare()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "core.archive"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            artifact = archive.export_core(snapshot, path)
        with (
            namespace.restoration(expected_history=history, departed=departed) as lease,
            archive.prepare_replacement(
                lease,
                archive_path=path,
                expected_archive_digest=artifact.archive_digest,
                expected_fingerprint=artifact.fingerprint,
            ) as prepared,
        ):
            execute_native = archive.execute
            entered = False

            def lose_first_acknowledgement(connection, statement, parameters=None):
                nonlocal entered
                if not entered:
                    entered = True
                    raise OSError("synthetic native acknowledgement loss")
                return execute_native(connection, statement, parameters)

            with (
                patch.object(archive, "execute", side_effect=lose_first_acknowledgement),
                self.assertRaises(archive.NativeRestoreOutcomeUnknown),
            ):
                prepared.replace()
            with self.assertRaises((CoreStorageUnavailable, NamespaceAdmissionError)):
                prepared.replace()
        self.assertEqual(namespace.inspect()[1], "migrating")
        with self.assertRaises(NamespaceAdmissionError):
            namespace.start_service()

    def test_schema_drift_is_refused_without_adopting_a_new_profile(self):
        from branespace.data_layer.sqlserver.database.catalog import require_catalog
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute

        with open_connection(self.operator) as connection:
            require_catalog(connection)
            execute(connection, "CREATE TABLE unrelated_data (id BIGINT PRIMARY KEY)")
            with self.assertRaises(CoreStorageUnavailable):
                require_catalog(connection)

    def test_replacement_and_cleanup_failure_preserve_unknown_custody(self):
        from branespace.data_layer.sqlserver.runtime import archive

        history, namespace, departed = self.prepare()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "core.archive"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            artifact = archive.export_core(snapshot, path)
        with (
            self.assertRaises(archive.NativeRestoreOutcomeUnknown) as raised,
            namespace.restoration(expected_history=history, departed=departed) as lease,
            archive.prepare_replacement(
                lease,
                archive_path=path,
                expected_archive_digest=artifact.archive_digest,
                expected_fingerprint=artifact.fingerprint,
            ) as prepared,
        ):
            close_native = lease._connection.close

            def lose_close_acknowledgement():
                close_native()
                raise OSError("synthetic close acknowledgement loss")

            with (
                patch.object(archive, "execute", side_effect=OSError("synthetic dispatch loss")),
                patch.object(lease._connection, "close", side_effect=lose_close_acknowledgement),
            ):
                prepared.replace()
        self.assertTrue(lease._unknown)
        self.assertTrue(any("cleanup" in note for note in raised.exception.__notes__))
        with self.assertRaises(NamespaceAdmissionError):
            namespace.start_service()
        current = self.bound_namespace(history)
        self.assertEqual(current.inspect()[1], "migrating")
        with self.assertRaises(NamespaceAdmissionError):
            current.start_service()


class SQLServerRecoveryCatalogTests(unittest.TestCase):
    def test_schema_recovery_requires_a_unique_explicit_route_and_exact_transformations(self):
        from dataclasses import replace

        from branespace.data_layer.sqlserver.database import migrations as native
        from branespace.plugin_api.infrastructure.maintenance_v1 import CoreStorageMigration

        source = (
            native.SQLServerMigration("0001.0001", "source", "CREATE TABLE fixture (id INT)"),
        )
        added = native.SQLServerMigration(
            "0002.0001", "target", "ALTER TABLE fixture ADD marker INT"
        )
        target = (*source, added)
        declaration = native.SQLServerRecoverySource(
            native.manifest_digest(source),
            "a" * 64,
            ("fixture",),
            (CoreStorageMigration(added.version, added.name, added.checksum),),
        )
        with patch.object(native, "load_migrations", return_value=target):
            for invalid in (
                (),
                (declaration, declaration),
                (replace(declaration, transformations=()),),
            ):
                with (
                    self.subTest(routes=len(invalid)),
                    patch.object(native, "APPROVED_RECOVERY_SOURCES", invalid),
                    self.assertRaises(CoreStorageUnavailable),
                ):
                    native.forward_recovery_catalog(declaration.migration_digest)
            with patch.object(native, "APPROVED_RECOVERY_SOURCES", (declaration,)):
                route = native.forward_recovery_catalog(declaration.migration_digest)
                self.assertEqual(route.source, source)
                self.assertEqual(route.target, target)
                for changed in (
                    (replace(source[0], source="CREATE TABLE fixture (changed INT)"), added),
                    (*source, replace(added, source="ALTER TABLE fixture ADD changed INT")),
                ):
                    with (
                        patch.object(native, "load_migrations", return_value=changed),
                        self.assertRaises(CoreStorageUnavailable),
                    ):
                        native.forward_recovery_catalog(declaration.migration_digest)
