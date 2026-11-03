from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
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


class ConnectionSQLiteTests(unittest.TestCase):
    def test_migration_creates_connection_tables(self) -> None:
        migrations = load_migrations()
        connection_migrations = [
            migration for migration in migrations if migration.name == "governance"
        ]

        self.assertEqual(len(connection_migrations), 1)
        self.assertEqual(connection_migrations[0].name, "governance")

    def test_connection_round_trip_and_default_projection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteConnectionStore(connection)
                record = store.create(
                    connection_id=CONNECTION_ID,
                    display_name="Personal OpenAI",
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    declaring_plugin_id="ai.branespace.provider.openai",
                    connection_type_digest=DIGEST,
                    settings={"organization_id": "org_123"},
                    secret_refs={"api_key": "os:openai.personal"},
                )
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
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteConnectionStore(connection)
                store.create(
                    connection_id=CONNECTION_ID,
                    display_name="Personal OpenAI",
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    declaring_plugin_id="ai.branespace.provider.openai",
                    connection_type_digest=DIGEST,
                    settings={},
                    secret_refs={"api_key": "os:openai.personal"},
                )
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
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteConnectionStore(connection)
                store.create(
                    connection_id=CONNECTION_ID,
                    display_name="Personal OpenAI",
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    declaring_plugin_id="ai.branespace.provider.openai",
                    connection_type_digest=DIGEST,
                    settings={},
                    secret_refs={"api_key": "os:openai.personal"},
                )
                deleted = store.mark_deleted(connection_id=CONNECTION_ID)
                with self.assertRaises(ConnectionValidationError):
                    store.mark_disabled(connection_id=CONNECTION_ID)
                retained = store.get(CONNECTION_ID)

        self.assertEqual(retained, deleted)
        self.assertIs(retained.status, ConnectionStatus.DELETED)
        self.assertIsNotNone(retained.deleted_at)

    def test_read_rejects_sql_valid_domain_invalid_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    INSERT INTO connections (
                        connection_id,
                        display_name,
                        connection_type_id,
                        declaring_plugin_id,
                        connection_type_digest,
                        status,
                        settings_json,
                        secret_refs_json,
                        created_at,
                        updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        CONNECTION_ID,
                        "OpenAI",
                        OPENAI_CONNECTION_TYPE_ID,
                        "ai.branespace.provider.openai",
                        DIGEST,
                        "active",
                        "{}",
                        '{"api_key":"not-a-ref"}',
                        "2026-07-02T00:00:00.000Z",
                        "2026-07-02T00:00:00.000Z",
                    ),
                )

            with self.assertRaises(ConnectionReadError):
                read_connection_records(database_path(app_home))

    def test_schema_rejects_invalid_timestamp_lifecycle_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                invalid_rows = (
                    (
                        "bad created shape",
                        "conn_11111111111111111111111111111111",
                        "not-a-time",
                        "2026-07-02T00:00:00.000Z",
                        None,
                        None,
                    ),
                    (
                        "updated before created",
                        "conn_22222222222222222222222222222222",
                        "2026-07-02T00:00:01.000Z",
                        "2026-07-02T00:00:00.000Z",
                        None,
                        None,
                    ),
                    (
                        "disabled before created",
                        "conn_33333333333333333333333333333333",
                        "2026-07-02T00:00:01.000Z",
                        "2026-07-02T00:00:01.000Z",
                        "2026-07-02T00:00:00.000Z",
                        None,
                    ),
                    (
                        "deleted before created",
                        "conn_44444444444444444444444444444444",
                        "2026-07-02T00:00:01.000Z",
                        "2026-07-02T00:00:01.000Z",
                        None,
                        "2026-07-02T00:00:00.000Z",
                    ),
                    (
                        "disabled after updated",
                        "conn_55555555555555555555555555555555",
                        "2026-07-02T00:00:00.000Z",
                        "2026-07-02T00:00:01.000Z",
                        "2026-07-02T00:00:02.000Z",
                        None,
                    ),
                    (
                        "deleted after updated",
                        "conn_66666666666666666666666666666666",
                        "2026-07-02T00:00:00.000Z",
                        "2026-07-02T00:00:01.000Z",
                        None,
                        "2026-07-02T00:00:02.000Z",
                    ),
                )
                for (
                    description,
                    connection_id,
                    created_at,
                    updated_at,
                    disabled_at,
                    deleted_at,
                ) in invalid_rows:
                    status = "active"
                    if disabled_at is not None:
                        status = "disabled"
                    if deleted_at is not None:
                        status = "deleted"
                    with (
                        self.subTest(description=description),
                        self.assertRaises(sqlite3.IntegrityError),
                    ):
                        connection.execute(
                            """
                            INSERT INTO connections (
                                connection_id,
                                display_name,
                                connection_type_id,
                                declaring_plugin_id,
                                connection_type_digest,
                                status,
                                settings_json,
                                secret_refs_json,
                                created_at,
                                updated_at,
                                disabled_at,
                                deleted_at
                            )
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                connection_id,
                                "OpenAI",
                                OPENAI_CONNECTION_TYPE_ID,
                                "ai.branespace.provider.openai",
                                DIGEST,
                                status,
                                "{}",
                                "{}",
                                created_at,
                                updated_at,
                                disabled_at,
                                deleted_at,
                            ),
                        )

    def test_schema_rejects_invalid_direct_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                invalid_rows = (
                    (
                        "bad id",
                        "bad",
                        "OpenAI",
                        OPENAI_CONNECTION_TYPE_ID,
                        "ai.branespace.provider.openai",
                        DIGEST,
                        "active",
                        "{}",
                        "{}",
                        "2026-07-02T00:00:00.000Z",
                        "2026-07-02T00:00:00.000Z",
                    ),
                    (
                        "padded display",
                        CONNECTION_ID,
                        " OpenAI ",
                        OPENAI_CONNECTION_TYPE_ID,
                        "ai.branespace.provider.openai",
                        DIGEST,
                        "active",
                        "{}",
                        "{}",
                        "2026-07-02T00:00:00.000Z",
                        "2026-07-02T00:00:00.000Z",
                    ),
                    (
                        "bad status",
                        CONNECTION_ID,
                        "OpenAI",
                        OPENAI_CONNECTION_TYPE_ID,
                        "ai.branespace.provider.openai",
                        DIGEST,
                        "unknown",
                        "{}",
                        "{}",
                        "2026-07-02T00:00:00.000Z",
                        "2026-07-02T00:00:00.000Z",
                    ),
                    (
                        "bad digest hex",
                        CONNECTION_ID,
                        "OpenAI",
                        OPENAI_CONNECTION_TYPE_ID,
                        "ai.branespace.provider.openai",
                        "sha256:" + "g" * 64,
                        "active",
                        "{}",
                        "{}",
                        "2026-07-02T00:00:00.000Z",
                        "2026-07-02T00:00:00.000Z",
                    ),
                    (
                        "bad settings json",
                        CONNECTION_ID,
                        "OpenAI",
                        OPENAI_CONNECTION_TYPE_ID,
                        "ai.branespace.provider.openai",
                        DIGEST,
                        "active",
                        "[]",
                        "{}",
                        "2026-07-02T00:00:00.000Z",
                        "2026-07-02T00:00:00.000Z",
                    ),
                    (
                        "bad refs json",
                        CONNECTION_ID,
                        "OpenAI",
                        OPENAI_CONNECTION_TYPE_ID,
                        "ai.branespace.provider.openai",
                        DIGEST,
                        "active",
                        "{}",
                        "[]",
                        "2026-07-02T00:00:00.000Z",
                        "2026-07-02T00:00:00.000Z",
                    ),
                )
                for case in invalid_rows:
                    description, *values = case
                    with (
                        self.subTest(description=description),
                        self.assertRaises(sqlite3.IntegrityError),
                    ):
                        connection.execute(
                            """
                            INSERT INTO connections (
                                connection_id,
                                display_name,
                                connection_type_id,
                                declaring_plugin_id,
                                connection_type_digest,
                                status,
                                settings_json,
                                secret_refs_json,
                                created_at,
                                updated_at
                            )
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            values,
                        )


class ConnectionCanonicalReadTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = ensure_home(Path(temporary.name) / ".branespace")
        initialize_database(self.home)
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
