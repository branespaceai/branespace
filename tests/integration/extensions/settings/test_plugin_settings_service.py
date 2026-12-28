from __future__ import annotations

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from threading import Barrier
from typing import Any

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugin_settings.store import (
    PluginSettingsReadError,
    PluginSettingsStorageError,
    SQLitePluginSettingsStore,
    list_plugin_settings,
    read_plugin_settings,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_DOCUMENT_KEY,
    PLUGIN_SETTINGS_SCOPE_TYPE,
    PluginSettingsSchemaArtifact,
    validate_plugin_settings_document,
)
from branespace.kernel.services.extensions.plugin_settings.service import (
    PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
    PluginSettingsPersistenceError,
    PluginSettingsRevisionConflictError,
    PluginSettingsService,
)
from tests.support.substrate.home import sqlite_schema_home

PLUGIN_A = "ai.branespace.fixture.settings_a"
MANIFEST_DIGEST = "sha256:" + "a" * 64

SETTINGS_SCHEMA = {
    "type": "object",
    "properties": {
        "mode": {"type": "string", "enum": ["local", "cloud"]},
        "target": {
            "type": "object",
            "properties": {
                "provider_id": {"type": "string", "minLength": 1},
                "model_id": {"type": "string", "minLength": 1},
            },
            "required": ["provider_id", "model_id"],
            "additionalProperties": False,
        },
        "labels": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 4,
        },
    },
    "required": ["mode", "target"],
    "additionalProperties": False,
}


class PluginSettingsServiceTests(unittest.TestCase):
    def test_stale_revision_conflicts_before_event_or_projection_write(self) -> None:
        with self.initialized_database() as (_, connection):
            service = self.service(connection)
            first = self.replace_settings(
                service, self.settings(mode="local"), expected_revision=None
            )

            with self.assertRaises(PluginSettingsRevisionConflictError):
                self.replace_settings(service, self.settings(mode="cloud"), expected_revision=None)

            current = service.get(plugin_id=PLUGIN_A)
            events = SQLiteEventStore(connection).list_events()

        self.assertEqual(current, first)
        self.assertEqual(len(events), 1)

    def test_two_same_revision_writers_serialize_to_one_event_and_one_conflict(self) -> None:
        with self.initialized_database() as (app_home, _):
            barrier = Barrier(2)
            artifact = self.artifact(PLUGIN_A)
            document = validate_plugin_settings_document(
                settings=self.settings(mode="local"),
                schema=SETTINGS_SCHEMA,
            )

            def replace_once() -> str:
                with closing(connect_existing_database(database_path(app_home))) as connection:
                    service = self.service(connection)
                    barrier.wait(timeout=5)
                    try:
                        service.replace(
                            schema_artifact=artifact,
                            document=document,
                            expected_revision=None,
                            actor_id="system",
                            current_schema_artifact=lambda: artifact,
                        )
                    except PluginSettingsRevisionConflictError:
                        return "conflict"
                    return "committed"

            with ThreadPoolExecutor(max_workers=2) as executor:
                futures = tuple(executor.submit(replace_once) for _ in range(2))
                outcomes = tuple(future.result(timeout=10) for future in futures)

            with closing(connect_existing_database(database_path(app_home))) as connection:
                events = tuple(
                    event
                    for event in SQLiteEventStore(connection).list_events()
                    if event.event_type == PLUGIN_SETTINGS_REPLACED_EVENT_TYPE
                )
            snapshot = read_plugin_settings(database_path(app_home), plugin_id=PLUGIN_A)

        self.assertEqual(sorted(outcomes), ["committed", "conflict"])
        self.assertEqual(len(events), 1)
        self.assertIsNotNone(snapshot)
        self.assertEqual(snapshot.revision, events[0].id)

    def test_unverifiable_projection_rolls_back_event_and_row(self) -> None:
        self.assert_projection_rollback(MismatchingReadbackStore, PluginSettingsPersistenceError)

    def assert_projection_rollback(self, store_type, error) -> None:
        with self.initialized_database() as (_, connection):
            store = store_type(connection)
            service = self.service(connection, store)
            with self.assertRaises(error):
                self.replace_settings(service, self.settings(mode="local"), expected_revision=None)

            event_count = connection.execute("SELECT count(*) FROM events").fetchone()[0]
            row_count = connection.execute("SELECT count(*) FROM settings").fetchone()[0]

        self.assertEqual(store.faults_injected, 1)
        self.assertEqual(event_count, 0)
        self.assertEqual(row_count, 0)

    def test_malformed_reserved_envelope_fails_closed_for_typed_reads(self) -> None:
        with self.initialized_database() as (app_home, connection):
            connection.execute(
                """
                INSERT INTO settings (scope_type, scope_id, key, value_json)
                VALUES (?, ?, ?, ?)
                """,
                (
                    PLUGIN_SETTINGS_SCOPE_TYPE,
                    PLUGIN_A,
                    PLUGIN_SETTINGS_DOCUMENT_KEY,
                    '{"revision":"event-1","settings":{}}',
                ),
            )
            connection.commit()

            with self.assertRaises(PluginSettingsStorageError):
                SQLitePluginSettingsStore(connection).get(plugin_id=PLUGIN_A)
            with self.assertRaises(PluginSettingsStorageError):
                SQLitePluginSettingsStore(connection).list(limit=10)
            with self.assertRaises(PluginSettingsReadError):
                read_plugin_settings(database_path(app_home), plugin_id=PLUGIN_A)
            with self.assertRaises(PluginSettingsReadError):
                list_plugin_settings(database_path(app_home), limit=10)

    def artifact(self, plugin_id: str) -> PluginSettingsSchemaArtifact:
        return PluginSettingsSchemaArtifact(
            plugin_id=plugin_id,
            plugin_version="1.0.0",
            manifest_digest=MANIFEST_DIGEST,
            schema=SETTINGS_SCHEMA,
        )

    def settings(self, *, mode: str, labels: list[str] | None = None) -> dict[str, Any]:
        settings: dict[str, Any] = {
            "mode": mode,
            "target": {
                "provider_id": "ai.branespace.provider.fixture",
                "model_id": "fixture-model",
            },
        }
        if labels is not None:
            settings["labels"] = labels
        return settings

    def replace_settings(
        self, service, settings, *, expected_revision, plugin_id=PLUGIN_A, actor_id="system"
    ):
        return service.replace(
            schema_artifact=self.artifact(plugin_id),
            document=validate_plugin_settings_document(settings=settings, schema=SETTINGS_SCHEMA),
            expected_revision=expected_revision,
            actor_id=actor_id,
            current_schema_artifact=lambda: self.artifact(plugin_id),
        )

    def service(self, connection, store=None) -> PluginSettingsService:
        return PluginSettingsService(
            settings=SQLitePluginSettingsStore(connection) if store is None else store,
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        )

    @contextmanager
    def initialized_database(self):
        with tempfile.TemporaryDirectory() as root:
            app_home = sqlite_schema_home(root)
            with closing(connect_database(database_path(app_home))) as connection:
                yield app_home, connection


class MismatchingReadbackStore(SQLitePluginSettingsStore):
    faults_injected = 0

    def get(self, *, plugin_id: str):
        snapshot = super().get(plugin_id=plugin_id)
        if snapshot is None:
            return None
        self.faults_injected += 1
        return replace(snapshot, settings={"unexpected": True})


if __name__ == "__main__":
    unittest.main()
