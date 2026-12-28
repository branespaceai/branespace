from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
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
    CONNECTION_DISABLED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    CONNECTION_UPDATED_EVENT_TYPE,
    ConnectionOrigin,
    ConnectionStatus,
    ConnectionValidationError,
    connection_created_payload,
    connection_disabled_payload,
    connection_updated_payload,
)
from tests.support.substrate.home import sqlite_schema_home


@contextmanager
def _personal_connection(*, settings: dict[str, str]):
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = sqlite_schema_home(tmpdir)
        with closing(connect_database(database_path(app_home))) as connection:
            store = SQLiteConnectionStore(connection)
            record = store.create(
                connection_id=CONNECTION_ID,
                display_name="Personal OpenAI",
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                declaring_plugin_id="ai.branespace.provider.openai",
                connection_type_digest=DIGEST,
                settings=settings,
                secret_refs={"api_key": "os:openai.personal"},
            )
            yield app_home, store, record


class ConnectionSQLiteTests(unittest.TestCase):
    def test_migration_creates_connection_tables(self) -> None:
        migrations = load_migrations()
        connection_migrations = [
            migration for migration in migrations if migration.name == "governance"
        ]

        self.assertEqual(len(connection_migrations), 1)
        self.assertEqual(connection_migrations[0].name, "governance")

    def test_connection_round_trip_and_default_projection(self) -> None:
        with _personal_connection(settings={"organization_id": "org_123"}) as (
            app_home,
            store,
            record,
        ):
            default = store.set_global_default(
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                connection_id=CONNECTION_ID,
            )
            fetched = store.get(CONNECTION_ID)
            listed = store.list_records()
            default_read = store.get_global_default(OPENAI_CONNECTION_TYPE_ID)
            read_back = read_connection_records(database_path(app_home))

        self.assertEqual(record.connection_id, CONNECTION_ID)
        self.assertEqual(record.display_name, "Personal OpenAI")
        self.assertEqual(record.settings, {"organization_id": "org_123"})
        self.assertEqual(record.secret_refs, {"api_key": "os:openai.personal"})
        self.assertEqual(fetched, record)
        self.assertEqual(listed, (record,))
        self.assertEqual(read_back, (record,))
        self.assertEqual(default.connection_id, CONNECTION_ID)
        self.assertEqual(default_read, default)

    def test_update_disable_and_delete_keep_tombstone_inspectable(self) -> None:
        with _personal_connection(settings={}) as (_, store, _):
            updated = store.update(
                connection_id=CONNECTION_ID,
                display_name="OpenAI team",
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                declaring_plugin_id="ai.branespace.provider.openai",
                connection_type_digest=DIGEST,
                settings={"base_url": "https://api.openai.com/v1"},
                secret_refs={"api_key": "os:openai.team"},
            )
            disabled = store.mark_disabled(connection_id=CONNECTION_ID)
            updated_disabled = store.update(
                connection_id=CONNECTION_ID,
                display_name="OpenAI team renamed",
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                declaring_plugin_id="ai.branespace.provider.openai",
                connection_type_digest=DIGEST,
                settings={"base_url": "https://api.openai.com/v1"},
                secret_refs={"api_key": "os:openai.team"},
            )
            deleted = store.mark_deleted(connection_id=CONNECTION_ID)

        self.assertEqual(updated.display_name, "OpenAI team")
        self.assertEqual(updated.settings, {"base_url": "https://api.openai.com/v1"})
        self.assertEqual(updated.secret_refs, {"api_key": "os:openai.team"})
        self.assertIs(updated.status, ConnectionStatus.ACTIVE)
        self.assertIsNone(updated.disabled_at)
        self.assertIsNone(updated.deleted_at)
        self.assertIs(disabled.status, ConnectionStatus.DISABLED)
        self.assertIsNotNone(disabled.disabled_at)
        self.assertIsNone(disabled.deleted_at)
        self.assertEqual(updated_disabled.display_name, "OpenAI team renamed")
        self.assertIs(updated_disabled.status, ConnectionStatus.DISABLED)
        self.assertEqual(updated_disabled.disabled_at, disabled.disabled_at)
        self.assertIsNone(updated_disabled.deleted_at)
        self.assertIs(deleted.status, ConnectionStatus.DELETED)
        self.assertIsNotNone(deleted.deleted_at)
        self.assertEqual(deleted.disabled_at, disabled.disabled_at)
        self.assertLessEqual(deleted.created_at, deleted.updated_at)

    def test_deleted_connection_cannot_be_disabled_again(self) -> None:
        with _personal_connection(settings={}) as (_, store, _):
            deleted = store.mark_deleted(connection_id=CONNECTION_ID)
            with self.assertRaises(ConnectionValidationError):
                store.mark_disabled(connection_id=CONNECTION_ID)
            retained = store.get(CONNECTION_ID)

        self.assertEqual(retained, deleted)
        self.assertIs(retained.status, ConnectionStatus.DELETED)
        self.assertIsNotNone(retained.deleted_at)

    def test_read_rejects_sql_valid_domain_invalid_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = sqlite_schema_home(tmpdir)
            row = _connection_row(secret_refs_json='{"api_key":"not-a-ref"}')
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(_INSERT_CONNECTION, row)

            with self.assertRaises(ConnectionReadError):
                read_connection_records(database_path(app_home))

    def test_schema_rejects_invalid_timestamp_lifecycle_writes(self) -> None:
        first = "2026-07-02T00:00:00.000Z"
        second = "2026-07-02T00:00:01.000Z"
        third = "2026-07-02T00:00:02.000Z"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                for description, digit, status, created, updated, disabled, deleted in (
                    ("bad created shape", "1", "active", "not-a-time", first, None, None),
                    ("updated before created", "2", "active", second, first, None, None),
                    ("disabled before created", "3", "disabled", second, second, first, None),
                    ("deleted before created", "4", "deleted", second, second, None, first),
                    ("disabled after updated", "5", "disabled", first, second, third, None),
                    ("deleted after updated", "6", "deleted", first, second, None, third),
                ):
                    row = _connection_row(
                        connection_id="conn_" + digit * 32,
                        status=status,
                        created_at=created,
                        updated_at=updated,
                        disabled_at=disabled,
                        deleted_at=deleted,
                    )
                    with (
                        self.subTest(description=description),
                        self.assertRaises(sqlite3.IntegrityError),
                    ):
                        connection.execute(
                            """
                            INSERT INTO connections (
                                connection_id, display_name, connection_type_id, declaring_plugin_id,
                                connection_type_digest, status, settings_json, secret_refs_json,
                                created_at, updated_at, disabled_at, deleted_at
                            ) VALUES (
                                :connection_id, :display_name, :connection_type_id, :declaring_plugin_id,
                                :connection_type_digest, :status, :settings_json, :secret_refs_json,
                                :created_at, :updated_at, :disabled_at, :deleted_at
                            )
                            """,
                            row,
                        )

    def test_schema_rejects_invalid_direct_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                for description, changes in (
                    ("bad id", {"connection_id": "bad"}),
                    ("padded display", {"display_name": " OpenAI "}),
                    ("bad status", {"status": "unknown"}),
                    ("bad digest hex", {"connection_type_digest": "sha256:" + "g" * 64}),
                    ("bad settings json", {"settings_json": "[]"}),
                    ("bad refs json", {"secret_refs_json": "[]"}),
                ):
                    with self.subTest(description=description):
                        # A prior accepted row must not turn this into a duplicate-key failure.
                        self.assertIsNone(
                            connection.execute("SELECT 1 FROM connections").fetchone()
                        )
                        with self.assertRaises(sqlite3.IntegrityError):
                            connection.execute(_INSERT_CONNECTION, _connection_row(**changes))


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

    def test_canonical_read_is_one_statement_and_observes_later_revision(self):
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        self.connection.execute("BEGIN")
        self.addCleanup(self.connection.rollback)
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[3])
        with meter.enabled(), meter.measure("connection_current"):
            observed = self.store.get_active_with_event_revision(CONNECTION_ID)
        self.assertEqual(observed, (self.record, self.created.sequence))
        report = meter.report()
        self.assertTrue(report["valid"])
        self.assertEqual(report["windows"]["connection_current"]["product"]["execute"], 1)
        changed = self.snapshot | {"display_name": "Changed"}
        updated = self.store.update(**changed)
        event = self.events.append(
            event_type=CONNECTION_UPDATED_EVENT_TYPE,
            source=CONNECTION_EVENT_SOURCE,
            actor_id=None,
            payload=connection_updated_payload(**changed, origin=self.origin),
        )
        self.assertEqual(
            self.store.get_active_with_event_revision(CONNECTION_ID), (updated, event.sequence)
        )
        self.assertGreater(event.sequence, self.created.sequence)

    def test_projection_changes_and_later_revocation_cannot_replace_canonical_authority(self):
        self.store.update(**(self.snapshot | {"display_name": "Unrecorded change"}))
        with self.assertRaises(ConnectionValidationError):
            self.store.get_active_with_event_revision(CONNECTION_ID)
        self.store.update(**self.snapshot)
        self.events.append(
            event_type=CONNECTION_DISABLED_EVENT_TYPE,
            source=CONNECTION_EVENT_SOURCE,
            actor_id=None,
            payload=connection_disabled_payload(connection_id=CONNECTION_ID, origin=self.origin),
        )
        self.assertIs(self.store.get(CONNECTION_ID).status, ConnectionStatus.ACTIVE)
        with self.assertRaises(ConnectionValidationError):
            self.store.get_active_with_event_revision(CONNECTION_ID)

    def test_missing_projection_or_canonical_event_is_rejected(self):
        self.connection.execute("DELETE FROM connections WHERE connection_id=?", (CONNECTION_ID,))
        with self.assertRaises(ConnectionValidationError):
            self.store.get_active_with_event_revision(CONNECTION_ID)
        self.store.create(**(self.snapshot | {"connection_id": "conn_" + "f" * 32}))
        with self.assertRaises(ConnectionValidationError):
            self.store.get_active_with_event_revision("conn_" + "f" * 32)

    def test_custom_get_keeps_its_snapshot_when_an_independent_writer_revokes(self):
        writer = connect_database(database_path(self.home))
        self.addCleanup(writer.close)
        writer.execute("PRAGMA journal_mode=WAL")
        original = self.store.get

        def read_then_revoke(identity):
            record = original(identity)
            writer.execute("BEGIN")
            SQLiteConnectionStore(writer).mark_disabled(connection_id=identity)
            SQLiteEventStore(writer).append(
                event_type=CONNECTION_DISABLED_EVENT_TYPE,
                source=CONNECTION_EVENT_SOURCE,
                actor_id=None,
                payload=connection_disabled_payload(connection_id=identity, origin=self.origin),
            )
            writer.commit()
            return record

        with patch.object(self.store, "get", side_effect=read_then_revoke) as custom:
            self.assertEqual(
                self.store.get_active_with_event_revision(CONNECTION_ID),
                (self.record, self.created.sequence),
            )
        custom.assert_called_once_with(CONNECTION_ID)
        with self.assertRaises(ConnectionValidationError):
            self.store.get_active_with_event_revision(CONNECTION_ID)


CONNECTION_ID = "conn_0123456789abcdef0123456789abcdef"
OPENAI_CONNECTION_TYPE_ID = "ai.branespace.provider.openai.connection.account"
DIGEST = "sha256:" + "a" * 64


if __name__ == "__main__":
    unittest.main()
