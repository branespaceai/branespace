from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from json import dumps, loads
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.features.extensions.plugin_management.composition import (
    AppActivatedPluginContractReader,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PluginLifecycleState,
    PluginManifest,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from tests.integration.substrate.operational import test_notifications_http as http


class HttpActivatedPluginContractSurfaceTests(unittest.TestCase):
    def test_activated_plugin_contracts_endpoint_projects_only_activated_contracts(
        self,
    ) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir).resolve()
            app_home = ensure_home(root / ".branespace")
            plugin_source_root = root / "plugin-sources"
            activated_path = write_manifest(
                plugin_source_root / "fixture.activated" / "plugin.json",
                plugin_id="ai.branespace.fixture.activated",
                provides=("fixture.message.write",),
                requires=("fixture.model.infer",),
                event_types=("fixture.message.created",),
                settings_schema={
                    "type": "object",
                    "properties": {"model": {"type": "string"}},
                },
                connection_types=(valid_connection_type(),),
            )
            write_manifest(
                plugin_source_root / "fixture.source-only" / "plugin.json",
                plugin_id="ai.branespace.fixture.source_only",
                event_types=("fixture.source_only.created",),
            )
            initialize_selected_core(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, activated_path)
                activated_manifest = load_manifest(activated_path)
                append_activation_success(events, activated_path, activated_manifest)

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                )
            ).get("/api/v1/activated-plugin-contracts")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["source_discovered_count"], 2)
        self.assertEqual(body["activated_plugin_count"], 1)
        self.assertEqual(body["declared_contract_count"], 1)
        self.assertEqual(body["capability_declared_count"], 2)
        self.assertEqual(body["settings_schema_count"], 1)
        self.assertEqual(body["connection_type_count"], 1)
        self.assertEqual(
            body["contracts"],
            [
                {
                    "kind": "event_type",
                    "contract_name": "fixture.message.created",
                    "plugin_id": "ai.branespace.fixture.activated",
                }
            ],
        )
        self.assertEqual(
            body["connection_types"],
            [
                {
                    "plugin_id": "ai.branespace.fixture.activated",
                    "connection_type_id": "ai.branespace.provider.openai.connection.account",
                    "display_name": "OpenAI",
                    "aliases": ["openai"],
                    "settings_schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {},
                        "required": [],
                    },
                    "secret_requirements": {
                        "api_key": {
                            "kind": "api_key",
                            "required": True,
                            "display_name": "API key",
                        }
                    },
                    "advertised_roles": ["model.infer"],
                    "default_recommended": True,
                    "digest": body["connection_types"][0]["digest"],
                }
            ],
        )
        self.assertTrue(body["connection_types"][0]["digest"].startswith("sha256:"))

    def test_activated_plugin_contracts_endpoint_is_read_only_when_database_is_missing(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir).resolve()
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            write_manifest(
                plugin_source_root / "fixture.source" / "plugin.json",
                plugin_id="ai.branespace.fixture.source",
                event_types=("fixture.source.created",),
            )

            response = TestClient(
                http.create_asgi_app(
                    services=http.HttpServices(
                        status_service=http.StaticStatusService(http.KernelStatus(checks=())),
                        activated_plugin_contract_reader=AppActivatedPluginContractReader(
                            app_home=app_home,
                            plugin_source_roots=(plugin_source_root,),
                        ),
                    )
                )
            ).get("/api/v1/activated-plugin-contracts")

            self.assertFalse(app_home.exists())

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["source_discovered_count"], 1)
        self.assertEqual(body["activated_plugin_count"], 0)
        self.assertEqual(body["lifecycle_error"], "selected storage unavailable")
        self.assertEqual(body["activation_error"], "selected storage unavailable")


def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
    event_types: tuple[str, ...] = (),
    settings_schema: dict[str, object] | None = None,
    connection_types: tuple[dict[str, object], ...] = (),
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        dumps(
            {
                "id": plugin_id,
                "name": plugin_id,
                "version": "0.1.0",
                "type": "feature",
                "entrypoints": {"python": "fixture.module:Plugin"},
                "capabilities": {
                    "provides": [
                        {"name": capability, "risk_class": "low"} for capability in provides
                    ],
                    "requires": list(requires),
                },
                "brane_types": [],
                "relation_types": [],
                "event_types": list(event_types),
                "projections": [],
                "streams": [],
                "migrations": [],
                "settings_schema": settings_schema if settings_schema is not None else {},
                "connection_types": list(connection_types),
            }
        ),
        encoding="utf-8",
    )
    return path


def load_manifest(path: Path) -> PluginManifest:
    return PluginManifest.from_mapping(loads(path.read_text(encoding="utf-8")))


def install_enabled(lifecycle: SQLitePluginLifecycleStore, manifest_path: Path) -> None:
    manifest = load_manifest(manifest_path)
    lifecycle.install(
        plugin_id=manifest.id,
        name=manifest.name,
        version=manifest.version,
        source_root=str(manifest_path.parent.parent),
        manifest_path=str(manifest_path),
    )
    lifecycle.update_state(plugin_id=manifest.id, state=PluginLifecycleState.ENABLED)


def append_activation_success(
    events: SQLiteEventStore,
    manifest_path: Path,
    manifest: PluginManifest,
) -> None:
    events.append(
        event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
        actor_id=None,
        source=PLUGIN_EVENT_SOURCE,
        payload={
            "plugin_id": manifest.id,
            "name": manifest.name,
            "version": manifest.version,
            "manifest_path": str(manifest_path),
            "manifest_digest": manifest_contract_digest(manifest),
        },
    )


def valid_connection_type() -> dict[str, object]:
    return {
        "id": "ai.branespace.provider.openai.connection.account",
        "display_name": "OpenAI",
        "aliases": ["openai"],
        "settings_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {},
            "required": [],
        },
        "secret_requirements": {
            "api_key": {
                "kind": "api_key",
                "required": True,
                "display_name": "API key",
            }
        },
        "advertised_roles": ["model.infer"],
        "default_recommended": True,
    }


if __name__ == "__main__":
    unittest.main()
