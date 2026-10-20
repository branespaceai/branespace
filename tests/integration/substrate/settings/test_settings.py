from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.settings.store import (
    SettingsReadError,
    SQLiteSettingsStore,
    read_settings_for_scope,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import (
    SQLiteUnitOfWork,
    TransactionError,
)
from branespace.kernel.domain.substrate.settings import SettingsValidationError
from branespace.kernel.services.substrate.settings.service import SettingsService


class SettingsServiceSQLiteIntegrationTests(unittest.TestCase):
    def test_write_and_read_scoped_setting(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = self.open_settings_service(connection)

                setting = repository.set(
                    scope_type="global",
                    scope_id="default",
                    key="theme",
                    value={"mode": "dark"},
                    actor_id="system",
                )
                loaded = repository.get(
                    scope_type="global",
                    scope_id="default",
                    key="theme",
                )

            self.assertEqual(setting.value, {"mode": "dark"})
            self.assertEqual(loaded, setting)

    def test_overwrite_updates_without_duplicating_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = self.open_settings_service(connection)

                first = repository.set(
                    scope_type="global",
                    scope_id="default",
                    key="theme",
                    value={"mode": "light"},
                    actor_id="system",
                )
                second = repository.set(
                    scope_type="global",
                    scope_id="default",
                    key="theme",
                    value={"mode": "dark"},
                    actor_id="system",
                )
                row_count = connection.execute("SELECT count(*) FROM settings").fetchone()[0]

            self.assertEqual(row_count, 1)
            self.assertEqual(first.key, second.key)
            self.assertEqual(second.value, {"mode": "dark"})

    def test_scope_uniqueness_is_per_scope(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = self.open_settings_service(connection)

                global_setting = repository.set(
                    scope_type="global",
                    scope_id="default",
                    key="theme",
                    value={"mode": "dark"},
                    actor_id="system",
                )
                profile_setting = repository.set(
                    scope_type="profile",
                    scope_id="profile-1",
                    key="theme",
                    value={"mode": "light"},
                    actor_id="system",
                )

            self.assertNotEqual(global_setting.scope_type, profile_setting.scope_type)
            self.assertEqual(global_setting.value, {"mode": "dark"})
            self.assertEqual(profile_setting.value, {"mode": "light"})

    def test_value_is_stored_as_canonical_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = self.open_settings_service(connection)

                repository.set(
                    scope_type="global",
                    scope_id="default",
                    key="ordered",
                    value={"b": 2, "a": 1},
                    actor_id="system",
                )
                raw_value = connection.execute(
                    """
                    SELECT value_json
                    FROM settings
                    WHERE scope_type = ? AND scope_id = ? AND key = ?
                    """,
                    ("global", "default", "ordered"),
                ).fetchone()[0]

            self.assertEqual(raw_value, json.dumps({"a": 1, "b": 2}, separators=(",", ":")))

    def test_non_string_mapping_keys_are_rejected_without_writing_row_or_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = self.open_settings_service(connection)

                for value in ({1: "integer key"}, {"nested": {1: "integer key"}}):
                    with self.subTest(value=value), self.assertRaises(SettingsValidationError):
                        repository.set(
                            scope_type="global",
                            scope_id="default",
                            key="bad-json",
                            value=value,
                            actor_id="system",
                        )

                row_count = connection.execute("SELECT count(*) FROM settings").fetchone()[0]
                events = SQLiteEventStore(connection).list_events()

            self.assertEqual(row_count, 0)
            self.assertEqual(events, ())

    def test_raw_secret_setting_is_rejected_without_writing_row_or_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = self.open_settings_service(connection)

                with self.assertRaises(SettingsValidationError):
                    repository.set(
                        scope_type="plugin",
                        scope_id="core.models.openai",
                        key="api_key",
                        value="sk-raw-secret",
                        actor_id="system",
                    )

                row_count = connection.execute("SELECT count(*) FROM settings").fetchone()[0]
                events = SQLiteEventStore(connection).list_events()

            self.assertEqual(row_count, 0)
            self.assertEqual(events, ())

    def test_direct_settings_store_rejects_raw_secret_without_writing_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                store = SQLiteSettingsStore(connection)

                with self.assertRaises(SettingsValidationError):
                    store.set_value(
                        scope_type="plugin",
                        scope_id="core.models.openai",
                        key="api_key",
                        value="sk-raw-secret",
                    )

                row_count = connection.execute("SELECT count(*) FROM settings").fetchone()[0]

            self.assertEqual(row_count, 0)

    def test_nested_raw_secret_setting_is_rejected_without_writing_row_or_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = self.open_settings_service(connection)

                with self.assertRaises(SettingsValidationError):
                    repository.set(
                        scope_type="plugin",
                        scope_id="core.models.openai",
                        key="provider",
                        value={"auth": {"api_key": "sk-raw-secret"}},
                        actor_id="system",
                    )

                row_count = connection.execute("SELECT count(*) FROM settings").fetchone()[0]
                events = SQLiteEventStore(connection).list_events()

            self.assertEqual(row_count, 0)
            self.assertEqual(events, ())

    def test_generic_cookie_and_credential_settings_are_rejected_without_durable_writes(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = self.open_settings_service(connection)

                for key in (
                    "cookie",
                    "cookies",
                    "credentials",
                    "providerBearerTokens",
                    "providerOauthTokens",
                    "signingPrivateKeys",
                    "providerAuthorizations",
                    "OpenAIAPIKey",
                    "openai_tokens",
                    "input_tokens",
                    "output_tokens",
                    "SecretRef",
                    "secret-ref",
                ):
                    with self.subTest(key=key), self.assertRaises(SettingsValidationError):
                        repository.set(
                            scope_type="plugin",
                            scope_id="ai.branespace.example",
                            key=key,
                            value="session=private",
                            actor_id="system",
                        )

                row_count = connection.execute("SELECT count(*) FROM settings").fetchone()[0]
                events = SQLiteEventStore(connection).list_events()

            self.assertEqual(row_count, 0)
            self.assertEqual(events, ())

    def test_non_negative_token_metrics_remain_valid_settings(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = self.open_settings_service(connection)
                metrics = {
                    "tokens": 42,
                    "max_tokens": 512,
                    "input_tokens": 12,
                    "output_tokens": 8,
                    "total_tokens": 20,
                    "openai_tokens": 20,
                }

                for key, value in metrics.items():
                    with self.subTest(key=key):
                        setting = repository.set(
                            scope_type="plugin",
                            scope_id="ai.branespace.example",
                            key=key,
                            value=value,
                            actor_id="system",
                        )
                        self.assertEqual(setting.value, value)

                row_count = connection.execute("SELECT count(*) FROM settings").fetchone()[0]
                events = SQLiteEventStore(connection).list_events()

            self.assertEqual(row_count, len(metrics))
            self.assertEqual(len(events), len(metrics))

    def test_scalar_raw_secret_shaped_setting_is_rejected_without_writing_row_or_event(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = self.open_settings_service(connection)

                with self.assertRaises(SettingsValidationError):
                    repository.set(
                        scope_type="plugin",
                        scope_id="core.models.openai",
                        key="endpoint",
                        value="sk-live-not-a-setting",
                        actor_id="system",
                    )

                row_count = connection.execute("SELECT count(*) FROM settings").fetchone()[0]
                events = SQLiteEventStore(connection).list_events()

            self.assertEqual(row_count, 0)
            self.assertEqual(events, ())

    def test_secret_reference_setting_is_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = self.open_settings_service(connection)

                setting = repository.set(
                    scope_type="plugin",
                    scope_id="core.models.openai",
                    key="api_key",
                    value={"secret_ref": "local:openai-api-key"},
                    actor_id="system",
                )

            self.assertEqual(setting.value, {"secret_ref": "local:openai-api-key"})

    def test_malformed_secret_reference_setting_is_rejected_without_writing_row_or_event(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = self.open_settings_service(connection)

                with self.assertRaises(SettingsValidationError):
                    repository.set(
                        scope_type="plugin",
                        scope_id="core.models.openai",
                        key="api_key",
                        value={"secret_ref": "local:"},
                        actor_id="system",
                    )

                row_count = connection.execute("SELECT count(*) FROM settings").fetchone()[0]
                events = SQLiteEventStore(connection).list_events()

            self.assertEqual(row_count, 0)
            self.assertEqual(events, ())

    def test_lifecycle_shaped_secret_reference_setting_is_rejected_without_writing_row_or_event(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = self.open_settings_service(connection)

                with self.assertRaises(SettingsValidationError):
                    repository.set(
                        scope_type="plugin",
                        scope_id="core.models.openai",
                        key="provider",
                        value={
                            "secret_ref": "os:shared.openai.team",
                            "namespace": "os",
                            "origin": {
                                "surface": "cli",
                                "authority": "trusted_local_command",
                            },
                        },
                        actor_id="system",
                    )

                row_count = connection.execute("SELECT count(*) FROM settings").fetchone()[0]
                events = SQLiteEventStore(connection).list_events()

            self.assertEqual(row_count, 0)
            self.assertEqual(events, ())

    def test_nested_malformed_secret_reference_is_rejected_without_writing_row_or_event(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = self.open_settings_service(connection)

                with self.assertRaises(SettingsValidationError):
                    repository.set(
                        scope_type="plugin",
                        scope_id="core.models.openai",
                        key="provider",
                        value={"auth": {"api_key": {"secret_ref": "local:"}}},
                        actor_id="system",
                    )

                row_count = connection.execute("SELECT count(*) FROM settings").fetchone()[0]
                events = SQLiteEventStore(connection).list_events()

            self.assertEqual(row_count, 0)
            self.assertEqual(events, ())

    def test_setting_write_appends_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = self.open_settings_service(connection)

                repository.set(
                    scope_type="global",
                    scope_id="default",
                    key="theme",
                    value={"mode": "dark"},
                    actor_id="system",
                )
                events = SQLiteEventStore(connection).list_events()

            self.assertEqual(len(events), 1)
            self.assertEqual(events[0].event_type, "kernel.setting.set")
            self.assertEqual(events[0].actor_id, "system")
            self.assertEqual(events[0].source, "kernel.settings")
            self.assertEqual(
                events[0].payload,
                {
                    "scope_type": "global",
                    "scope_id": "default",
                    "key": "theme",
                    "value": {"mode": "dark"},
                },
            )

    def test_setting_write_rolls_back_if_event_append_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = SettingsService(
                    settings=SQLiteSettingsStore(connection),
                    events=FailingEventRepository(),
                    transactions=SQLiteUnitOfWork(connection),
                )

                with self.assertRaises(RuntimeError):
                    repository.set(
                        scope_type="global",
                        scope_id="default",
                        key="theme",
                        value={"mode": "dark"},
                        actor_id="system",
                    )

                row_count = connection.execute("SELECT count(*) FROM settings").fetchone()[0]
                events = SQLiteEventStore(connection).list_events()

            self.assertEqual(row_count, 0)
            self.assertEqual(events, ())

    def test_setting_write_does_not_rollback_existing_transaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = self.open_settings_service(connection)

                connection.execute("BEGIN IMMEDIATE")
                try:
                    with self.assertRaises(TransactionError):
                        repository.set(
                            scope_type="global",
                            scope_id="default",
                            key="theme",
                            value={"mode": "dark"},
                            actor_id="system",
                        )

                    self.assertTrue(connection.in_transaction)
                finally:
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")

    def test_scope_type_scope_id_and_key_are_required(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = self.open_settings_service(connection)

                for field_name in ("scope_type", "scope_id", "key"):
                    kwargs = {
                        "scope_type": "global",
                        "scope_id": "default",
                        "key": "theme",
                        "value": {"mode": "dark"},
                        "actor_id": "system",
                    }
                    kwargs[field_name] = ""
                    with self.assertRaises(SettingsValidationError):
                        repository.set(**kwargs)

                with self.assertRaises(SettingsValidationError):
                    repository.set(
                        scope_type=" global ",
                        scope_id="default",
                        key="theme",
                        value={"mode": "dark"},
                        actor_id="system",
                    )

                row_count = connection.execute("SELECT count(*) FROM settings").fetchone()[0]

            self.assertEqual(row_count, 0)

    def test_read_settings_contains_sqlite_valid_oversized_integer(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            payload_json = '{"n":' + ("9" * 5_000) + "}"
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    INSERT INTO settings (scope_type, scope_id, key, value_json)
                    VALUES (?, ?, ?, ?)
                    """,
                    ("global", "default", "oversized", payload_json),
                )

            with self.assertRaises(SettingsReadError):
                read_settings_for_scope(
                    database_path(app_home),
                    scope_type="global",
                    scope_id="default",
                    limit=50,
                )

    def open_initialized_connection(self, tmpdir: str):
        app_home = ensure_home(Path(tmpdir) / ".branespace")
        initialize_database(app_home)
        return connect_database(database_path(app_home))

    def open_settings_service(self, connection):
        return SettingsService(
            settings=SQLiteSettingsStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        )


class FailingEventRepository:
    def append(self, **_kwargs):
        raise RuntimeError("event append failed")


if __name__ == "__main__":
    unittest.main()
