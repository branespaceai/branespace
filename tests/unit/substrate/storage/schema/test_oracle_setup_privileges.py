"""Oracle setup diagnoses known prerequisites without disclosing native errors."""

import importlib.util
import unittest
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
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
        self.connections = {
            target.user: SimpleNamespace(version="23.26.3.0.0")
            for target in (self.operator, self.runtime)
        }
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

    @contextmanager
    def connection(self, destination, *, namespace_required, cleanup_receipt=None):
        self.assertFalse(namespace_required)
        self.opened.append(destination.user)
        yield self.connections[destination.user]
        if cleanup_receipt is not None:
            cleanup_receipt.confirmed = True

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

    def probe(self, *, inspect_native_index=False):
        with (
            patch.object(self.privileges, "open_connection", side_effect=self.connection),
            patch.object(self.privileges, "row", side_effect=self.row),
            patch.object(self.privileges, "rows", side_effect=self.rows),
            patch.object(self.privileges, "execute") as execute,
        ):
            try:
                return self.privileges.probe_initialization_credentials(
                    self.operator, self.runtime, inspect_native_index=inspect_native_index
                )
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
        self.assertIsNone(self.probe())
        self.assertEqual(self.opened, [self.operator.user, self.runtime.user])

    def test_optional_native_configuration_is_separate_from_core_account_success(self):
        from branespace.data_layer.oracle.models import native_vector_indexes

        self.connections[self.operator.user] = SimpleNamespace(version="23.26.3.0.0")
        for vector, sga, expected in (
            ("0", "0", "configuration_required"),
            ("134217728", "0", "ready"),
            ("0", "536870912", "ready"),
            ("unknown", "0", "unavailable"),
        ):
            with (
                self.subTest(expected=expected, vector=vector),
                patch.object(
                    native_vector_indexes,
                    "rows",
                    return_value=[
                        {"name": "vector_memory_size", "value": vector, "con_id": 3},
                        {"name": "sga_target", "value": sga, "con_id": 3},
                    ],
                ) as read,
            ):
                self.opened.clear()
                fact = self.probe(inspect_native_index=True)
                self.assertEqual(
                    fact.to_payload(),
                    {
                        "state": expected,
                        "guidance": "oracle_vector_pool",
                    },
                )
                self.assertEqual(self.opened, [self.operator.user, self.runtime.user])
                self.assertIs(read.call_args.args[0], self.connections[self.operator.user])

    def test_unreadable_native_configuration_is_bounded_but_broken_connection_is_not_success(self):
        import oracledb

        from branespace.data_layer.oracle.models import native_vector_indexes

        self.connections[self.operator.user] = SimpleNamespace(version="23.26.3.0.0")
        for code in (942, 1031, 3113):
            with (
                self.subTest(code=code),
                patch.object(
                    native_vector_indexes,
                    "rows",
                    side_effect=oracledb.DatabaseError(SimpleNamespace(code=code)),
                ),
            ):
                if code == 3113:
                    with self.assertRaises(oracledb.Error):
                        self.probe(inspect_native_index=True)
                else:
                    self.assertEqual(self.probe(inspect_native_index=True).state, "unavailable")

    def test_unsupported_major_precedes_native_capability_and_default_probe_does_not_read_it(self):
        from branespace.data_layer.oracle.models import native_vector_indexes

        self.connections[self.operator.user] = SimpleNamespace(version="19.0.0.0.0")
        with patch.object(native_vector_indexes, "rows") as read:
            self.assert_code("oracle_version_unsupported")
            self.connections[self.operator.user].version = "23.26.3.0.0"
            self.connections[self.runtime.user].version = "21.0.0.0.0"
            self.assert_code("oracle_version_unsupported")
            self.connections[self.runtime.user].version = "23.26.3.0.0"
            self.assertIsNone(self.probe())
            read.assert_not_called()

    def test_native_fact_requires_both_account_cleanup_and_runtime_permissions(self):
        from branespace.data_layer.oracle.models import native_vector_indexes

        self.connections[self.operator.user] = SimpleNamespace(version="23.26.3.0.0")
        closed = []

        @contextmanager
        def connection(destination, *, namespace_required, cleanup_receipt=None):
            self.assertFalse(namespace_required)
            yield self.connections[destination.user]
            closed.append(destination.user)
            if destination.user == self.runtime.user:
                raise RuntimeError("private cleanup diagnostic")
            if cleanup_receipt is not None:
                cleanup_receipt.confirmed = True

        with patch.object(
            native_vector_indexes, "hnsw_resource_configuration_ready", return_value=True
        ):
            self.locks[self.runtime.user] = False
            with self.assertRaises(StorageSetupProbeFailure):
                self.probe(inspect_native_index=True)
            self.locks[self.runtime.user] = True
            with (
                patch.object(self, "connection", side_effect=connection),
                self.assertRaisesRegex(RuntimeError, "private cleanup diagnostic"),
            ):
                self.probe(inspect_native_index=True)
            self.assertEqual(closed, [self.operator.user, self.runtime.user])

    def raw_probe(self, *, state, failing_role, inspect_native_index=True):
        from branespace.data_layer.oracle.database import connection as connections
        from branespace.data_layer.oracle.models import native_vector_indexes
        from branespace.kernel.ports.relevance.native_vector_layouts import (
            NativeVectorLayoutPreconditionUnavailable,
        )

        closed = []

        def close(role, user):
            closed.append(user)
            if role == failing_role:
                raise RuntimeError("controlled private close failure")

        for role, destination in (("operator", self.operator), ("runtime", self.runtime)):
            self.connections[destination.user] = SimpleNamespace(
                version="23.26.3.0.0",
                close=Mock(side_effect=lambda role=role, user=destination.user: close(role, user)),
            )
        outcome = error = None
        with (
            patch.object(
                connections,
                "_resolve_binding",
                side_effect=lambda target: SimpleNamespace(parameters={"user": target.user}),
            ),
            patch.object(connections, "_prepare_connection"),
            patch.object(
                connections.oracledb,
                "connect",
                side_effect=lambda **kw: self.connections[kw["user"]],
            ),
            patch.object(self.privileges, "row", side_effect=self.row),
            patch.object(self.privileges, "rows", side_effect=self.rows),
            patch.object(self.privileges, "execute") as execute,
            patch.object(
                native_vector_indexes,
                "hnsw_resource_configuration_ready",
                return_value=state == "ready",
                side_effect=NativeVectorLayoutPreconditionUnavailable(
                    "private configuration diagnostic"
                )
                if state == "unavailable"
                else None,
            ) as resource,
        ):
            self.assertIs(self.privileges.open_connection, connections.open_connection)
            try:
                outcome = self.privileges.probe_initialization_credentials(
                    self.operator, self.runtime, inspect_native_index=inspect_native_index
                )
            except Exception as failure:
                error = failure
            execute.assert_not_called()
            self.secret.assert_not_called()
            self.assertEqual(resource.call_count, int(inspect_native_index))
        return outcome, error, closed

    def test_actual_raw_wrapper_requires_both_cleanup_receipts_for_every_fact_state(self):
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        for state in ("ready", "configuration_required", "unavailable"):
            for failing_role in (None, "operator", "runtime"):
                with self.subTest(state=state, failing_role=failing_role):
                    fact, error, closed = self.raw_probe(state=state, failing_role=failing_role)
                    self.assertEqual(
                        closed,
                        [self.operator.user]
                        if failing_role == "operator"
                        else [self.operator.user, self.runtime.user],
                    )
                    if failing_role is None:
                        self.assertIsNone(error)
                        self.assertEqual(
                            fact.to_payload(), {"state": state, "guidance": "oracle_vector_pool"}
                        )
                    else:
                        self.assertIsNone(fact)
                        self.assertIs(type(error), CoreStorageUnavailable)
                        self.assertEqual(
                            str(error), "Oracle setup connection cleanup is unconfirmed."
                        )

    def test_default_probe_keeps_existing_raw_cleanup_behavior_without_releasing_facts(self):
        for failing_role in (None, "operator", "runtime"):
            with self.subTest(failing_role=failing_role):
                fact, error, closed = self.raw_probe(
                    state="ready", failing_role=failing_role, inspect_native_index=False
                )
                self.assertIsNone(fact)
                self.assertIsNone(error)
                self.assertEqual(closed, [self.operator.user, self.runtime.user])
