from __future__ import annotations

import tempfile
import unittest
from contextlib import closing

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    load_migrations,
)
from branespace.data_layer.sqlite.governance.connections.store import (
    ConnectionReadError,
    SQLiteConnectionStore,
    read_connection_records,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    ConnectionOrigin,
    ConnectionValidationError,
    connection_created_payload,
)
from tests.support.substrate.home import sqlite_schema_home


class ConnectionSQLiteTests(unittest.TestCase):
    def test_migration_creates_connection_tables(self) -> None:
        migrations = load_migrations()
        connection_migrations = [
            migration for migration in migrations if migration.name == "governance"
        ]

        self.assertEqual(len(connection_migrations), 1)
        self.assertEqual(connection_migrations[0].name, "governance")

    def test_read_rejects_sql_valid_domain_invalid_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = sqlite_schema_home(tmpdir)
            row = _connection_row(secret_refs_json='{"api_key":"not-a-ref"}')
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(_INSERT_CONNECTION, row)

            with self.assertRaises(ConnectionReadError):
                read_connection_records(database_path(app_home))


_INSERT_CONNECTION = """
    INSERT INTO connections (
        connection_id, display_name, connection_type_id, declaring_plugin_id,
        connection_type_digest, status, settings_json, secret_refs_json, created_at, updated_at
    ) VALUES (
        :connection_id, :display_name, :connection_type_id, :declaring_plugin_id,
        :connection_type_digest, :status, :settings_json, :secret_refs_json, :created_at, :updated_at
    )
"""


def _connection_row(**changes: str | None) -> dict[str, str | None]:
    return {
        "connection_id": CONNECTION_ID,
        "display_name": "OpenAI",
        "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
        "declaring_plugin_id": "ai.branespace.provider.openai",
        "connection_type_digest": DIGEST,
        "status": "active",
        "settings_json": "{}",
        "secret_refs_json": "{}",
        "created_at": "2026-07-02T00:00:00.000Z",
        "updated_at": "2026-07-02T00:00:00.000Z",
        **changes,
    }


class ConnectionCanonicalReadTests(unittest.TestCase):
    def setUp(self):
        self.home = sqlite_schema_home(self.enterContext(tempfile.TemporaryDirectory()))
        self.connection = connect_database(database_path(self.home))
        self.addCleanup(self.connection.close)
        self.store = SQLiteConnectionStore(self.connection)
        self.events = SQLiteEventStore(self.connection)
        self.snapshot = dict(
            connection_id=CONNECTION_ID,
            display_name="Local provider",
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            declaring_plugin_id="ai.branespace.provider.openai",
            connection_type_digest=DIGEST,
            settings={"endpoint": "http://127.0.0.1:11434"},
            secret_refs={"api_key": "os:synthetic-canonical-read-reference"},
        )
        self.origin = ConnectionOrigin("cli", "trusted_local_command")
        self.record = self.store.create(**self.snapshot)
        self.created = self.events.append(
            event_type=CONNECTION_CREATED_EVENT_TYPE,
            source=CONNECTION_EVENT_SOURCE,
            actor_id=None,
            payload=connection_created_payload(**self.snapshot, origin=self.origin),
        )

    def test_missing_projection_or_canonical_event_is_rejected(self):
        self.connection.execute("DELETE FROM connections WHERE connection_id=?", (CONNECTION_ID,))
        with self.assertRaises(ConnectionValidationError):
            self.store.get_active_with_event_revision(CONNECTION_ID)
        self.store.create(**(self.snapshot | {"connection_id": "conn_" + "f" * 32}))
        with self.assertRaises(ConnectionValidationError):
            self.store.get_active_with_event_revision("conn_" + "f" * 32)


CONNECTION_ID = "conn_0123456789abcdef0123456789abcdef"
OPENAI_CONNECTION_TYPE_ID = "ai.branespace.provider.openai.connection.account"
DIGEST = "sha256:" + "a" * 64


if __name__ == "__main__":
    unittest.main()
