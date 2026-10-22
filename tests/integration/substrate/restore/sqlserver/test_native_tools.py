"""Real Microsoft BCP recovery in an explicitly owned disposable database."""

import json
import os
import shutil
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
    from branespace.data_layer.domain_record_fields.layout import compile_record_layout
    from branespace.data_layer.domain_record_fields.rows import content_identity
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


@unittest.skipUnless(
    SQLSERVER_AVAILABLE and shutil.which("bcp"), "requires owned SQLServer and BCP"
)
class SQLServerNativeToolRecoveryTests(core_tests.SQLServerNativeRecoveryTests):
    def setUp(self):
        super().setUp()
        disposable_profile(self)

    def test_native_rows_preserve_computed_values_unicode_nulls_and_large_binary(self):
        from decimal import Decimal

        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute, execute_many, rows

        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = directory / "native.bcp"
        tools = archive._tools()
        table = "native_backup_probe"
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
            tools.transfer("out", self.operator, table, path, deadline=time.monotonic() + 30)
            execute(connection, "DELETE FROM native_backup_probe")
            tools.transfer("in", self.operator, table, path, deadline=time.monotonic() + 30)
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
        from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError

        history, namespace, departed = self.prepare()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "core.zip"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            artifact = archive.export_core(snapshot, path)
        native_execute = archive.execute
        commits = []

        def lose_final_ack(connection, statement, parameters=None):
            result = native_execute(connection, statement, parameters)
            if statement == "COMMIT TRANSACTION":
                commits.append(statement)
                if len(commits) == 2:
                    raise OSError("synthetic completed-replacement acknowledgement loss")
            return result

        with (
            namespace.restoration(expected_history=history, departed=departed) as lease,
            archive.prepare_replacement(
                lease,
                archive_path=path,
                expected_archive_digest=artifact.archive_digest,
                expected_fingerprint=artifact.fingerprint,
            ) as prepared,
            patch.object(archive, "execute", side_effect=lose_final_ack),
        ):
            with self.assertRaises(archive.NativeRestoreOutcomeUnknown):
                prepared.replace()
            self.assertEqual(len(commits), 2)
            with self.assertRaises((CoreStorageUnavailable, NamespaceAdmissionError)):
                prepared.replace()
        with self.assertRaises(NamespaceAdmissionError):
            namespace.start_service()
        with (
            patch.object(
                archive.SQLServerTools, "transfer", side_effect=AssertionError("native replay")
            ),
            namespace.restoration(
                expected_history=history, departed=departed, recovery=True
            ) as recovered,
        ):
            self.assertEqual(
                recovered.confirm_replacement(artifact.fingerprint), artifact.fingerprint
            )

    def test_partial_native_import_keeps_runtime_closed_and_cannot_retry(self):
        from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError

        history, namespace, departed = self.prepare()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "core.zip"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            artifact = archive.export_core(snapshot, path)
        imported = []
        native_transfer = archive.SQLServerTools.transfer

        def fail_import(tools, direction, destination, table, path, **kwargs):
            imported.append(table)
            native_transfer(tools, direction, destination, table, path, **kwargs)
            raise OSError("synthetic partial replacement")

        with (
            namespace.restoration(expected_history=history, departed=departed) as lease,
            archive.prepare_replacement(
                lease,
                archive_path=path,
                expected_archive_digest=artifact.archive_digest,
                expected_fingerprint=artifact.fingerprint,
            ) as prepared,
            patch.object(
                archive.SQLServerTools, "transfer", autospec=True, side_effect=fail_import
            ),
        ):
            with self.assertRaises(archive.NativeRestoreOutcomeUnknown):
                prepared.replace()
            self.assertEqual(len(imported), 1)
            with self.assertRaises((CoreStorageUnavailable, NamespaceAdmissionError)):
                prepared.replace()
        with self.assertRaises((CoreStorageUnavailable, NamespaceAdmissionError)):
            namespace.start_service()

    def test_native_plugin_fields_restore_without_plugin_sources(self):
        from dataclasses import replace

        from branespace.data_layer.sqlserver.substrate.content import (
            SQLServerStructuredContentStore,
        )
        from branespace.kernel.domain.domain_records.storage import (
            RecordSchemaRequest,
        )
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
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "records.zip"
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
        with (
            self.provider(current).session(readonly=True) as session,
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


class NativeSQLServerProcessTests(unittest.TestCase):
    def tools(self, code):
        tools = archive.SQLServerTools(Path(sys.executable))
        self.enterContext(
            patch.object(
                archive.SQLServerTools,
                "_command",
                side_effect=lambda arguments: [sys.executable, "-B", "-c", code, *arguments],
            )
        )
        return tools

    def test_password_uses_private_stdin_and_tls_identity_is_preserved(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        observed = directory / "observed.json"
        tools = self.tools(
            "import json,sys,os;from pathlib import Path;"
            f"Path({str(observed)!r}).write_text(json.dumps("
            "dict(arguments=sys.argv[1:],environment=dict(os.environ),password=sys.stdin.read())))"
        )
        password = "synthetic-only-password"
        destination = SimpleNamespace(
            host="db.example.invalid",
            port=1433,
            namespace="dbo",
            database="dedicated",
            user="core_operator",
            password=lambda: password,
            local_tcp=False,
            tls_server_name="db.example.invalid",
        )
        tools.transfer(
            "in", destination, "events", directory / "rows.bcp", deadline=time.monotonic() + 5
        )
        facts = json.loads(observed.read_text())
        self.assertEqual(facts["password"], password + "\n")
        self.assertNotIn(password, json.dumps(facts["arguments"]))
        self.assertNotIn(password, json.dumps(facts["environment"]))
        self.assertNotIn("-P", facts["arguments"])
        self.assertNotIn("-J", facts["arguments"])
        self.assertNotIn("-u", facts["arguments"])
        self.assertIn("-Ys", facts["arguments"])
        self.assertEqual(facts["arguments"][-4:], ["-H", destination.tls_server_name, "-E", "-k"])

    def test_native_failure_reports_codes_without_rows_or_credentials(self):
        tools = self.tools(
            'import sys;sys.stderr.write("NativeError = 1045 synthetic-private-content");sys.exit(2)'
        )
        with self.assertRaises(CoreStorageUnavailable) as failed:
            tools._run([], deadline=time.monotonic() + 5)
        self.assertIn("1045", str(failed.exception))
        self.assertNotIn("synthetic-private-content", str(failed.exception))

    def test_timed_out_child_is_terminated_and_reaped(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        pid_file = directory / "pid"
        tools = self.tools(
            "import os,time;from pathlib import Path;"
            f"Path({str(pid_file)!r}).write_text(str(os.getpid()));time.sleep(30)"
        )
        with self.assertRaises(CoreStorageUnavailable):
            tools._run([], deadline=time.monotonic() + 0.5)
        self.assertTrue(pid_file.exists())
        with self.assertRaises(ProcessLookupError):
            os.kill(int(pid_file.read_text()), 0)

    def test_transfer_output_is_discarded_and_metadata_is_bounded(self):
        tools = self.tools("import sys;sys.stdout.buffer.write(b'x'*20000)")
        self.assertEqual(tools._run([], deadline=time.monotonic() + 5), b"")
        with self.assertRaises(CoreStorageUnavailable):
            tools._run([], deadline=time.monotonic() + 5, metadata=True)

    def test_unsupported_password_input_is_refused_before_dispatch(self):
        tools = archive.SQLServerTools(Path(sys.executable))
        with patch.object(archive.subprocess, "Popen", side_effect=AssertionError("dispatched")):
            for password in ("", "line\nline", "line\rline", "zero\0byte"):
                with (
                    self.subTest(password=repr(password)),
                    self.assertRaises(CoreStorageUnavailable),
                ):
                    tools._run([], deadline=time.monotonic() + 5, password=password)

    def test_missing_tools_and_unsupported_native_versions_are_explicit(self):
        with (
            patch.object(archive.shutil, "which", return_value=None),
            self.assertRaisesRegex(CoreStorageUnavailable, "Install Microsoft BCP"),
        ):
            archive._tools()
        tools = archive.SQLServerTools(Path(sys.executable))
        with patch.object(archive.SQLServerTools, "_run", return_value=b"Version: 18.6.0002.1"):
            self.assertEqual(tools.version(deadline=time.monotonic() + 5), "18.6.0002.1")
        with (
            patch.object(archive.SQLServerTools, "_run", return_value=b"Version: 19.0.0.0"),
            self.assertRaises(CoreStorageUnavailable),
        ):
            tools.version(deadline=time.monotonic() + 5)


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
