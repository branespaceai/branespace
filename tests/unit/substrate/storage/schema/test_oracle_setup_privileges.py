"""Oracle setup diagnoses known prerequisites without disclosing native errors."""

import importlib.util
import unittest
from contextlib import nullcontext
from dataclasses import replace
from unittest.mock import Mock, patch

from branespace.plugin_api.infrastructure.core_storage_v1 import StorageSetupProbeFailure


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleSetupPrivilegeTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.oracle.database.connection import OracleDestination
        from branespace.data_layer.oracle.runtime import privileges

        self.privileges = privileges
        self.secret = Mock(side_effect=AssertionError("query fixture must not read credentials"))
        self.operator = OracleDestination(
            host="127.0.0.1",
            port=1521,
            service_name="FREEPDB1",
            user="BRANE_CORE",
            namespace="BRANE_CORE",
            password=self.secret,
            local_tcp=True,
        )
        self.runtime = replace(self.operator, user="BRANE_RUNTIME")
        self.connections = {self.operator.user: object(), self.runtime.user: object()}
        self.system = {
            self.operator.user: {
                "CREATE SESSION",
                "CREATE TABLE",
                "CREATE TRIGGER",
                "CREATE SEQUENCE",
                "CREATE VIEW",
                "CREATE PROCEDURE",
            },
            self.runtime.user: {"CREATE SESSION"},
        }
        self.locks = {self.operator.user: True, self.runtime.user: True}
        self.crypto = {self.operator.user: True, self.runtime.user: False}
        self.objects = []
        self.grants = []
        self.columns = []
        self.opened = []

    def principal(self, connection):
        return next(name for name, value in self.connections.items() if value is connection)

    def connection(self, destination, *, namespace_required):
        self.assertFalse(namespace_required)
        self.opened.append(destination.user)
        return nullcontext(self.connections[destination.user])

    def row(self, connection, query, params=None):
        principal = self.principal(connection)
        if "SESSION_USER" in query:
            return {"principal": principal, "namespace": "BRANE_CORE"}
        if "DBMS_LOCK" in query:
            return {"available": 1} if self.locks[principal] else None
        if "DBMS_CRYPTO" in query:
            return {"available": 1} if self.crypto[principal] else None
        if "FROM all_tables" in query:
            return None
        self.fail("unexpected read-only fixture query")

    def rows(self, connection, query, params=None):
        if "FROM user_objects" in query:
            return self.objects
        if "FROM session_privs" in query:
            return [{"privilege": name} for name in self.system[self.principal(connection)]]
        if "FROM all_tab_privs" in query:
            return self.grants
        if "FROM all_col_privs" in query:
            return self.columns
        self.fail("unexpected read-only fixture query")

    def probe(self):
        with (
            patch.object(self.privileges, "open_connection", side_effect=self.connection),
            patch.object(self.privileges, "row", side_effect=self.row),
            patch.object(self.privileges, "rows", side_effect=self.rows),
            patch.object(self.privileges, "execute") as execute,
        ):
            try:
                self.privileges.probe_initialization_credentials(self.operator, self.runtime)
            finally:
                execute.assert_not_called()
                self.secret.assert_not_called()

    def assert_code(self, code):
        with self.assertRaises(StorageSetupProbeFailure) as failure:
            self.probe()
        self.assertEqual(failure.exception.code, code)

    def test_owner_missing_schema_or_lock_privilege_identifies_migration_account(self):
        for requirement in ("CREATE TABLE", "DBMS_LOCK"):
            with self.subTest(requirement=requirement):
                self.opened.clear()
                if requirement == "DBMS_LOCK":
                    self.locks[self.operator.user] = False
                else:
                    self.system[self.operator.user].remove(requirement)
                self.assert_code("operator_permissions_required")
                self.assertEqual(self.opened, [self.operator.user])
                self.system[self.operator.user].add("CREATE TABLE")

    def test_runtime_missing_native_lock_identifies_runtime_account(self):
        self.locks[self.runtime.user] = False
        self.assert_code("runtime_permissions_required")
        self.assertEqual(self.opened, [self.operator.user, self.runtime.user])

    def test_full_source_hashing_requires_owner_only_crypto_authority(self):
        self.crypto[self.operator.user] = False
        self.assert_code("operator_permissions_required")
        self.assertEqual(self.opened, [self.operator.user])
        self.opened.clear()
        self.crypto[self.operator.user] = True
        self.crypto[self.runtime.user] = True
        self.assert_code("runtime_permissions_excessive")
        self.assertEqual(self.opened, [self.operator.user, self.runtime.user])

    def test_notification_physical_state_cannot_receive_runtime_write_authority(self):
        self.grants = [
            {
                "table_name": "NOTIFICATION_PROJECTION_STATE",
                "object_type": "TABLE",
                "privilege": "UPDATE",
                "grantable": "NO",
            }
        ]
        self.assert_code("runtime_permissions_excessive")
        self.grants = []
        self.columns = [{"table_name": "NOTIFICATION_PROJECTION_STATE", "privilege": "UPDATE"}]
        self.assert_code("runtime_permissions_excessive")

    def test_runtime_excessive_system_object_or_column_rights_remain_rejected(self):
        for kind in ("system", "object", "column"):
            with self.subTest(kind=kind):
                self.system[self.runtime.user] = {"CREATE SESSION"}
                self.grants = []
                self.columns = []
                if kind == "system":
                    self.system[self.runtime.user].add("CREATE TABLE")
                elif kind == "object":
                    self.grants = [
                        {
                            "table_name": "EVENTS",
                            "object_type": "TABLE",
                            "privilege": "DELETE",
                            "grantable": "NO",
                        }
                    ]
                else:
                    self.columns = [{"table_name": "CORE_STORAGE_IDENTITY", "privilege": "UPDATE"}]
                self.assert_code("runtime_permissions_excessive")

    def test_populated_owner_schema_is_not_adopted(self):
        self.objects = [{"object_name": "EXISTING_APPLICATION_TABLE"}]
        self.assert_code("namespace_not_empty")
        self.assertEqual(self.opened, [self.operator.user])

    def test_provisioned_distinct_accounts_pass_without_mutations(self):
        self.probe()
        self.assertEqual(self.opened, [self.operator.user, self.runtime.user])
