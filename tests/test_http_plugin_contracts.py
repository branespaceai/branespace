from __future__ import annotations

import tempfile
import unittest
from json import dumps
from pathlib import Path

from fastapi.testclient import TestClient


class HttpPluginContractSurfaceTests(unittest.TestCase):
    def test_plugin_contracts_endpoint_projects_declared_catalog_without_activation(
        self,
    ) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            write_manifest(
                plugin_source_root / "fixture.first" / "plugin.json",
                plugin_id="ai.branespace.fixture.first",
                brane_types=("fixture.conversation",),
                relation_types=("fixture.references",),
                event_types=("fixture.message.created",),
                projections=("fixture.conversation.list",),
                streams=("fixture.tokens",),
            )
            write_manifest(
                plugin_source_root / "fixture.second" / "plugin.json",
                plugin_id="ai.branespace.fixture.second",
                event_types=("fixture.message.created",),
            )

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                )
            ).get("/api/v1/plugin-contracts")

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
                    "declared_count": 6,
                    "brane_type_count": 1,
                    "relation_type_count": 1,
                    "event_type_count": 2,
                    "projection_count": 1,
                    "stream_count": 1,
                    "declarations": [
                        {
                            "kind": "brane_type",
                            "contract_name": "fixture.conversation",
                            "plugin_id": "ai.branespace.fixture.first",
                        },
                        {
                            "kind": "event_type",
                            "contract_name": "fixture.message.created",
                            "plugin_id": "ai.branespace.fixture.first",
                        },
                        {
                            "kind": "event_type",
                            "contract_name": "fixture.message.created",
                            "plugin_id": "ai.branespace.fixture.second",
                        },
                        {
                            "kind": "projection",
                            "contract_name": "fixture.conversation.list",
                            "plugin_id": "ai.branespace.fixture.first",
                        },
                        {
                            "kind": "relation_type",
                            "contract_name": "fixture.references",
                            "plugin_id": "ai.branespace.fixture.first",
                        },
                        {
                            "kind": "stream",
                            "contract_name": "fixture.tokens",
                            "plugin_id": "ai.branespace.fixture.first",
                        },
                    ],
                },
            )
            self.assertFalse(app_home.exists())


def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    brane_types: tuple[str, ...] = (),
    relation_types: tuple[str, ...] = (),
    event_types: tuple[str, ...] = (),
    projections: tuple[str, ...] = (),
    streams: tuple[str, ...] = (),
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
                "brane_types": list(brane_types),
                "relation_types": list(relation_types),
                "event_types": list(event_types),
                "projections": list(projections),
                "streams": list(streams),
                "migrations": [],
                "settings_schema": {},
            }
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    unittest.main()
