from __future__ import annotations

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from typing import Any
from unittest.mock import patch

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    connect_existing_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.extensions.plugin_settings.store import (
    PluginSettingsReadError,
    PluginSettingsStorageError,
    SQLitePluginSettingsStore,
    list_plugin_settings,
    read_plugin_settings,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.settings.store import (
    SQLiteSettingsStore,
    read_settings_for_scope,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_DOCUMENT_KEY,
    PLUGIN_SETTINGS_SCOPE_TYPE,
    PluginSettingsSchemaArtifact,
    PluginSettingsSnapshot,
    validate_plugin_settings_document,
)
from branespace.kernel.domain.substrate.settings import SettingsValidationError
from branespace.kernel.services.extensions.plugin_settings.service import (
    PLUGIN_SETTINGS_EVENT_SOURCE,
    PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
    PluginSettingsPersistenceError,
    PluginSettingsRevisionConflictError,
    PluginSettingsSchemaDriftError,
    PluginSettingsService,
)
from branespace.kernel.services.substrate.settings.service import SettingsService

PLUGIN_A = "ai.branespace.fixture.settings_a"
PLUGIN_B = "ai.branespace.fixture.settings_b"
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
    def test_initial_replacement_appends_one_full_snapshot_event_and_one_row(self) -> None:
        with self.initialized_database() as (app_home, connection):
            service = self.service(connection)
            submitted = self.settings(mode="local", labels=["one", "two"])
            document = validate_plugin_settings_document(
                settings=submitted,
                schema=SETTINGS_SCHEMA,
            )

            snapshot = service.replace(
                schema_artifact=self.artifact(PLUGIN_A),
                document=document,
                expected_revision=None,
                actor_id="trusted-cli",
                current_schema_artifact=lambda: self.artifact(PLUGIN_A),
            )

            events = SQLiteEventStore(connection).list_events()
            rows = connection.execute(
                "SELECT scope_type, scope_id, key, value_json FROM settings"
            ).fetchall()
            loaded = read_plugin_settings(database_path(app_home), plugin_id=PLUGIN_A)

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].event_type, PLUGIN_SETTINGS_REPLACED_EVENT_TYPE)
        self.assertEqual(events[0].source, PLUGIN_SETTINGS_EVENT_SOURCE)
        self.assertEqual(events[0].actor_id, "trusted-cli")
        self.assertEqual(snapshot.revision, events[0].id)
        self.assertEqual(
            events[0].payload,
            {
                "plugin_id": PLUGIN_A,
                "plugin_version": "1.0.0",
                "manifest_digest": MANIFEST_DIGEST,
                "previous_revision": None,
                "settings": submitted,
            },
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(
            tuple(rows[0][name] for name in ("scope_type", "scope_id", "key")),
            (PLUGIN_SETTINGS_SCOPE_TYPE, PLUGIN_A, PLUGIN_SETTINGS_DOCUMENT_KEY),
        )
        envelope = json.loads(rows[0]["value_json"])
        self.assertEqual(
            set(envelope),
            {"revision", "plugin_version", "manifest_digest", "settings"},
        )
        self.assertEqual(envelope["revision"], snapshot.revision)
        self.assertEqual(loaded, snapshot)
        with self.assertRaises(TypeError):
            snapshot.settings["mode"] = "cloud"
        with self.assertRaises(TypeError):
            snapshot.settings["target"]["model_id"] = "changed"
        with self.assertRaises(TypeError):
            snapshot.settings["labels"][0] = "changed"

    def test_replacement_is_complete_and_uses_current_revision(self) -> None:
        with self.initialized_database() as (_, connection):
            service = self.service(connection)
            first = service.replace(
                schema_artifact=self.artifact(PLUGIN_A),
                document=validate_plugin_settings_document(
                    settings=self.settings(mode="local", labels=["old"]),
                    schema=SETTINGS_SCHEMA,
                ),
                expected_revision=None,
                actor_id="system",
                current_schema_artifact=lambda: self.artifact(PLUGIN_A),
            )
            second_document = self.settings(mode="cloud")
            second = service.replace(
                schema_artifact=self.artifact(PLUGIN_A),
                document=validate_plugin_settings_document(
                    settings=second_document,
                    schema=SETTINGS_SCHEMA,
                ),
                expected_revision=first.revision,
                actor_id="system",
                current_schema_artifact=lambda: self.artifact(PLUGIN_A),
            )
            events = SQLiteEventStore(connection).list_events()
            row_count = connection.execute("SELECT count(*) FROM settings").fetchone()[0]
            history = tuple(SQLitePluginSettingsStore(connection).history(plugin_id=PLUGIN_A))
            self.assertEqual([item.revision for item in history], [first.revision, second.revision])
            self.assertEqual([item.settings for item in history], [first.settings, second.settings])
            self.assertEqual(
                tuple(SQLitePluginSettingsStore(connection).history(plugin_id=PLUGIN_B)), ()
            )
            # Canonical history cannot be fabricated from a projection, a foreign
            # event source, or a settings event with a broken predecessor chain.
            store_module = "branespace.data_layer.sqlite.extensions.plugin_settings.store"
            for forged in (
                replace(events[0], source="untrusted.source"),
                replace(
                    events[0], payload={**events[0].payload, "previous_revision": second.revision}
                ),
            ):
                with (
                    patch(store_module + ".event_from_row", return_value=forged),
                    self.assertRaises(PluginSettingsStorageError),
                ):
                    tuple(SQLitePluginSettingsStore(connection).history(plugin_id=PLUGIN_A))

        self.assertNotEqual(second.revision, first.revision)
        self.assertEqual(second.settings, second_document)
        self.assertNotIn("labels", second.settings)
        self.assertEqual(row_count, 1)
        self.assertEqual(len(events), 2)
        self.assertEqual(events[1].payload["previous_revision"], first.revision)

    def test_stale_revision_conflicts_before_event_or_projection_write(self) -> None:
        with self.initialized_database() as (_, connection):
            service = self.service(connection)
            first = service.replace(
                schema_artifact=self.artifact(PLUGIN_A),
                document=validate_plugin_settings_document(
                    settings=self.settings(mode="local"),
                    schema=SETTINGS_SCHEMA,
                ),
                expected_revision=None,
                actor_id="system",
                current_schema_artifact=lambda: self.artifact(PLUGIN_A),
            )

            with self.assertRaises(PluginSettingsRevisionConflictError):
                service.replace(
                    schema_artifact=self.artifact(PLUGIN_A),
                    document=validate_plugin_settings_document(
                        settings=self.settings(mode="cloud"),
                        schema=SETTINGS_SCHEMA,
                    ),
                    expected_revision=None,
                    actor_id="system",
                    current_schema_artifact=lambda: self.artifact(PLUGIN_A),
                )

            current = service.get(plugin_id=PLUGIN_A)
            events = SQLiteEventStore(connection).list_events()

        self.assertEqual(current, first)
        self.assertEqual(len(events), 1)

    def test_schema_guard_runs_inside_transaction_before_any_write(self) -> None:
        with self.initialized_database() as (_, connection):
            service = self.service(connection)
            guard_transaction_states: list[bool] = []

            def drifted_schema() -> PluginSettingsSchemaArtifact:
                guard_transaction_states.append(connection.in_transaction)
                return self.artifact(PLUGIN_B)

            with self.assertRaises(PluginSettingsSchemaDriftError):
                service.replace(
                    schema_artifact=self.artifact(PLUGIN_A),
                    document=validate_plugin_settings_document(
                        settings=self.settings(mode="local"),
                        schema=SETTINGS_SCHEMA,
                    ),
                    expected_revision=None,
                    actor_id="system",
                    current_schema_artifact=drifted_schema,
                )

            event_count = connection.execute("SELECT count(*) FROM events").fetchone()[0]
            row_count = connection.execute("SELECT count(*) FROM settings").fetchone()[0]

        self.assertEqual(guard_transaction_states, [True])
        self.assertEqual(event_count, 0)
        self.assertEqual(row_count, 0)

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

    def test_event_rolls_back_when_projection_write_fails(self) -> None:
        with self.initialized_database() as (_, connection):
            store = SQLitePluginSettingsStore(connection)
            service = PluginSettingsService(
                settings=FailingUpsertStore(store),
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            )

            with self.assertRaises(RuntimeError):
                service.replace(
                    schema_artifact=self.artifact(PLUGIN_A),
                    document=validate_plugin_settings_document(
                        settings=self.settings(mode="local"),
                        schema=SETTINGS_SCHEMA,
                    ),
                    expected_revision=None,
                    actor_id="system",
                    current_schema_artifact=lambda: self.artifact(PLUGIN_A),
                )

            event_count = connection.execute("SELECT count(*) FROM events").fetchone()[0]
            row_count = connection.execute("SELECT count(*) FROM settings").fetchone()[0]

        self.assertEqual(event_count, 0)
        self.assertEqual(row_count, 0)

    def test_unverifiable_projection_rolls_back_event_and_row(self) -> None:
        with self.initialized_database() as (_, connection):
            store = SQLitePluginSettingsStore(connection)
            service = PluginSettingsService(
                settings=MismatchingReadbackStore(store),
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            )

            with self.assertRaises(PluginSettingsPersistenceError):
                service.replace(
                    schema_artifact=self.artifact(PLUGIN_A),
                    document=validate_plugin_settings_document(
                        settings=self.settings(mode="local"),
                        schema=SETTINGS_SCHEMA,
                    ),
                    expected_revision=None,
                    actor_id="system",
                    current_schema_artifact=lambda: self.artifact(PLUGIN_A),
                )

            event_count = connection.execute("SELECT count(*) FROM events").fetchone()[0]
            row_count = connection.execute("SELECT count(*) FROM settings").fetchone()[0]

        self.assertEqual(event_count, 0)
        self.assertEqual(row_count, 0)

    def test_plugin_namespaces_are_isolated_and_listed_deterministically(self) -> None:
        with self.initialized_database() as (app_home, connection):
            service = self.service(connection)
            snapshots = {
                plugin_id: service.replace(
                    schema_artifact=self.artifact(plugin_id),
                    document=validate_plugin_settings_document(
                        settings=self.settings(mode=mode),
                        schema=SETTINGS_SCHEMA,
                    ),
                    expected_revision=None,
                    actor_id="system",
                    current_schema_artifact=lambda plugin_id=plugin_id: self.artifact(plugin_id),
                )
                for plugin_id, mode in ((PLUGIN_B, "cloud"), (PLUGIN_A, "local"))
            }
            listed = service.list(limit=10)
            durable_list = list_plugin_settings(database_path(app_home), limit=10)

        self.assertEqual(tuple(item.plugin_id for item in listed), (PLUGIN_A, PLUGIN_B))
        self.assertEqual(durable_list, listed)
        self.assertEqual(snapshots[PLUGIN_A].settings["mode"], "local")
        self.assertEqual(snapshots[PLUGIN_B].settings["mode"], "cloud")

    def test_generic_settings_paths_cannot_write_read_or_list_reserved_document(self) -> None:
        with self.initialized_database() as (app_home, connection):
            typed = self.service(connection)
            typed.replace(
                schema_artifact=self.artifact(PLUGIN_A),
                document=validate_plugin_settings_document(
                    settings=self.settings(mode="local"),
                    schema=SETTINGS_SCHEMA,
                ),
                expected_revision=None,
                actor_id="system",
                current_schema_artifact=lambda: self.artifact(PLUGIN_A),
            )
            generic_store = SQLiteSettingsStore(connection)
            generic_service = SettingsService(
                settings=generic_store,
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            )
            generic_service.set(
                scope_type="plugin",
                scope_id=PLUGIN_A,
                key="visible",
                value=True,
                actor_id="system",
            )

            for reader in (
                lambda: generic_store.get(
                    scope_type=PLUGIN_SETTINGS_SCOPE_TYPE,
                    scope_id=PLUGIN_A,
                    key=PLUGIN_SETTINGS_DOCUMENT_KEY,
                ),
                lambda: generic_service.get(
                    scope_type=PLUGIN_SETTINGS_SCOPE_TYPE,
                    scope_id=PLUGIN_A,
                    key=PLUGIN_SETTINGS_DOCUMENT_KEY,
                ),
            ):
                with self.subTest(reader=reader), self.assertRaises(SettingsValidationError):
                    reader()

            for writer in (
                lambda: generic_store.set_value(
                    scope_type=PLUGIN_SETTINGS_SCOPE_TYPE,
                    scope_id=PLUGIN_A,
                    key=PLUGIN_SETTINGS_DOCUMENT_KEY,
                    value={"settings": {}},
                ),
                lambda: generic_service.set(
                    scope_type=PLUGIN_SETTINGS_SCOPE_TYPE,
                    scope_id=PLUGIN_A,
                    key=PLUGIN_SETTINGS_DOCUMENT_KEY,
                    value={"settings": {}},
                    actor_id="system",
                ),
            ):
                with self.subTest(writer=writer), self.assertRaises(SettingsValidationError):
                    writer()

            visible = read_settings_for_scope(
                database_path(app_home),
                scope_type=PLUGIN_SETTINGS_SCOPE_TYPE,
                scope_id=PLUGIN_A,
                limit=10,
            )

        self.assertEqual(tuple(setting.key for setting in visible), ("visible",))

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

    def service(self, connection) -> PluginSettingsService:
        return PluginSettingsService(
            settings=SQLitePluginSettingsStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        )

    def initialized_database(self) -> InitializedDatabase:
        return InitializedDatabase()


class InitializedDatabase:
    def __init__(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory()
        self._connection = None

    def __enter__(self):
        app_home = ensure_home(Path(self._temporary_directory.name) / ".branespace")
        initialize_database(app_home)
        self._connection = connect_database(database_path(app_home))
        return app_home, self._connection

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        if self._connection is not None:
            with closing(self._connection):
                pass
        self._temporary_directory.cleanup()


class FailingUpsertStore:
    def __init__(self, delegate: SQLitePluginSettingsStore) -> None:
        self._delegate = delegate

    def get(self, *, plugin_id: str):
        return self._delegate.get(plugin_id=plugin_id)

    def list(self, *, limit: int):
        return self._delegate.list(limit=limit)

    def upsert(self, **_kwargs) -> None:
        raise RuntimeError("projection write failed")


class MismatchingReadbackStore:
    def __init__(self, delegate: SQLitePluginSettingsStore) -> None:
        self._delegate = delegate

    def get(self, *, plugin_id: str):
        snapshot = self._delegate.get(plugin_id=plugin_id)
        if snapshot is None:
            return None
        return PluginSettingsSnapshot(
            plugin_id=snapshot.plugin_id,
            plugin_version=snapshot.plugin_version,
            manifest_digest=snapshot.manifest_digest,
            revision=snapshot.revision,
            settings={"unexpected": True},
            created_at=snapshot.created_at,
            updated_at=snapshot.updated_at,
        )

    def list(self, *, limit: int):
        return self._delegate.list(limit=limit)

    def upsert(self, **kwargs) -> None:
        self._delegate.upsert(**kwargs)


if __name__ == "__main__":
    unittest.main()
