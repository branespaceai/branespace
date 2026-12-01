from __future__ import annotations

import tempfile
import unittest
from json import dumps
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.server.application.main import create_server_app
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.extensions.plugins.store import read_plugin_lifecycle_records
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.support.substrate.home import initialized_home


class HttpCapabilitySurfaceTests(unittest.TestCase):
    def test_capabilities_endpoint_projects_declared_catalog_without_active_providers(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugin-sources"
            write_manifest(
                plugin_source_root / "fixture.provider" / "plugin.json",
                plugin_id="ai.branespace.fixture.provider",
                provides=("fixture.echo",),
            )
            write_manifest(
                plugin_source_root / "fixture.consumer" / "plugin.json",
                plugin_id="ai.branespace.fixture.consumer",
                requires=("fixture.echo",),
            )

            app = create_server_app(app_home=app_home, plugin_source_roots=(plugin_source_root,))
            with TestClient(app) as client:
                response = client.get("/api/v1/capabilities")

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
                    "declared_count": 2,
                    "provided_count": 1,
                    "required_count": 1,
                    "active_provider_count": 0,
                    "declarations": [
                        {
                            "capability_name": "fixture.echo",
                            "plugin_id": "ai.branespace.fixture.provider",
                            "direction": "provides",
                            "risk_class": "low",
                        },
                        {
                            "capability_name": "fixture.echo",
                            "plugin_id": "ai.branespace.fixture.consumer",
                            "direction": "requires",
                            "risk_class": None,
                        },
                    ],
                },
            )
            self.assertEqual(read_plugin_lifecycle_records(database_path(app_home)), ())

    def test_server_without_selected_storage_refuses_without_creating_a_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            with self.assertRaises(CoreStorageUnavailable):
                create_server_app(app_home=app_home, plugin_source_roots=())
            self.assertFalse(app_home.exists())


def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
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
                    "provides": [
                        {
                            "name": capability_name,
                            "risk_class": "low",
                        }
                        for capability_name in provides
                    ],
                    "requires": list(requires),
                },
                "brane_types": [],
                "relation_types": [],
                "event_types": [],
                "projections": [],
                "streams": [],
                "migrations": [],
                "settings_schema": {},
            }
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    unittest.main()
