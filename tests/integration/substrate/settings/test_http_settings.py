from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.settings.store import SQLiteSettingsStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.settings import Setting
from branespace.kernel.services.substrate.settings.service import SettingsService
from tests.integration.substrate.settings.test_selected_settings_inspection import settings_client


class HttpSettingSurfaceTests(unittest.TestCase):
    def test_settings_endpoint_returns_bounded_scoped_setting_slice(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
            api_key = set_setting(
                app_home,
                scope_type="plugin",
                scope_id="core.models.openai",
                key="api_key",
                value={"secret_ref": "local:openai-api-key"},
            )
            model = set_setting(
                app_home,
                scope_type="plugin",
                scope_id="core.models.openai",
                key="model",
                value="gpt-test",
            )
            set_setting(
                app_home,
                scope_type="plugin",
                scope_id="core.models.local",
                key="model",
                value="local-test",
            )
            expected_settings = tuple(sorted((api_key, model), key=lambda setting: setting.key))[:1]

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/settings",
                params={
                    "scope_type": "plugin",
                    "scope_id": "core.models.openai",
                    "limit": 1,
                },
            )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json(),
                {
                    "app_home": str(app_home),
                    "database_error": None,
                    "scope_type": "plugin",
                    "scope_id": "core.models.openai",
                    "limit": 1,
                    "returned_count": 1,
                    "settings": [setting_response(setting) for setting in expected_settings],
                },
            )

    def test_settings_endpoint_reports_lost_database_without_recreating_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            initialize_selected_core(app_home)
            provider = select_core_storage(app_home).plugin_configuration_storage()
            database_path(app_home).unlink()
            response = settings_client(app_home, provider).get(
                "/api/v1/settings",
                params={
                    "scope_type": "global",
                    "scope_id": "default",
                },
            )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json(),
                {
                    "app_home": str(app_home),
                    "database_error": "settings registry could not be read.",
                    "scope_type": "global",
                    "scope_id": "default",
                    "limit": 50,
                    "returned_count": 0,
                    "settings": [],
                },
            )
            self.assertFalse(database_path(app_home).exists())

    def test_settings_endpoint_requires_scope_query_parameters(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)

            response = TestClient(create_server_app(app_home=app_home)).get("/api/v1/settings")

            self.assertEqual(response.status_code, 422)

    def test_settings_endpoint_rejects_padded_scope_identifiers(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
            client = TestClient(create_server_app(app_home=app_home))

            for field_name, params in (
                (
                    "scope_type",
                    {"scope_type": "\tglobal", "scope_id": "default"},
                ),
                (
                    "scope_id",
                    {"scope_type": "global", "scope_id": "default\t"},
                ),
            ):
                with self.subTest(field_name=field_name):
                    response = client.get("/api/v1/settings", params=params)

                    self.assertEqual(response.status_code, 422)
                    self.assertEqual(
                        response.json(),
                        {"detail": f"{field_name} must not be empty or padded."},
                    )


def set_setting(
    app_home: Path,
    *,
    scope_type: str,
    scope_id: str,
    key: str,
    value: Any,
) -> Setting:
    with closing(connect_database(database_path(app_home))) as connection:
        return SettingsService(
            settings=SQLiteSettingsStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).set(
            scope_type=scope_type,
            scope_id=scope_id,
            key=key,
            value=value,
            actor_id="system",
        )


def setting_response(setting: Setting) -> dict[str, object]:
    return {
        "scope_type": setting.scope_type,
        "scope_id": setting.scope_id,
        "key": setting.key,
        "value": to_json_compatible(setting.value),
        "created_at": setting.created_at,
        "updated_at": setting.updated_at,
    }


if __name__ == "__main__":
    unittest.main()
