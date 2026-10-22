"""SQL Server adapter selection, native TLS and password onboarding through HTTP."""

import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.integration.substrate.restore.native.setup import NativeSetupContract
from tests.support.substrate.sqlserver import (
    SQLSERVER_AVAILABLE,
    SQLSERVER_REQUIRED,
    initialize_fixture,
)


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerSetupTests(NativeSetupContract, unittest.TestCase):
    engine = "sqlserver"

    def setUp(self):
        self.native = initialize_fixture(self, initialize=False)

    def destination(self):
        owner, runtime = self.native.owner, self.native.runtime
        return {
            "host": owner.host,
            "port": owner.port,
            "database": owner.database,
            "namespace": owner.namespace,
            "operator_user": owner.user,
            "runtime_user": runtime.user,
            "tls_server_name": owner.tls_server_name,
            "transport": "tls",
        }

    def invalid_tls_destination(self):
        return self.destination() | {"tls_server_name": "wrong.invalid"}


class SQLServerSetupAvailabilityTests(unittest.TestCase):
    def test_missing_optional_driver_explains_unavailable_choices_and_keeps_sqlite_default(self):
        from branespace.app.runtime.storage_setup.profiles import setup_catalog
        from branespace.bootstrap.home.paths import ensure_home

        home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())).resolve())
        original = importlib.util.find_spec
        with patch(
            "branespace.app.runtime.storage_setup.profiles.importlib.util.find_spec",
            side_effect=lambda name: None if name == "pyodbc" else original(name),
        ):
            catalog = setup_catalog(home)
        choices = [p for p in catalog if p["engine"] == "sqlserver"]
        self.assertEqual(len(choices), 2)
        self.assertTrue(all(not p["available"] for p in choices))
        self.assertTrue(all("pyodbc" in p["unavailable_reason"] for p in choices))
        self.assertEqual([p["engine"] for p in catalog if p["is_default"]], ["sqlite"])

    @unittest.skipUnless(importlib.util.find_spec("pyodbc"), "requires optional ODBC binding")
    def test_missing_native_odbc_driver_explains_unavailable_choices(self):
        from branespace.app.runtime.storage_setup.profiles import setup_catalog
        from branespace.bootstrap.home.paths import ensure_home

        home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())).resolve())
        with patch(
            "branespace.data_layer.sqlserver.database.connection.pyodbc.drivers", return_value=[]
        ):
            choices = [p for p in setup_catalog(home) if p["engine"] == "sqlserver"]
        self.assertEqual(len(choices), 2)
        self.assertTrue(all(not p["available"] for p in choices))
        self.assertTrue(all("Microsoft ODBC Driver 18" in p["unavailable_reason"] for p in choices))

    @unittest.skipUnless(importlib.util.find_spec("pyodbc"), "requires optional ODBC binding")
    def test_registered_native_driver_exposes_selectable_choices_without_opening_database(self):
        from branespace.app.runtime.storage_setup.profiles import setup_catalog
        from branespace.bootstrap.home.paths import ensure_home

        home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())).resolve())
        with (
            patch(
                "branespace.data_layer.sqlserver.database.connection.pyodbc.drivers",
                return_value=["ODBC Driver 18 for SQL Server"],
            ),
            patch(
                "branespace.data_layer.sqlserver.database.connection.pyodbc.connect",
                side_effect=AssertionError("Discovery must not open a database"),
            ),
        ):
            choices = [p for p in setup_catalog(home) if p["engine"] == "sqlserver"]
        self.assertEqual(len(choices), 2)
        self.assertTrue(all(p["available"] and p["unavailable_reason"] is None for p in choices))


@unittest.skipUnless(importlib.util.find_spec("pyodbc"), "requires optional ODBC binding")
class SQLServerBackupMappingTests(unittest.TestCase):
    def destination(self, **mapping):
        from branespace.data_layer.sqlserver.database.destination import SQLServerCoreDestination

        return SQLServerCoreDestination(
            host="sql.example.invalid",
            port=1433,
            database="brane_core",
            namespace="dbo",
            runtime_user="brane_runtime",
            operator_user="brane_owner",
            runtime_secret_ref="env:TEST_RUNTIME",
            operator_secret_ref="env:TEST_OPERATOR",
            **mapping,
        )

    def test_unconfigured_backup_mapping_keeps_runtime_available_without_inventing_paths(self):
        from unittest.mock import Mock

        vault = Mock()
        destination = self.destination()
        self.assertIsNone(destination.media_location())
        self.assertIsNone(destination.runtime(vault).backup_media)
        self.assertIsNone(destination.operator(vault).backup_media)
        vault.read_secret.assert_not_called()

    def test_exact_mapping_roundtrips_and_is_supplied_only_to_maintenance(self):
        import os
        from unittest.mock import Mock

        from branespace.data_layer.sqlserver.database.destination import SQLServerCoreDestination

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        mapping = dict(
            backup_local_directory=str(root / "not-created"),
            backup_server_directory="/server-backups",
            backup_service_identity="10001" if os.name == "posix" else "S-1-5-19",
            backup_group_identity="10002" if os.name == "posix" else "",
        )
        with patch(
            "branespace.data_layer.sqlserver.database.connection.pyodbc.connect",
            side_effect=AssertionError("Configuration must not open a database"),
        ):
            destination = self.destination(**mapping)
            loaded = SQLServerCoreDestination.from_bytes(destination.to_bytes())
            vault = Mock()
            self.assertEqual(loaded, destination)
            self.assertIsNone(loaded.runtime(vault).backup_media)
            self.assertEqual(loaded.operator(vault).backup_media, destination.media_location())
            vault.read_secret.assert_not_called()
        self.assertFalse((root / "not-created").exists())

    def test_partial_or_nontext_mapping_is_refused_without_fallback(self):
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        for mapping in (
            {"backup_server_directory": "/server-backups"},
            {"backup_service_identity": "10001"},
            {"backup_local_directory": None},
            {"backup_group_identity": 10002},
        ):
            with self.subTest(mapping=tuple(mapping)), self.assertRaises(CoreStorageUnavailable):
                self.destination(**mapping)


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerDatabaseOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.native = initialize_fixture(self, initialize=False)

    def test_native_owner_and_runtime_have_separate_database_authority(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import row
        from branespace.data_layer.sqlserver.runtime.privileges import (
            probe_initialization_credentials,
        )

        probe_initialization_credentials(self.native.owner, self.native.runtime)
        for destination, owner, backup in (
            (self.native.owner, "dbo", 1),
            (self.native.runtime, self.native.runtime.user, 0),
        ):
            with open_connection(destination, namespace_required=False) as connection:
                facts = row(
                    connection,
                    "SELECT USER_NAME() AS principal,HAS_PERMS_BY_NAME(NULL,'DATABASE',"
                    "'BACKUP DATABASE') AS backup_allowed,IS_SRVROLEMEMBER('dbcreator') AS creator,"
                    "IS_SRVROLEMEMBER('sysadmin') AS administrator",
                )
                self.assertEqual(
                    facts, dict(principal=owner, backup_allowed=backup, creator=0, administrator=0)
                )

    def test_db_owner_membership_is_not_database_ownership(self):
        from contextlib import closing

        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.runtime.privileges import _require_operator
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        with closing(self.native.admin()) as admin, closing(admin.cursor()) as cursor:
            cursor.execute("USE " + self.native.owner.database)
            cursor.execute("ALTER ROLE db_owner ADD MEMBER " + self.native.runtime.user)
        with (
            open_connection(self.native.runtime, namespace_required=False) as connection,
            self.assertRaises(CoreStorageUnavailable),
        ):
            _require_operator(connection)

    def test_server_authority_and_unrelated_schema_objects_are_rejected(self):
        from contextlib import closing

        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute
        from branespace.data_layer.sqlserver.runtime.privileges import _require_operator
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        with closing(self.native.admin()) as admin, closing(admin.cursor()) as cursor:
            cursor.execute("GRANT CREATE ANY DATABASE TO " + self.native.owner.user)
            try:
                with (
                    open_connection(self.native.owner, namespace_required=False) as connection,
                    self.assertRaisesRegex(CoreStorageUnavailable, "server authority"),
                ):
                    _require_operator(connection)
            finally:
                cursor.execute("REVOKE CREATE ANY DATABASE FROM " + self.native.owner.user)
        with open_connection(self.native.owner, namespace_required=False) as connection:
            execute(connection, "CREATE SCHEMA unrelated")
            execute(connection, "CREATE TABLE unrelated.sentinel (id INT PRIMARY KEY)")
            with self.assertRaisesRegex(CoreStorageUnavailable, "unrelated schema"):
                _require_operator(connection)
            execute(connection, "DROP TABLE unrelated.sentinel")
            execute(connection, "DROP SCHEMA unrelated")
            _require_operator(connection)

    def test_only_the_exact_owned_recovery_database_is_allowed(self):
        from contextlib import closing
        from uuid import uuid4

        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.runtime.privileges import (
            _require_operator,
            recovery_database,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        workspace = recovery_database(self.native.owner.database)
        unrelated = "brane_other_" + uuid4().hex[:12]
        created = []

        def cleanup():
            with closing(self.native.admin()) as admin, closing(admin.cursor()) as cursor:
                for database in reversed(created):
                    cursor.execute("DROP DATABASE " + database)

        self.addCleanup(cleanup)
        with closing(self.native.admin()) as admin, closing(admin.cursor()) as cursor:
            for database in (workspace, unrelated):
                cursor.execute("CREATE DATABASE " + database)
                created.append(database)
                cursor.execute(
                    "ALTER AUTHORIZATION ON DATABASE::" + database + " TO " + self.native.owner.user
                )
        with (
            open_connection(self.native.owner, namespace_required=False) as connection,
            self.assertRaisesRegex(CoreStorageUnavailable, "unrelated database"),
        ):
            _require_operator(connection)
        with closing(self.native.admin()) as admin, closing(admin.cursor()) as cursor:
            cursor.execute("DROP DATABASE " + unrelated)
            created.remove(unrelated)
        with open_connection(self.native.owner, namespace_required=False) as connection:
            _require_operator(connection)

    def test_native_locks_keep_different_core_databases_independent(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.locks import admit_core_write, session_lock
        from branespace.data_layer.sqlserver.database.statements import execute, row
        from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy

        second = initialize_fixture(self, initialize=False)
        with (
            open_connection(self.native.owner, namespace_required=False) as first,
            open_connection(second.owner, namespace_required=False) as other,
            session_lock(first, "dbo", "initialization") as first_lock,
            session_lock(other, "dbo", "initialization") as other_lock,
        ):
            self.assertEqual(
                row(first, "SELECT DB_NAME() AS name")["name"], self.native.owner.database
            )
            self.assertEqual(row(other, "SELECT DB_NAME() AS name")["name"], second.owner.database)
            for destination in (self.native.runtime, second.runtime):
                with open_connection(destination, namespace_required=False) as writer:
                    execute(writer, "BEGIN TRANSACTION")
                    try:
                        with self.assertRaises(TransactionAdmissionBusy):
                            admit_core_write(writer, "dbo", defer_unstarted=True)
                    finally:
                        execute(writer, "ROLLBACK TRANSACTION")
            first_lock.require_held()
            other_lock.require_held()
        for destination in (self.native.runtime, second.runtime):
            with open_connection(destination, namespace_required=False) as writer:
                execute(writer, "BEGIN TRANSACTION")
                try:
                    admit_core_write(writer, "dbo", defer_unstarted=True)
                finally:
                    execute(writer, "ROLLBACK TRANSACTION")

    def test_an_unrelated_login_cannot_enter_the_selected_database_lock_scope(self):
        import pyodbc

        from branespace.data_layer.sqlserver.database.connection import (
            SQLServerConnection,
            open_connection,
        )
        from branespace.data_layer.sqlserver.database.locks import session_lock

        unrelated = initialize_fixture(self, initialize=False)
        with open_connection(unrelated.owner, namespace_required=False) as other:
            # Even knowing Core's exact lock coordinates confers no database access.
            attempted = SQLServerConnection(other._native, self.native.owner)
            with self.assertRaises(pyodbc.Error), session_lock(attempted, "dbo", "initialization"):
                self.fail("An unrelated database owner entered Core's lock scope")
