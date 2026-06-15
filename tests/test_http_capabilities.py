from __future__ import annotations

import tempfile
import unittest
from json import dumps
from pathlib import Path

from fastapi.testclient import TestClient


class HttpCapabilitySurfaceTests(unittest.TestCase):
    def test_capabilities_endpoint_projects_declared_catalog_without_active_providers(
        self,
    ) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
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

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                )
            ).get("/api/v1/capabilities")

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json(),
                {
                    "source_roots": [str(plugin_source_root)],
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
                "permissions": [],
                "migrations": [],
                "settings_schema": {},
            }
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    unittest.main()
