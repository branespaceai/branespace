from __future__ import annotations

import tempfile
import unittest
from json import dumps
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.extensions.plugins.store import read_plugin_lifecycle_records
from tests.support.substrate.home import initialized_home


class HttpPluginSettingsSchemaSurfaceTests(unittest.TestCase):
    def test_plugin_settings_schemas_endpoint_projects_declared_catalog_without_activation(
        self,
    ) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugin-sources"
            write_manifest(
                plugin_source_root / "fixture.with-settings" / "plugin.json",
                plugin_id="ai.branespace.fixture.with.settings",
                settings_schema={
                    "type": "object",
                    "properties": {
                        "theme": {"type": "string"},
                    },
                },
            )
            write_manifest(
                plugin_source_root / "fixture.empty-settings" / "plugin.json",
                plugin_id="ai.branespace.fixture.empty.settings",
                settings_schema={},
            )

            with TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                )
            ) as client:
                response = client.get("/api/v1/plugin-settings-schemas")

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json(),
                {
                    "source_roots": [str(plugin_source_root), str(app_home / "plugins")],
                    "source_discovered_count": 2,
                    "source_error_count": 0,
                    "source_conflict_count": 0,
                    "source_errors": [],
                    "source_conflicts": [],
                    "declared_count": 1,
                    "schemas": [
                        {
                            "plugin_id": "ai.branespace.fixture.with.settings",
                            "schema": {
                                "type": "object",
                                "properties": {
                                    "theme": {"type": "string"},
                                },
                            },
                        },
                    ],
                    "settings_action_count": 0,
                    "settings_actions": [],
                },
            )
            self.assertEqual(read_plugin_lifecycle_records(database_path(app_home)), ())


def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    settings_schema: dict[str, object],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        dumps(
            {
                "id": plugin_id,
                "name": plugin_id,
                "version": "0.1.0",
                "type": "feature",
                "entrypoints": {},
                "capabilities": {
                    "provides": [],
                    "requires": [],
                },
                "brane_types": [],
                "relation_types": [],
                "event_types": [],
                "projections": [],
                "streams": [],
                "migrations": [],
                "settings_schema": settings_schema,
            }
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    unittest.main()
