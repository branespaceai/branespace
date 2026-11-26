"""SQLServer composition/history contracts and native same-deployment replacement."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.conversations.test_private_conversation_storage import (
    ResourceOwnershipEvidenceContract,
)
from tests.integration.substrate.restore.contracts.sessions import HistorySessionContract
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

    def test_privilege_inventory_is_one_set_and_rechecks_changed_authority(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute
        from branespace.data_layer.sqlserver.runtime import privileges

        with self.provider().session() as session:
            connection = session._connection
            records = []
            native_rows = privileges.rows

            def capture(*args, **kwargs):
                result = native_rows(*args, **kwargs)
                records.extend(result)
                return result

            with patch.object(privileges, "rows", side_effect=capture) as reads:
                observed = privileges._privilege_inventory(connection)
            self.assertEqual(reads.call_count, 1)
            object_rows = [
                (item["name"], item["value"], item["detail"])
                for item in records
                if item["record_kind"] == "object"
            ]
            self.assertEqual(len(object_rows), len(set(object_rows)))
            self.assertEqual(
                len(object_rows),
                len(observed["objects"]),
            )
            # Compare with the former per-object native function, including
            # effective rights inherited from the schema and column grants.
            expected = {
                (item["name"], item["type"]): {
                    permission["permission_name"]
                    for permission in privileges.rows(
                        connection,
                        "SELECT permission_name FROM sys.fn_my_permissions(%(name)s,'OBJECT')",
                        {"name": "dbo." + item["name"]},
                    )
                }
                for item in privileges.rows(
                    connection,
                    "SELECT name,RTRIM(type) AS type FROM sys.objects WHERE "
                    "schema_id=SCHEMA_ID() AND is_ms_shipped=0 "
                    "AND type IN ('U','V','P','FN','IF','TF')",
                )
            }
            self.assertGreater(len(expected), 100)
            self.assertEqual(observed["objects"], expected)
            self.assertLess(len(records), 1500)
            self.assertEqual(observed, privileges._privilege_inventory(connection, native=True))
            self.assertEqual(
                observed["identity"],
                {
                    "db": self.runtime.database,
                    "principal": self.runtime.user,
                    "namespace": "dbo",
                    "login": self.runtime.user,
                    "owns_database": 0,
                    "trustworthy": 0,
                    "chaining": 0,
                },
            )
            for kind, name in (("SERVER", None), ("DATABASE", None), ("SCHEMA", "dbo")):
                expected_permissions = {
                    item["permission_name"]
                    for item in privileges.rows(
                        connection,
                        "SELECT permission_name FROM sys.fn_my_permissions(%(name)s,%(kind)s)",
                        {"name": name, "kind": kind},
                    )
                }
                self.assertEqual(observed["permissions"][kind], expected_permissions)
            for kind in ("databases", "roles", "foreign_objects"):
                self.assertEqual(observed[kind], [])
            privileges.require_runtime_privileges(connection, self.runtime)
            account = "[" + self.runtime.user + "]"
            with open_connection(self.operator) as operator:
                for grant, revoke, message in (
                    (
                        "GRANT ALTER ON OBJECT::dbo.events TO " + account,
                        "REVOKE ALTER ON OBJECT::dbo.events FROM " + account,
                        "object authority",
                    ),
                    (
                        "GRANT UPDATE ON OBJECT::dbo.core_schema_current(singleton) TO " + account,
                        "REVOKE UPDATE ON OBJECT::dbo.core_schema_current(singleton) FROM "
                        + account,
                        "object authority",
                    ),
                    (
                        "GRANT ALTER ON SCHEMA::dbo TO " + account,
                        "REVOKE ALTER ON SCHEMA::dbo FROM " + account,
                        "schema mutation authority",
                    ),
                    (
                        "ALTER ROLE db_datawriter ADD MEMBER " + account,
                        "ALTER ROLE db_datawriter DROP MEMBER " + account,
                        "database maintenance authority",
                    ),
                ):
                    execute(operator, grant)
                    try:
                        with self.assertRaisesRegex(CoreStorageUnavailable, message):
                            privileges.require_runtime_privileges(connection, self.runtime)
                    finally:
                        execute(operator, revoke)
                    privileges.require_runtime_privileges(connection, self.runtime)
                # Native evaluation remains the oracle for cases outside the
                # direct positive-grant profile, including column exceptions.
                for apply, undo in (
                    (
                        "GRANT UPDATE ON OBJECT::dbo.core_schema_current(singleton) TO public",
                        "REVOKE UPDATE ON OBJECT::dbo.core_schema_current(singleton) FROM public",
                    ),
                    (
                        "DENY UPDATE ON OBJECT::dbo.core_schema_current TO " + account,
                        "REVOKE UPDATE ON OBJECT::dbo.core_schema_current FROM " + account,
                    ),
                    (
                        "REVOKE SELECT ON OBJECT::dbo.events(id) FROM " + account,
                        "GRANT SELECT ON OBJECT::dbo.events TO " + account,
                    ),
                ):
                    execute(operator, apply)
                    try:
                        self.assertEqual(
                            privileges._privilege_inventory(connection),
                            privileges._privilege_inventory(connection, native=True),
                        )
                    finally:
                        execute(operator, undo)
                execute(operator, "CREATE VIEW unexpected_permission_view AS SELECT 1 AS value")
                try:
                    with self.assertRaisesRegex(CoreStorageUnavailable, "inventory"):
                        privileges.require_runtime_privileges(connection, self.runtime)
                finally:
                    execute(operator, "DROP VIEW unexpected_permission_view")
                privileges.require_runtime_privileges(connection, self.runtime)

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


class SQLServerResourceOwnershipTests(ResourceOwnershipEvidenceContract, SQLServerRestoreFixture):
    pass


class SQLServerConnectionOwnershipTests(SQLServerRestoreFixture):
    def test_warm_profiles_reset_escape_discard_and_shutdown(self):
        """One disposable native fixture exercises the ordinary owner lifetime."""
        from branespace.data_layer.sqlserver.database.statements import execute, row

        provider, connections = self.provider(), self.native.connections
        self.assertEqual(connections.state().owned, 0)
        reader = provider.preparation_reader()
        self.addCleanup(reader.close)
        handles = []
        for _ in range(2):
            with provider.session(readonly=True) as session, session.read_snapshot():
                handles.append(session._connection.native_for_validation())
                self.assertEqual(reader.observe_current().history.identity, self.identity)
                self.assertEqual(connections.state().active, 1)
                self.assertEqual(
                    row(session._connection, "SELECT @@LOCK_TIMEOUT AS value")["value"], 5000
                )
                execute(session._connection, "SET LOCK_TIMEOUT 17")
                old_history = session.history
                old_cursor_factory = session._connection.cursor
            with provider.session() as session, session.transaction():
                self.assertGreaterEqual(session.events.head_sequence(), 0)
            self.assertEqual(connections.state().owned, 3)
            self.assertEqual(connections.state().active, 0)
        self.assertIs(handles[0], handles[1])

        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                row(session._connection, "SELECT @@LOCK_TIMEOUT AS value")["value"], 5000
            )
            with self.assertRaises(TransactionScopeError):
                old_history.current()
            with self.assertRaises(TransactionScopeError):
                old_cursor_factory()

        # Raw exposure retires the transport but cannot certify the logical read.
        # Physical close is confirmed separately; no general reset is assumed.
        with (
            self.assertRaisesRegex(
                TransactionScopeError, r"^SQL Server storage cleanup is unconfirmed\.$"
            ),
            provider.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            escaped = session._connection.native_for_validation()
            cursor = session._connection.cursor()
            cursor.execute(
                "EXEC sys.sp_set_session_context @key=N'fixture_pool_state',@value=N'private'"
            )
            cursor.close()
        self.assertIs(session._fact_cleanup_receipt.confirmed, False)
        self.assertIs(escaped._physical_cleanup_receipt.confirmed, True)
        self.assertEqual(connections.state().active, 0)
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNot(session._connection.native_for_validation(), escaped)
            self.assertEqual(
                row(
                    session._connection,
                    "SELECT CASE WHEN SESSION_CONTEXT(N'fixture_pool_state') IS NULL "
                    "THEN 1 ELSE 0 END AS missing",
                )["missing"],
                1,
            )
            with self.assertRaises(TransactionScopeError):
                cursor.execute("SELECT 1")

        # Catching the inner identity failure cannot certify the logical read.
        with (
            self.assertRaisesRegex(
                TransactionScopeError, r"^SQL Server storage cleanup is unconfirmed\.$"
            ),
            provider.session(readonly=True) as session,
        ):
            retired = session._connection.native_for_validation()
            with self.assertRaises(TransactionScopeError), session.read_snapshot():
                execute(session._connection, "COMMIT TRANSACTION")
        self.assertIs(session._fact_cleanup_receipt.confirmed, False)
        self.assertIs(retired._physical_cleanup_receipt.confirmed, True)
        self.assertEqual(connections.state().active, 0)
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNot(session._connection.native_for_validation(), retired)
            self.assertEqual(session.history.current().identity, self.identity)

        reader.close()
        self.assertEqual(connections.state().active, 0)
        connections.close()
        self.assertTrue(connections.state().closed)
        self.assertEqual(connections.state().owned, 0)
        with self.assertRaises(CoreStorageUnavailable), provider.session(readonly=True):
            self.fail("Closed selected owner admitted native work")


class SQLServerMessageCardinalityTests(SQLServerRestoreFixture):
    def test_native_projection_covers_runtime_writers_and_atomic_rollback(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from tests.integration.relevance.performance.message_cardinality import (
            verify_native_projection,
        )

        result = verify_native_projection(
            self,
            dialect="sqlserver",
            runtime=lambda: open_connection(self.runtime),
            operator=lambda: open_connection(self.operator),
        )
        self.assertEqual(result["projection"], "verified")

    def test_old_snapshot_and_independent_writers_preserve_exact_cardinality(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute, row, rows
        from tests.integration.relevance.performance.message_cardinality import (
            verify_native_projection,
        )

        verify_native_projection(
            self,
            dialect="sqlserver",
            runtime=lambda: open_connection(self.runtime),
            operator=lambda: open_connection(self.operator),
        )
        statement = "SELECT eligible_count,projection_revision FROM conversation_relevance_state"
        with open_connection(self.runtime) as old_snapshot:
            execute(old_snapshot, "SET TRANSACTION ISOLATION LEVEL SNAPSHOT")
            execute(old_snapshot, "BEGIN TRANSACTION")
            before = row(old_snapshot, statement)
            messages = rows(
                old_snapshot,
                "SELECT message_id FROM conversation_relevance_messages ORDER BY message_id",
            )
            self.assertEqual(len(messages), 3)
            with open_connection(self.runtime) as writer:
                execute(
                    writer,
                    "UPDATE conversation_relevance_messages SET eligible=0 WHERE message_id=%(1)s",
                    (messages[0]["message_id"],),
                )
            self.assertEqual(row(old_snapshot, statement), before)
            execute(old_snapshot, "ROLLBACK TRANSACTION")
        with open_connection(self.runtime) as fresh:
            current = row(fresh, statement)
            self.assertEqual(current["eligible_count"], before["eligible_count"] - 1)
            self.assertEqual(current["projection_revision"], before["projection_revision"] + 1)
        start = Barrier(2)

        def mutate(message):
            with open_connection(self.runtime) as connection:
                start.wait(timeout=10)
                return execute(
                    connection,
                    "UPDATE conversation_relevance_messages SET eligible=0 WHERE message_id=%(1)s",
                    (message["message_id"],),
                )

        with ThreadPoolExecutor(max_workers=2) as writers:
            self.assertEqual(list(writers.map(mutate, messages[1:])), [1, 1])
        with open_connection(self.runtime) as final:
            observed = row(final, statement)
            self.assertEqual(observed["eligible_count"], 0)
            self.assertEqual(observed["projection_revision"], current["projection_revision"] + 2)
            self.assertEqual(
                row(
                    final,
                    "SELECT COUNT_BIG(*) AS n FROM conversation_relevance_messages WHERE eligible=1",
                ),
                {"n": 0},
            )


class SQLServerMessageCardinalityBackfillTests(SQLServerRestoreFixture):
    def setUp(self):
        # This case reconstructs the real prior schema on its own blank target.
        pass

    def test_forward_fact_heads_backfill_existing_grant_history_and_settings(self):
        import json
        from uuid import uuid4

        from branespace.data_layer.sqlserver.database import connection as connections
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.migrations import (
            load_migrations,
            run_forward_migrations,
        )
        from branespace.data_layer.sqlserver.database.schema import _claim, _initialization_lock
        from branespace.data_layer.sqlserver.database.statements import execute, row
        from branespace.data_layer.sqlserver.substrate.settings import _key
        from tests.support.substrate.sqlserver import initialize_fixture

        native = initialize_fixture(self, initialize=False)
        previous = tuple(item for item in load_migrations() if item.version < "0028.")
        derived = {
            "local_identity_fact_state",
            "scoped_grant_fact_state",
            "scoped_grant_invalid_state",
            "settings_fact_state",
        }
        selector = {
            "caller_plugin_id": "fixture." + "ż𝄞" * 5000,
            "capability_name": "fixture.effect",
            "risk_class": "low",
            "authority_scope_schema_id": "fixture.scope.v1",
            "authority_scope_digest": "sha256:" + "a" * 64,
        }
        coordinate = ("fixture", "backfill", "value")
        with (
            open_connection(native.owner, namespace_required=False) as connection,
            _initialization_lock(connection, native.owner.namespace) as custody,
        ):
            _claim(connection, native.identity, previous)
            with patch.object(
                connections, "_SUBSTRATE_TABLES", connections._SUBSTRATE_TABLES - derived
            ):
                run_forward_migrations(
                    connection, require_custody=custody.require_held, migrations=previous
                )
            execute(
                connection,
                "INSERT INTO events(id,event_type,source,payload_json) "
                "VALUES(%(1)s,'kernel.permission.scoped_granted','wrong.source',%(2)s)",
                (str(uuid4()), json.dumps(selector)),
            )
            execute(
                connection,
                "INSERT INTO settings(coordinate_key,scope_key,document_key,scope_type,scope_id,"
                "setting_key,value_json) VALUES(%(1)s,%(2)s,%(3)s,%(4)s,%(5)s,%(6)s,'{}')",
                (
                    _key(coordinate),
                    _key(coordinate[:2]),
                    _key((coordinate[0], coordinate[2])),
                    *coordinate,
                ),
            )
            run_forward_migrations(connection, require_custody=custody.require_held)
            for table in ("local_identity_fact_state", "scoped_grant_invalid_state"):
                self.assertEqual(row(connection, "SELECT revision FROM " + table), {"revision": 0})
            self.assertEqual(
                row(connection, "SELECT caller_plugin_id,revision FROM scoped_grant_fact_state"),
                {"caller_plugin_id": selector["caller_plugin_id"], "revision": 0},
            )
            self.assertEqual(
                row(
                    connection,
                    "SELECT revision FROM settings_fact_state WHERE coordinate_key=%(1)s",
                    (_key(coordinate),),
                ),
                {"revision": 0},
            )
            execute(
                connection,
                "INSERT INTO events(id,event_type,source,payload_json) "
                "VALUES(%(1)s,'kernel.permission.scoped_revoked','wrong.source',%(2)s)",
                (str(uuid4()), json.dumps(selector)),
            )
            execute(
                connection,
                "UPDATE settings SET value_json='1' WHERE coordinate_key=%(1)s",
                (_key(coordinate),),
            )
            self.assertEqual(
                row(connection, "SELECT revision FROM scoped_grant_fact_state"), {"revision": 1}
            )
            self.assertEqual(
                row(
                    connection,
                    "SELECT revision FROM settings_fact_state WHERE coordinate_key=%(1)s",
                    (_key(coordinate),),
                ),
                {"revision": 1},
            )

    def test_forward_migration_backfills_existing_eligible_messages(self):
        from uuid import uuid4

        from branespace.data_layer.sqlserver.database import connection as connections
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.migrations import (
            load_migrations,
            run_forward_migrations,
        )
        from branespace.data_layer.sqlserver.database.schema import _claim, _initialization_lock
        from branespace.data_layer.sqlserver.database.statements import execute, row
        from branespace.data_layer.sqlserver.runtime.privileges import grant_runtime_access
        from tests.support.substrate.sqlserver import initialize_fixture

        native = initialize_fixture(self, initialize=False)
        previous = tuple(item for item in load_migrations() if item.version < "0027.")
        with (
            open_connection(native.owner, namespace_required=False) as connection,
            _initialization_lock(connection, native.owner.namespace) as custody,
        ):
            _claim(connection, native.identity, previous)
            with patch.object(
                connections,
                "_SUBSTRATE_TABLES",
                connections._SUBSTRATE_TABLES
                - {
                    "conversation_relevance_state",
                    "local_identity_fact_state",
                    "scoped_grant_fact_state",
                    "scoped_grant_invalid_state",
                    "settings_fact_state",
                },
            ):
                run_forward_migrations(
                    connection, require_custody=custody.require_held, migrations=previous
                )
            execute(
                connection,
                "INSERT INTO events(id,event_type,source,payload_json) "
                "VALUES(%(1)s,'test.counter.backfill','test','{}')",
                (str(uuid4()),),
            )
            event = row(connection, "SELECT MAX(sequence) AS n FROM events")["n"]
            for eligible in (1, 0, 1):
                execute(
                    connection,
                    "INSERT INTO conversation_relevance_messages "
                    "VALUES(%(1)s,%(2)s,%(3)s,%(4)s,'user',%(5)s,%(6)s,%(7)s)",
                    (str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64, eligible, event, event),
                )
            self.assertEqual(
                row(
                    connection,
                    "SELECT COUNT_BIG(*) AS n FROM conversation_relevance_messages WHERE eligible=1",
                ),
                {"n": 2},
            )
            run_forward_migrations(connection, require_custody=custody.require_held)
            self.assertEqual(
                row(
                    connection,
                    "SELECT eligible_count,projection_revision FROM conversation_relevance_state",
                ),
                {"eligible_count": 2, "projection_revision": 0},
            )
            grant_runtime_access(connection, native.runtime)
        with open_connection(native.runtime) as connection:
            execute(connection, "BEGIN TRANSACTION")
            execute(connection, "UPDATE conversation_relevance_messages SET eligible=0")
            self.assertEqual(
                row(
                    connection,
                    "SELECT eligible_count,projection_revision FROM conversation_relevance_state",
                ),
                {"eligible_count": 0, "projection_revision": 1},
            )
            execute(connection, "ROLLBACK TRANSACTION")


class SQLServerNotificationProjectionTests(SQLServerRestoreFixture):
    def test_actual_notification_ports_counts_rollback_and_protected_state(self):
        from pyodbc import Error

        from branespace.data_layer.sqlserver.database.statements import execute, rows
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )
        from tests.integration.substrate.status.notification_projection import (
            verify_notification_projection,
        )

        verify_notification_projection(
            self,
            self.provider(),
            lambda session, sql: execute(session._connection, sql),
            lambda session, sql: rows(session._connection, sql),
            (Error, ConversationStorageError, TransactionRollbackOutcomeUnknownError),
        )

    def test_dismissed_history_does_not_expand_empty_or_one_item_page_work(self):
        import json
        from contextlib import nullcontext

        from branespace.data_layer.sqlserver.database.statements import row
        from branespace.kernel.domain.substrate.notifications import NotificationDraft
        from branespace.kernel.services.status.notifications import NotificationService

        class RollbackVisibleNotice(Exception):
            pass

        metrics = []
        with self.provider().session() as session:
            service = NotificationService(
                session.notifications, session.events, session.branes, session.relations, session
            )

            def publish(key, scope):
                return service.publish(
                    NotificationDraft(
                        source_kind="kernel",
                        source_id="notification.native.work",
                        source_key=key,
                        title="Native notice",
                        body="Bounded local projection.",
                        severity="info",
                        evidence=(),
                    ),
                    scope=scope,
                )

            def sample(*, writer=False, **options):
                with nullcontext() if writer else session.read_snapshot():
                    sql = "SELECT logical_reads FROM sys.dm_exec_sessions WHERE session_id=@@SPID"
                    before = row(session._connection, sql)["logical_reads"]
                    page = service.list_page(limit=1, **options)
                    reads = row(session._connection, sql)["logical_reads"] - before
                return page, reads

            count = 0
            for target in (0, 32, 512):
                with session.transaction() as scope:
                    for number in range(count, target):
                        notice = publish(str(number), scope)
                        service.dismiss(notice.notification_id, scope=scope)
                count = target
                stages = {}
                for label, options in (("inbox", {}), ("unread", {"attention_filter": "unread"})):
                    sample(**options)  # Separate parse/plan warmup from three work samples.
                    readings = []
                    for _ in range(3):
                        page, reads = sample(**options)
                        self.assertEqual(page.items, ())
                        readings.append(reads)
                    stages[label] = readings
                with self.assertRaises(RollbackVisibleNotice), session.transaction() as scope:
                    visible = publish("visible-" + str(target), scope)
                    sample(writer=True)
                    readings = []
                    for _ in range(3):
                        page, reads = sample(writer=True)
                        self.assertEqual(page.items, (visible,))
                        self.assertFalse(page.has_more)
                        readings.append(reads)
                    stages["occupied"] = readings
                    raise RollbackVisibleNotice
                metrics.append({"dismissed": target, "samples": stages})
        print("SQLServer notification page work " + json.dumps(metrics), flush=True)
        for window in metrics[1:3]:
            for label in ("inbox", "unread", "occupied"):
                self.assertLessEqual(
                    max(window["samples"][label]), min(metrics[0]["samples"][label]) + 32
                )
