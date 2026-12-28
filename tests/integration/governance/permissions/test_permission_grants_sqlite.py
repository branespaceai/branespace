from __future__ import annotations

import os
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.permissions.store import (
    SQLitePermissionGrantStore,
    read_permission_grants,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.permissions import (
    RiskClass,
)
from branespace.kernel.ports.governance.permissions import PermissionGrantReadError
from branespace.kernel.services.permissions.grants import PermissionGrantService
from tests.integration.governance.permissions.grant_fixture import (
    CHAT_WRITE,
    grant_permission,
    seed_filter_grants,
)
from tests.support.substrate.home import sqlite_schema_home


class PermissionGrantSQLiteIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = sqlite_schema_home(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = database_path(self.home)

    def test_legacy_status_reader_normalizes_canonical_projection_corruption(self):
        grant_permission(self.home, **CHAT_WRITE)
        with closing(connect_database(self.path)) as connection:
            connection.execute("DELETE FROM permission_grants")
            connection.commit()
        from branespace.data_layer.sqlite.governance.permissions.store import (
            PermissionGrantReadError,
        )

        with self.assertRaisesRegex(PermissionGrantReadError, "contains invalid data"):
            read_permission_grants(self.path)

    def test_read_permission_grants_applies_filters_and_limit(self) -> None:
        seed_filter_grants(self.home)

        first_chat_grant = read_permission_grants(
            self.path,
            caller_plugin_id="core.chat",
            limit=1,
        )
        filesystem_read_grants = read_permission_grants(
            self.path,
            capability_name="filesystem.read",
            limit=10,
        )

        self.assertEqual(len(first_chat_grant), 1)
        self.assertEqual(first_chat_grant[0].caller_plugin_id, "core.chat")
        self.assertEqual(first_chat_grant[0].capability_name, "filesystem.read")
        self.assertEqual(
            [grant.caller_plugin_id for grant in filesystem_read_grants],
            ["core.agent", "core.chat"],
        )


class _CurrentPermissionReaderContract:
    key = dict(
        caller_plugin_id="core.chat", capability_name="filesystem.write", risk_class=RiskClass.HIGH
    )

    def grant(self, **changes):
        values = dict(self.key, actor_id="grant-user")
        values.update(changes)
        return self.service.grant(**values)

    def append_fact(
        self,
        *,
        event_type="kernel.permission.granted",
        actor_id="grant-user",
        source="kernel.permissions",
        payload=None,
    ):
        with self.transactions.transaction():
            return self.events.append(
                event_type=event_type,
                actor_id=actor_id,
                source=source,
                payload=self.key if payload is None else payload,
            )

    def test_projection_only_authority_is_not_effective(self):
        with self.transactions.transaction():
            raw = self.store.grant(**self.key, granted_by="grant-user")
            self.assertEqual(raw, self.store._get_projection(**self.key))
        self.assertRaises(PermissionGrantReadError, self.store.get, **self.key)
        self.assertRaises(PermissionGrantReadError, self.store.list_grants)
        self.assertRaises(PermissionGrantReadError, self.store.list_active_grants)

    def test_filtered_limit_has_stable_case_sensitive_order(self):
        for caller in ("a", "B", "A"):
            self.grant(caller_plugin_id=caller)
        records = self.store.list_filtered_grants(capability_name="filesystem.write", limit=2)
        self.assertEqual([r.caller_plugin_id for r in records], ["A", "B"])
        for limit in (None, False, 0, 101):
            with self.assertRaises(ValueError):
                self.store.list_filtered_grants(limit=limit)
            with self.assertRaises(ValueError):
                self.store.read_audit_after(after_sequence=0, limit=limit)
        with self.assertRaises(ValueError):
            self.store.read_audit_after(after_sequence=True, limit=1)

    def test_batch_rejects_malformed_canonical_only_coordinate(self):
        self.append_fact(payload={k: v for k, v in self.key.items() if k != "risk_class"})
        with self.assertRaises(PermissionGrantReadError):
            self.store.list_filtered_grants(
                caller_plugin_id=self.key["caller_plugin_id"],
                capability_name=self.key["capability_name"],
                status="active",
            )


class SQLiteCurrentPermissionReaderTests(_CurrentPermissionReaderContract, unittest.TestCase):
    def setUp(self):
        self.home = sqlite_schema_home(
            self.enterContext(tempfile.TemporaryDirectory()), directory="home"
        )
        self.connection = connect_database(database_path(self.home))
        self.addCleanup(self.connection.close)
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.store = SQLitePermissionGrantStore(self.connection)
        self.events = SQLiteEventStore(self.connection)
        self.service = PermissionGrantService(
            grants=self.store, events=self.events, transactions=self.transactions
        )


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "requires explicitly supplied disposable PostgreSQL",
)
class PostgreSQLCurrentPermissionReaderTests(_CurrentPermissionReaderContract, unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.postgresql.database.connection import (
            PostgreSQLDestination,
            open_connection,
        )
        from branespace.data_layer.postgresql.database.schema import initialize_postgresql_core
        from branespace.data_layer.postgresql.governance.permissions.grants import (
            PostgreSQLPermissionGrantStore,
        )
        from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
        from branespace.kernel.domain.substrate.storage import CoreStoreIdentity

        settings = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if "=" in line
        )
        self.destination = PostgreSQLDestination(
            "127.0.0.1",
            int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            settings["POSTGRES_DB"],
            settings["POSTGRES_USER"],
            "permission_reader_" + uuid4().hex,
            lambda: settings["POSTGRES_PASSWORD"],
            local_tcp=True,
        )
        self.addCleanup(self._cleanup_namespace)
        identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        initialize_postgresql_core(self.destination, identity)
        boundary = open_connection(self.destination)
        self.connection = boundary.__enter__()
        self.addCleanup(boundary.__exit__, None, None, None)
        self.transactions = PostgreSQLUnitOfWork(self.connection)
        self.store = PostgreSQLPermissionGrantStore(self.connection, self.transactions)
        self.events = PostgreSQLEventStore(self.connection, self.transactions)
        self.service = PermissionGrantService(
            grants=self.store, events=self.events, transactions=self.transactions
        )

    def _cleanup_namespace(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(self.destination, namespace_required=False) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                    sql.Identifier(self.destination.namespace)
                )
            )
            remaining = connection.execute(
                "SELECT 1 FROM pg_namespace WHERE nspname = %s", (self.destination.namespace,)
            ).fetchone()
            self.assertIsNone(remaining)


if __name__ == "__main__":
    unittest.main()
