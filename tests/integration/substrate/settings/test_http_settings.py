from __future__ import annotations

import unittest
from contextlib import closing
from pathlib import Path
from typing import Any

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.server.application.main import create_server_app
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
from tests.support.http.local_server import LocalHttpTestCase
from tests.support.substrate.home import initialized_home


class HttpSettingSurfaceTests(LocalHttpTestCase):
    def test_settings_endpoint_returns_bounded_scoped_setting_slice(self) -> None:
        app_home = initialized_home(self.new_root())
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

        response = self.client(create_server_app(app_home=app_home)).get(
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
        app_home = initialized_home(self.new_root())
        selected = self.enterContext(select_core_storage(app_home))
        provider = selected.plugin_configuration_storage()
        database_path(app_home).unlink()
        client = self.enterContext(closing(settings_client(app_home, provider)))
        response = client.get(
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
        app_home = initialized_home(self.new_root())

        response = self.client(create_server_app(app_home=app_home)).get("/api/v1/settings")

        self.assertEqual(response.status_code, 422)

    def test_settings_endpoint_rejects_padded_scope_identifiers(self) -> None:
        app_home = initialized_home(self.new_root())
        client = self.client(create_server_app(app_home=app_home))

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
