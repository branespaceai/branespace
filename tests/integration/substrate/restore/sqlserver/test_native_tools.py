"""Native SQL Server database recovery in an explicitly owned disposable database."""

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.data_layer.sqlserver.runtime import archive
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.substrate.restore.sqlserver import test_core_storage as core_tests
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE


def disposable_profile(test):
    """Use this rehearsal's current schema without repinning release evidence."""
    from branespace.data_layer.sqlserver.database import catalog
    from branespace.data_layer.sqlserver.database.connection import open_connection
    from branespace.data_layer.sqlserver.extensions.record_recovery import admitted_catalog
    from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork

    directory = Path(test.enterContext(tempfile.TemporaryDirectory()))
    with (
        open_connection(test.operator) as connection,
        SQLServerUnitOfWork(connection, readonly=True).read_snapshot(),
    ):
        expected = catalog.catalog_profile(admitted_catalog(connection))
    (directory / "fingerprint_profile.json").write_text(json.dumps(expected))
    real_files = catalog.resources.files
    test.enterContext(
        patch.object(
            catalog.resources,
            "files",
            side_effect=lambda package: (
                directory
                if package == "branespace.data_layer.sqlserver.database"
                else real_files(package)
            ),
        )
    )


def publish_native_record(provider, request, declaration, document):
    """Create a canonical record and its native field rows in the same transaction."""
    from branespace.app.services.governance.identity.local import (
        initialize_local_identity_in_session,
    )
    from branespace.data_layer.common.domain_record_fields.layout import compile_record_layout
    from branespace.data_layer.common.domain_record_fields.rows import content_identity
    from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
    from branespace.kernel.domain.domain_records.storage import (
        RecordVersion,
    )
    from branespace.kernel.domain.governance.identity import PrincipalScope
    from branespace.kernel.services.branes.resource_ownership import record_resource_ownership
    from branespace.kernel.services.branes.service import BraneRegistryService

    layout = compile_record_layout(request.plugin_id, declaration)
    with provider.session() as session, session.transaction() as scope:
        identity = initialize_local_identity_in_session(session, scope=scope)
        principal = PrincipalScope(identity.principal_id, identity.private_space_id)
        registry = BraneRegistryService(
            branes=session.branes,
            relations=session.relations,
            events=session.events,
            transactions=session.transactions,
        )
        record = registry.create_brane_in_current_transaction(
            scope=scope,
            brane_type=declaration.stable_brane_type,
            actor_id=principal.principal_id,
        )
        record_resource_ownership(
            registry=registry,
            ownership=session.ownership,
            transaction_scope=scope,
            principal_scope=principal,
            resource_id=record.id,
            actor_id=principal.principal_id,
        )
        version = registry.create_brane_in_current_transaction(
            scope=scope,
            brane_type=declaration.version_brane_type,
            actor_id=principal.principal_id,
        )
        session.structured_content.publish(
            brane_id=version.id,
            schema_id=declaration.record_schema_id,
            scope=scope,
            content=canonical_json_bytes(
                {"record_schema_id": declaration.record_schema_id, "value": document}
            ),
        )
        event = session.events.append(
            event_type=declaration.created_event_type,
            actor_id=principal.principal_id,
            source="fixture.native",
            payload={"record_id": record.id},
        )
        key = RecordVersion(record.id, 1, version.id, content_identity(layout, document), event.id)
        session.record_fields.for_private_scope(principal).publish(
            request=request,
            record_type_id=declaration.record_type_id,
            version=key,
            document=document,
            scope=scope,
        )
    return principal, key


@unittest.skipUnless(SQLSERVER_AVAILABLE, "requires disposable SQL Server and native media")
class SQLServerNativeToolRecoveryTests(core_tests.SQLServerNativeRecoveryTests):
    def setUp(self):
        from tests.support.substrate.sqlserver import provision_recovery_workspace

        super().setUp()
        provision_recovery_workspace(self, self.native)
        disposable_profile(self)

    def test_message_cardinality_and_triggers_survive_native_replacement(self):
        self._replace_counter_archive()

    def _replace_counter_archive(self, *, before_restore=None):
        from dataclasses import replace

        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute, row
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
        with open_connection(self.operator) as connection:
            before = row(connection, statement)
        history, namespace, departed = self.prepare()
        from tests.support.substrate.sqlserver import private_archive_directory

        path = private_archive_directory(self) / "counter.archive"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            backup = archive.export_core(snapshot, path)
        with open_connection(self.operator) as connection:
            execute(connection, "UPDATE conversation_relevance_messages SET eligible=0")
            self.assertEqual(row(connection, statement)["eligible_count"], 0)
        if before_restore is not None:
            before_restore()
        transition = replace(
            self.transition(history, departed),
            backup_digest=backup.archive_digest,
            fingerprint_digest=backup.fingerprint.digest,
            backup_event_id=backup.fingerprint.event_id,
            backup_event_sequence=backup.fingerprint.event_sequence,
        )
        # Maintenance retires ordinary owners before replacing the whole
        # database; even an idle runtime handle prevents exclusive RESTORE.
        self.native.connections.close()
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with archive.prepare_replacement(
                lease,
                archive_path=path,
                expected_archive_digest=backup.archive_digest,
                expected_fingerprint=backup.fingerprint,
            ) as prepared:
                self.assertEqual(prepared.replace(), backup.fingerprint)
            with lease.transaction() as (_session, scope):
                current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        with open_connection(self.runtime) as connection:
            self.assertEqual(row(connection, statement), before)
            execute(connection, "BEGIN TRANSACTION")
            execute(connection, "UPDATE conversation_relevance_messages SET eligible=0")
            changed = row(connection, statement)
            self.assertEqual(changed["eligible_count"], 0)
            self.assertEqual(changed["projection_revision"], before["projection_revision"] + 1)
            execute(connection, "ROLLBACK TRANSACTION")
            self.assertEqual(row(connection, statement), before)

    def test_fact_heads_and_future_triggers_survive_native_replacement(self):
        from tests.integration.relevance.performance.test_sqlserver_fact_revisions import (
            verify_archived_fact_heads,
        )

        verify_archived_fact_heads(self, restore=self._replace_counter_archive)

    def test_intake_and_notifications_survive_native_replacement(self):
        from tests.integration.substrate.restore.sqlserver.test_json_keys import (
            verify_archived_intake_and_notifications,
        )

        verify_archived_intake_and_notifications(self, restore=self._replace_counter_archive)

    def test_native_rows_preserve_computed_values_unicode_nulls_and_large_binary(self):
        from decimal import Decimal

        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute, execute_many, rows

        with open_connection(self.operator) as connection:
            execute(
                connection,
                "CREATE TABLE native_backup_probe (id BIGINT IDENTITY(7,3) PRIMARY KEY,"
                "body NVARCHAR(MAX), payload VARBINARY(MAX), amount DECIMAL(28,12), measure FLOAT,"
                "label NVARCHAR(64), derived AS CONVERT(VARBINARY(32),HASHBYTES('SHA2_256',payload)) PERSISTED)",
            )
            execute_many(
                connection,
                "INSERT INTO native_backup_probe(body,payload,amount,measure,label) "
                "VALUES (%(1)s,%(2)s,%(3)s,%(4)s,%(5)s)",
                [
                    (
                        "Unicode 🧠\n",
                        b"s" * (2 * 1024 * 1024),
                        Decimal("123456789.000000000007"),
                        1.25,
                        None,
                    ),
                    ("", b"", Decimal("-0.000000000003"), -1.5, ""),
                    (None, None, None, None, None),
                ],
            )
            before = rows(connection, "SELECT * FROM native_backup_probe ORDER BY id")
            with (
                archive.shared_media(self.operator.backup_media) as shared,
                shared.create() as media,
            ):
                files = archive._logical(archive._files(connection))
                workspace, targets = archive._workspace(connection)
                archive._backup(connection, self.operator.database, media, time.monotonic() + 30)
                execute(connection, "DELETE FROM native_backup_probe")
                archive._restore(
                    connection, workspace, media, files, targets, time.monotonic() + 30
                )
                media.remove()
            self.assertEqual(
                rows(connection, "SELECT * FROM native_backup_probe ORDER BY id"), before
            )
            execute(connection, "INSERT INTO native_backup_probe(label) VALUES ('after')")
            self.assertEqual(
                rows(connection, "SELECT id FROM native_backup_probe ORDER BY id")[-1]["id"], 16
            )

    def test_recovery_refuses_an_unrelated_schema_in_the_core_database(self):
        from contextlib import closing

        import pyodbc

        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.runtime.privileges import (
            require_maintenance_privileges,
        )

        stage = Path(os.environ["BRANESPACE_TEST_SQLSERVER_FIXTURE"])
        password = (stage / "admin-password").read_text()
        dsn = (
            "DRIVER={ODBC Driver 18 for SQL Server};SERVER=tcp:127.0.0.1,"
            + str(self.operator.port)
            + ";DATABASE="
            + self.operator.database
            + ";UID=sa;PWD={"
            + password.replace("}", "}}")
            + "};HostnameInCertificate=localhost;Encrypt=strict;TrustServerCertificate=no;ConnectRetryCount=0"
        )
        with closing(pyodbc.connect(dsn, autocommit=True, timeout=5)) as admin:
            with closing(admin.cursor()) as cursor:
                cursor.execute("CREATE SCHEMA cohost AUTHORIZATION dbo")
                cursor.execute(
                    "CREATE TABLE cohost.sentinel (id BIGINT PRIMARY KEY,value NVARCHAR(40))"
                )
                cursor.execute("INSERT INTO cohost.sentinel VALUES (1,'unrelated data')")
            with (
                open_connection(self.operator) as connection,
                self.assertRaisesRegex(CoreStorageUnavailable, "unrelated schema"),
            ):
                require_maintenance_privileges(connection, self.runtime)
            with closing(admin.cursor()) as cursor:
                self.assertEqual(
                    cursor.execute("SELECT value FROM cohost.sentinel").fetchone()[0],
                    "unrelated data",
                )

    def test_completed_restore_with_lost_ack_is_inspected_without_replay(self):
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
        from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError

        history, namespace, departed = self.prepare()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "core.zip"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            artifact = archive.export_core(snapshot, path)
        native_restore = archive._restore
        replacements = []

        def lose_final_ack(*args, **kwargs):
            native_restore(*args, **kwargs)
            replacements.append(args[1])
            raise OSError("synthetic completed-replacement acknowledgement loss")

        with (
            namespace.restoration(expected_history=history, departed=departed) as lease,
            archive.prepare_replacement(
                lease,
                archive_path=path,
                expected_archive_digest=artifact.archive_digest,
                expected_fingerprint=artifact.fingerprint,
            ) as prepared,
            patch.object(archive, "_restore", side_effect=lose_final_ack),
        ):
            with self.assertRaises(archive.NativeRestoreOutcomeUnknown):
                prepared.replace()
            self.assertEqual(replacements, [self.operator.database])
            with self.assertRaises((CoreStorageUnavailable, NamespaceAdmissionError)):
                prepared.replace()
        with self.assertRaises((NamespaceAdmissionError, ConversationStorageError)):
            namespace.start_service()
        with (
            patch.object(archive, "_restore", side_effect=AssertionError("native replay")),
            namespace.restoration(
                expected_history=history, departed=departed, recovery=True
            ) as recovered,
        ):
            self.assertEqual(
                recovered.confirm_replacement(artifact.fingerprint), artifact.fingerprint
            )

    def test_unconfirmed_native_restore_keeps_runtime_closed_and_cannot_retry(self):
        from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError

        history, namespace, departed = self.prepare()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "core.zip"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            artifact = archive.export_core(snapshot, path)
        dispatched = []

        def unconfirmed(connection, database, *args, **kwargs):
            dispatched.append(database)
            raise OSError("synthetic unconfirmed native replacement")

        with (
            namespace.restoration(expected_history=history, departed=departed) as lease,
            archive.prepare_replacement(
                lease,
                archive_path=path,
                expected_archive_digest=artifact.archive_digest,
                expected_fingerprint=artifact.fingerprint,
            ) as prepared,
            patch.object(archive, "_restore", side_effect=unconfirmed),
        ):
            with self.assertRaises(archive.NativeRestoreOutcomeUnknown):
                prepared.replace()
            self.assertEqual(dispatched, [self.operator.database])
            with self.assertRaises((CoreStorageUnavailable, NamespaceAdmissionError)):
                prepared.replace()
        with self.assertRaises((CoreStorageUnavailable, NamespaceAdmissionError)):
            namespace.start_service()

    def test_native_plugin_fields_restore_without_plugin_sources(self):
        from dataclasses import replace

        from branespace.data_layer.sqlserver.substrate.content import (
            SQLServerStructuredContentStore,
        )
        from branespace.data_layer.sqlserver.transactions.ownership import (
            SQLServerRuntimeConnections,
        )
        from branespace.kernel.domain.domain_records.storage import (
            RecordSchemaRequest,
        )
        from tests.support.substrate.sqlserver import private_archive_directory
        from tests.unit.extensions.test_native_record_fields import (
            PLUGIN,
            record_declaration,
            sample_document,
        )

        declaration = record_declaration()
        request = RecordSchemaRequest(PLUGIN, "1.0.0", "sha256:" + "a" * 64, None, (declaration,))
        self.namespace.drain()
        with self.namespace.maintenance() as custody:
            receipt = custody.prepare_record_schema(request)
        history = self.enroll()
        provider = self.provider(history)
        document = sample_document()
        principal, key = publish_native_record(provider, request, declaration, document)
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        path = private_archive_directory(self) / "records.zip"
        with (
            namespace.capture(expected_history=history, departed=departed) as capture,
            capture.snapshot() as snapshot,
        ):
            artifact = archive.export_core(snapshot, path)
        self.assertTrue(
            any(
                name.startswith("dr_") and count
                for name, count in artifact.fingerprint.table_counts
            )
        )
        transition = replace(
            self.transition(history, departed),
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
            backup_event_id=artifact.fingerprint.event_id,
            backup_event_sequence=artifact.fingerprint.event_sequence,
        )
        self.native.connections.close()
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with archive.prepare_replacement(
                lease,
                archive_path=path,
                expected_archive_digest=artifact.archive_digest,
                expected_fingerprint=artifact.fingerprint,
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_session, scope):
                current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        resources = SQLServerRuntimeConnections(
            self.runtime, expected_revision=self.revision, expected_history=current
        )
        self.addCleanup(resources.close)
        restored_provider = replace(self.provider(current), connections=resources)
        with (
            restored_provider.session(readonly=True) as session,
            session.read_snapshot(),
            patch.object(
                SQLServerStructuredContentStore,
                "read",
                side_effect=AssertionError("document fallback"),
            ),
        ):
            self.assertEqual(session.record_fields.require_prepared(request), receipt)
            restored = session.record_fields.for_private_scope(principal).read(
                request=request, record_type_id=declaration.record_type_id, version=key.key
            )
            self.assertEqual(dict(restored), document)


class NativeSQLServerCommandTests(unittest.TestCase):
    def connection(self, result_sets=()):
        from unittest.mock import MagicMock

        native = SimpleNamespace(timeout=17)
        cursor = MagicMock()
        sets = iter(result_sets)

        def advance():
            current = next(sets, False)
            cursor.description = None if current is None or current is False else ("diagnostic",)
            cursor.__iter__.side_effect = lambda: iter(current or ())
            return current is not False

        cursor.execute.side_effect = lambda *_: advance()
        cursor.nextset.side_effect = advance
        return SimpleNamespace(_native=native, cursor=lambda: cursor), cursor

    def test_all_result_sets_are_consumed_before_closing_native_command(self):
        connection, cursor = self.connection((None, [(1,)], None, [(2,)]))
        self.assertEqual(
            archive._command(connection, "synthetic native command", deadline=time.monotonic() + 5),
            ((1,), (2,)),
        )
        self.assertEqual(cursor.nextset.call_count, 4)
        cursor.close.assert_called_once()
        self.assertEqual(connection._native.timeout, 17)

    def test_parameters_stay_bound_and_native_timeout_is_scoped(self):
        connection, cursor = self.connection()
        observed = []

        def execute(*arguments):
            observed.append((arguments, connection._native.timeout))

        cursor.execute.side_effect = execute
        cursor.description = None
        cursor.nextset.return_value = False
        cursor.nextset.side_effect = None
        private = "synthetic private path'; another statement"
        archive._command(
            connection, "BACKUP %(path)s", {"path": private}, deadline=time.monotonic() + 5
        )
        self.assertEqual(observed[0][0], ("BACKUP ?", private))
        self.assertGreaterEqual(observed[0][1], 1)
        self.assertLessEqual(observed[0][1], 5)
        self.assertEqual(connection._native.timeout, 17)

    def test_expired_deadline_dispatches_nothing(self):
        connection, cursor = self.connection()
        with self.assertRaisesRegex(CoreStorageUnavailable, "deadline"):
            archive._command(connection, "must not dispatch", deadline=time.monotonic() - 1)
        cursor.execute.assert_not_called()
        self.assertEqual(connection._native.timeout, 17)

    def test_excessive_native_diagnostics_are_bounded_and_cursor_is_closed(self):
        connection, cursor = self.connection(([(i,) for i in range(129)],))
        with self.assertRaisesRegex(CoreStorageUnavailable, "unexpected results"):
            archive._command(connection, "synthetic verification", deadline=time.monotonic() + 5)
        cursor.close.assert_called_once()
        self.assertEqual(connection._native.timeout, 17)

    def test_driver_failure_never_discloses_statement_paths_or_credentials(self):
        connection, cursor = self.connection()
        cursor.execute.side_effect = archive.pyodbc.Error(
            "42000", "[SQL Server]synthetic-private-credential-and-path (3201) (SQLExecDirectW)"
        )
        with self.assertRaises(CoreStorageUnavailable) as failed:
            archive._command(connection, "synthetic-private-query", deadline=time.monotonic() + 5)
        self.assertNotIn("synthetic-private", str(failed.exception))
        self.assertIn("3201", str(failed.exception))
        cursor.close.assert_called_once()
        self.assertEqual(connection._native.timeout, 17)


@unittest.skipUnless(SQLSERVER_AVAILABLE, "requires an owned disposable SQL Server fixture")
class SQLServerDatabaseBackupFeasibilityTests(unittest.TestCase):
    """Native whole-database operations with preprovisioned, limited ownership."""

    def test_native_backup_and_restore_need_no_server_wide_restore_role(self):
        import secrets
        from contextlib import closing

        import pyodbc

        stage = Path(os.environ["BRANESPACE_TEST_SQLSERVER_FIXTURE"])
        port = json.loads((stage / "ready.json").read_text())["port"]
        suffix = secrets.token_hex(6)
        source, workspace, unrelated = (f"brane_{kind}_{suffix}" for kind in ("src", "ws", "other"))
        owner, runtime = (f"brane_{kind}_{suffix}" for kind in ("owner", "runtime"))
        passwords = {
            "sa": (stage / "admin-password").read_text(),
            owner: "Aa1!" + secrets.token_urlsafe(28),
            runtime: "Aa1!" + secrets.token_urlsafe(28),
        }
        created_databases, created_logins = [], []

        def connect(user, database="master"):
            connection = pyodbc.connect(
                "DRIVER={ODBC Driver 18 for SQL Server};SERVER=tcp:127.0.0.1,"
                + str(port)
                + ";UID="
                + user
                + ";PWD={"
                + passwords[user].replace("}", "}}")
                + "};DATABASE="
                + database
                + ";HostnameInCertificate=localhost;Encrypt=strict;"
                "TrustServerCertificate=no;ConnectRetryCount=0",
                autocommit=True,
                timeout=5,
            )
            connection.timeout = 60
            return connection

        def command(connection, statement):
            with closing(connection.cursor()) as cursor:
                cursor.execute(statement)
                results = []
                while True:
                    if cursor.description is not None:
                        results.extend(tuple(row) for row in cursor.fetchall())
                    if not cursor.nextset():
                        return results

        def cleanup():
            with closing(connect("sa")) as connection:
                for name in reversed(created_databases):
                    command(
                        connection,
                        f"ALTER DATABASE [{name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE",
                    )
                    command(connection, f"DROP DATABASE [{name}]")
                for name in reversed(created_logins):
                    command(connection, f"DROP LOGIN [{name}]")

        self.addCleanup(cleanup)
        with closing(connect("sa")) as connection:
            for name in (source, workspace, unrelated):
                command(connection, f"CREATE DATABASE [{name}]")
                created_databases.append(name)
            for name in (owner, runtime):
                command(
                    connection,
                    f"CREATE LOGIN [{name}] WITH PASSWORD='{passwords[name]}',CHECK_POLICY=ON",
                )
                created_logins.append(name)
            for name in (source, workspace):
                command(connection, f"ALTER AUTHORIZATION ON DATABASE::[{name}] TO [{owner}]")
            command(
                connection,
                f"USE [{unrelated}]; CREATE TABLE dbo.sentinel (id INT PRIMARY KEY); INSERT dbo.sentinel VALUES(7)",
            )

        with closing(connect(owner, source)) as connection:
            command(
                connection,
                "CREATE TABLE dbo.native_rows (id INT PRIMARY KEY, body NVARCHAR(100), embedding VECTOR(3))",
            )
            command(
                connection,
                "CREATE TABLE dbo.native_children (id INT PRIMARY KEY, "
                "parent_id INT NOT NULL REFERENCES dbo.native_rows(id))",
            )
            command(connection, "CREATE TABLE dbo.native_audit (id INT)")
            command(
                connection,
                "CREATE TRIGGER native_changed ON dbo.native_rows AFTER UPDATE "
                "AS INSERT dbo.native_audit SELECT id FROM inserted",
            )
            command(
                connection,
                "CREATE VIEW dbo.native_view AS SELECT id,body,embedding FROM dbo.native_rows",
            )
            command(
                connection,
                "INSERT dbo.native_rows VALUES(1,N'Synthetic native backup',CAST('[1,2,3]' AS VECTOR(3))); "
                "INSERT dbo.native_children VALUES(2,1)",
            )
            command(
                connection,
                f"CREATE USER [{runtime}] FOR LOGIN [{runtime}]; GRANT SELECT ON dbo.native_view TO [{runtime}]",
            )
            with closing(connection.cursor()) as cursor:
                permissions = cursor.execute(
                    "SELECT IS_SRVROLEMEMBER('sysadmin'),IS_SRVROLEMEMBER('dbcreator'),"
                    "HAS_PERMS_BY_NAME(NULL,NULL,'CREATE ANY DATABASE'),USER_NAME()"
                ).fetchone()
                self.assertEqual(tuple(permissions), (0, 0, 0, "dbo"))
            media = f"/var/opt/mssql/data/brane_native_{suffix}.bak"
            command(
                connection,
                f"BACKUP DATABASE [{source}] TO DISK=N'{media}' WITH COPY_ONLY,CHECKSUM,INIT",
            )
        print("SQLSERVER_NATIVE_DATABASE_BACKUP_CREATED", flush=True)

        with closing(connect(runtime, source)) as connection, self.assertRaises(pyodbc.Error):
            command(
                connection,
                f"BACKUP DATABASE [{source}] TO DISK=N'{media}.denied' WITH COPY_ONLY,CHECKSUM",
            )
        with closing(connect(owner)) as connection:
            with self.assertRaises(pyodbc.Error):
                command(connection, f"CREATE DATABASE [brane_ungranted_{suffix}]")
            with self.assertRaises(pyodbc.Error):
                command(
                    connection,
                    f"RESTORE DATABASE [{unrelated}] FROM DISK=N'{media}' WITH REPLACE,CHECKSUM",
                )
            try:
                command(connection, f"RESTORE VERIFYONLY FROM DISK=N'{media}' WITH CHECKSUM")
                verify_only_allowed = True
            except pyodbc.Error:
                verify_only_allowed = False
            command(
                connection,
                f"RESTORE DATABASE [{workspace}] FROM DISK=N'{media}' WITH REPLACE,CHECKSUM,RESTRICTED_USER,"
                f"MOVE N'{source}' TO N'/var/opt/mssql/data/{workspace}.mdf',"
                f"MOVE N'{source}_log' TO N'/var/opt/mssql/data/{workspace}_log.ldf'",
            )
            self.assertEqual(
                command(connection, f"DBCC CHECKDB([{workspace}]) WITH NO_INFOMSGS,ALL_ERRORMSGS"),
                [],
            )
        print("SQLSERVER_NATIVE_WORKSPACE_RESTORED_WITH_CHECKSUM", flush=True)
        with self.assertRaises(pyodbc.Error), closing(connect(runtime, workspace)):
            self.fail("Runtime entered the restricted recovery workspace")
        with (
            closing(connect(owner, workspace)) as connection,
            closing(connection.cursor()) as cursor,
        ):
            recovered = cursor.execute(
                "SELECT id,body,VECTOR_DISTANCE('euclidean',embedding,CAST('[1,2,3]' AS VECTOR(3))) "
                "FROM dbo.native_view"
            ).fetchone()
            self.assertEqual(tuple(recovered), (1, "Synthetic native backup", 0.0))
            self.assertEqual(
                cursor.execute("SELECT parent_id FROM dbo.native_children").fetchone()[0], 1
            )
            with self.assertRaises(pyodbc.Error):
                command(connection, "INSERT dbo.native_children VALUES(3,999)")
            command(
                connection, "UPDATE dbo.native_rows SET body=N'Native trigger active' WHERE id=1"
            )
            self.assertEqual(cursor.execute("SELECT id FROM dbo.native_audit").fetchone()[0], 1)
            access = cursor.execute(
                "SELECT user_access_desc FROM sys.databases WHERE database_id=DB_ID()"
            ).fetchone()[0]
            self.assertEqual(access, "RESTRICTED_USER")
        with (
            closing(connect("sa", unrelated)) as connection,
            closing(connection.cursor()) as cursor,
        ):
            self.assertEqual(cursor.execute("SELECT id FROM dbo.sentinel").fetchone()[0], 7)
        print(
            json.dumps(
                {
                    "qualified": False,
                    "passed": True,
                    "native_backup_restore": True,
                    "view_vector_foreign_key_trigger_preserved": True,
                    "restricted_workspace": True,
                    "runtime_backup_denied": True,
                    "server_wide_create_or_restore_role": False,
                    "unrelated_database_unchanged": True,
                    "verify_only_allowed": verify_only_allowed,
                    "media_transport": "server-local disposable fixture only",
                }
            ),
            flush=True,
        )

    def test_native_media_crosses_only_the_explicit_shared_directory(self):
        import hashlib
        import stat
        import subprocess
        from contextlib import ExitStack, closing
        from uuid import uuid4

        from branespace.data_layer.sqlserver.database.catalog import identifier
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.locks import admit_core_write, session_lock
        from branespace.data_layer.sqlserver.runtime.privileges import (
            _require_operator,
            recovery_database,
        )
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
        from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy
        from tests.support.substrate.sqlserver import initialize_fixture

        stage = Path(os.environ["BRANESPACE_TEST_SQLSERVER_FIXTURE"])
        ready = json.loads((stage / "ready.json").read_text())
        if not {"client_media_root", "server_media_root"} <= ready.keys():
            self.skipTest("requires explicitly shared disposable backup media")
        native = initialize_fixture(self, initialize=False)
        workspace = recovery_database(native.owner.database)
        source_name, workspace_name = map(identifier, (native.owner.database, workspace))

        def command(connection, statement, *parameters):
            with closing(connection.cursor()) as cursor:
                cursor.execute(statement, *parameters)
                found = []
                while True:
                    if cursor.description is not None:
                        found.extend(tuple(record) for record in cursor.fetchall())
                    if not cursor.nextset():
                        return found

        def cleanup():
            with closing(native.admin()) as admin:
                command(admin, "DROP DATABASE " + workspace_name)

        with closing(native.admin()) as admin:
            command(admin, "CREATE DATABASE " + workspace_name)
            self.addCleanup(cleanup)
            command(
                admin,
                "ALTER AUTHORIZATION ON DATABASE::" + workspace_name + " TO " + native.owner.user,
            )
            command(admin, "ALTER DATABASE " + workspace_name + " SET RESTRICTED_USER")
            files = command(
                admin,
                "SELECT type,physical_name FROM sys.master_files WHERE database_id=DB_ID(?) ORDER BY file_id",
                workspace,
            )
        self.assertEqual([item[0] for item in files], [0, 1])
        name = uuid4().hex + ".bak"
        shared = Path(ready["client_media_root"])
        server = ready["server_media_root"]
        with open_connection(native.owner, namespace_required=False) as connection:
            connection._native.timeout = 60
            _require_operator(connection)
            command(
                connection,
                "CREATE TABLE dbo.native_media (id INT PRIMARY KEY, embedding VECTOR(3))",
            )
            command(connection, "INSERT dbo.native_media VALUES(7,CAST('[1,2,3]' AS VECTOR(3)))")
            command(
                connection,
                "CREATE VIEW dbo.native_media_view AS SELECT id,embedding FROM dbo.native_media",
            )
            logical = command(connection, "SELECT name FROM sys.database_files ORDER BY file_id")
            command(
                connection,
                "DECLARE @path NVARCHAR(4000)=?; BACKUP DATABASE "
                + source_name
                + " TO DISK=@path WITH COPY_ONLY,CHECKSUM,INIT",
                server + "/" + name,
            )
        original = shared / name
        observed = original.stat()
        self.assertEqual(observed.st_uid, 10001)
        self.assertEqual(observed.st_gid, 10002)
        self.assertEqual(observed.st_mode & 0o007, 0)
        self.assertGreater(observed.st_size, 1024 * 1024)

        # Core and SQL Server use different users. Only their explicit group can
        # traverse the shared directory; the retained ZIP is private to Core.
        private = Path(self.enterContext(tempfile.TemporaryDirectory()))
        os.chown(private, 10002, 10002)
        packed = private / "native.zip"
        returned = shared / (uuid4().hex + ".bak")
        code = r"""
import hashlib,json,os,stat,sys,zipfile
from pathlib import Path
source,packed,returned=map(Path,sys.argv[1:])
digest=hashlib.sha256()
with os.fdopen(os.open(source,os.O_RDONLY|os.O_NOFOLLOW),"rb") as stream:
    facts=os.fstat(stream.fileno())
    assert stat.S_ISREG(facts.st_mode) and facts.st_nlink==1 and facts.st_uid==10001
    with os.fdopen(os.open(packed,os.O_RDWR|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600),"w+b") as target:
        with zipfile.ZipFile(target,"w",compression=zipfile.ZIP_STORED,allowZip64=True) as archive:
            with archive.open("database.bak","w",force_zip64=True) as member:
                while chunk:=stream.read(1024*1024):
                    digest.update(chunk)
                    assert member.write(chunk)==len(chunk)
        target.flush();os.fsync(target.fileno())
with zipfile.ZipFile(packed) as archive:
    with archive.open("database.bak") as member:
        with os.fdopen(os.open(returned,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o640),"wb") as target:
            while chunk:=member.read(1024*1024):
                assert target.write(chunk)==len(chunk)
            target.flush();os.fsync(target.fileno())
print(json.dumps({"uid":os.getuid(),"bytes":facts.st_size,"sha256":digest.hexdigest()}))
"""
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", code, str(original), str(packed), str(returned)],
            user=10002,
            group=10002,
            extra_groups=[],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        copied = json.loads(result.stdout)
        self.assertEqual(copied["uid"], 10002)
        self.assertEqual(copied["bytes"], observed.st_size)
        self.assertEqual(packed.stat().st_uid, 10002)
        self.assertEqual(stat.S_IMODE(packed.stat().st_mode), 0o600)
        for path in (original, returned):
            with path.open("rb") as stream:
                self.assertEqual(
                    hashlib.file_digest(stream, "sha256").hexdigest(), copied["sha256"]
                )
        denied = subprocess.run(
            [sys.executable, "-I", "-B", "-c", "import sys;open(sys.argv[1],'rb')", str(returned)],
            user=10003,
            group=10003,
            extra_groups=[],
            capture_output=True,
            timeout=10,
        )
        self.assertNotEqual(denied.returncode, 0)
        self.assertIn(b"PermissionError", denied.stderr)
        with (
            open_connection(native.owner, namespace_required=False) as connection,
            ExitStack() as held,
        ):
            connection._native.timeout = 60
            _require_operator(connection)
            exclusion = held.enter_context(session_lock(connection, "dbo", "initialization"))
            with open_connection(native.runtime, namespace_required=False) as writer:
                command(writer, "BEGIN TRANSACTION")
                try:
                    with self.assertRaises(TransactionAdmissionBusy):
                        admit_core_write(writer, "dbo", defer_unstarted=True)
                finally:
                    command(writer, "ROLLBACK TRANSACTION")
            command(connection, "USE master")
            command(
                connection,
                "DECLARE @path NVARCHAR(4000)=?,@data NVARCHAR(128)=?,@data_path NVARCHAR(4000)=?,"
                "@log NVARCHAR(128)=?,@log_path NVARCHAR(4000)=?; RESTORE DATABASE "
                + workspace_name
                + " FROM DISK=@path WITH REPLACE,CHECKSUM,RESTRICTED_USER,"
                "MOVE @data TO @data_path,MOVE @log TO @log_path",
                server + "/" + returned.name,
                logical[0][0],
                files[0][1],
                logical[1][0],
                files[1][1],
            )
            command(connection, "USE " + workspace_name)
            self.assertEqual(
                command(
                    connection,
                    "SELECT id,VECTOR_DISTANCE('euclidean',embedding,CAST('[1,2,3]' AS VECTOR(3))) "
                    "FROM dbo.native_media_view",
                ),
                [(7, 0.0)],
            )
            self.assertEqual(
                command(
                    connection,
                    "DBCC CHECKDB(" + workspace_name + ") WITH NO_INFOMSGS,ALL_ERRORMSGS",
                ),
                [],
            )
            command(connection, "USE master")
            command(
                connection,
                "DECLARE @path NVARCHAR(4000)=?; RESTORE DATABASE "
                + source_name
                + " FROM DISK=@path WITH REPLACE,CHECKSUM,RESTRICTED_USER",
                server + "/" + returned.name,
            )
            exclusion.require_held()
            with (
                self.assertRaises(ConversationStorageError),
                open_connection(native.runtime, namespace_required=False),
            ):
                self.fail("Runtime entered native replacement before publication")
            command(connection, "USE " + source_name)
            self.assertEqual(command(connection, "SELECT id FROM dbo.native_media_view"), [(7,)])
            command(connection, "USE master")
            command(connection, "ALTER DATABASE " + source_name + " SET MULTI_USER")
        with open_connection(native.runtime, namespace_required=False) as writer:
            command(writer, "BEGIN TRANSACTION")
            try:
                admit_core_write(writer, "dbo", defer_unstarted=True)
            finally:
                command(writer, "ROLLBACK TRANSACTION")
        print(
            json.dumps(
                {
                    "qualified": False,
                    "native_media_roundtrip": True,
                    "control_lock_survived_database_replacement": True,
                    "server_uid": observed.st_uid,
                    "core_uid": copied["uid"],
                    "unrelated_user_denied": True,
                    "private_archive": True,
                    "bounded_stream_copy": True,
                    "native_view_and_vector_restored": True,
                    "server_wide_privilege_added": False,
                }
            ),
            flush=True,
        )
