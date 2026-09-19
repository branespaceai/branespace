from __future__ import annotations

import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.runtime.plugins.manifest_io import load_plugin_manifest
from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.server.application.main import create_server_app
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE,
    PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE,
    PluginRuntimeLoadState,
    load_plugin_runtime_providers,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.extensions.plugins import ManifestValidationPhase
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.plugins.catalog import CONFORMANCE_PLUGIN_SOURCE_ROOT

PLUGIN_SOURCE_ROOT = CONFORMANCE_PLUGIN_SOURCE_ROOT
PLUGIN_DIR = PLUGIN_SOURCE_ROOT / "system.runtime_probe"
MANIFEST_PATH = PLUGIN_DIR / "plugin.json"
PLUGIN_ID = "ai.branespace.system.runtime_probe"


class SystemRuntimeProbePluginTests(unittest.TestCase):
    def test_source_catalog_discovers_runtime_probe_without_importing_runtime(
        self,
    ) -> None:
        sys.modules.pop("runtime_probe", None)

        discovery = discover_source_plugins((PLUGIN_SOURCE_ROOT,))

        records_by_id = {record.manifest.id: record for record in discovery.records}
        self.assertIn(PLUGIN_ID, records_by_id)
        record = records_by_id[PLUGIN_ID]
        self.assertEqual(Path(record.manifest_path), MANIFEST_PATH)
        self.assertEqual(record.manifest.name, "System Runtime Probe")
        self.assertEqual(record.manifest.type, "system")
        self.assertEqual(record.manifest.entrypoints, {"python": "runtime_probe:register"})
        self.assertEqual(record.manifest.capabilities.provides, ())
        self.assertEqual(record.manifest.capabilities.requires, ())
        self.assertNotIn("runtime_probe", sys.modules)

    def test_runtime_probe_activation_manifest_is_minimal_and_executable(
        self,
    ) -> None:
        manifest = load_plugin_manifest(
            MANIFEST_PATH,
            phase=ManifestValidationPhase.ACTIVATION,
        )

        self.assertEqual(manifest.id, PLUGIN_ID)
        self.assertEqual(manifest.name, "System Runtime Probe")
        self.assertEqual(manifest.version, "0.1.0")
        self.assertEqual(manifest.type, "system")
        self.assertEqual(manifest.entrypoints, {"python": "runtime_probe:register"})
        self.assertEqual(manifest.capabilities.provides, ())
        self.assertEqual(manifest.capabilities.requires, ())
        self.assertEqual(manifest.brane_types, ())
        self.assertEqual(manifest.relation_types, ())
        self.assertEqual(manifest.event_types, ())
        self.assertEqual(manifest.projections, ())
        self.assertEqual(manifest.streams, ())
        self.assertEqual(manifest.migrations, ())
        self.assertEqual(manifest.settings_schema, {})

    def test_runtime_probe_records_one_observation_after_explicit_activation_and_lifespan(
        self,
    ) -> None:
        sys.modules.pop("runtime_probe", None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_runtime_probe(app_home)

            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            probe_result = next(
                result for result in runtime_result.plugin_results if result.plugin_id == PLUGIN_ID
            )

            self.assertIs(probe_result.state, PluginRuntimeLoadState.LOADED)
            self.assertEqual(probe_result.provider_ids, ())
            self.assertEqual(runtime_result.active_capabilities.descriptors(), ())
            self.assertEqual(len(runtime_result.app_lifecycle_hooks), 1)
            self.assertEqual(runtime_result.app_lifecycle_hooks[0].hook_plugin_id, PLUGIN_ID)
            self.assertEqual(runtime_result.app_lifecycle_hooks[0].hook_id, "ready")
            self.assertEqual(
                runtime_result.app_lifecycle_hooks[0].signal_name,
                "app.lifecycle.ready",
            )

            app_without_lifespan = create_server_app(
                app_home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            response_without_lifespan = TestClient(app_without_lifespan).get(
                "/api/v1/plugins/runtime"
            )

            self.assertEqual(response_without_lifespan.status_code, 200)
            self.assertFalse(app_without_lifespan.state.plugin_runtime.started)
            self.assertIsNone(response_without_lifespan.json()["app_lifecycle_ready_delivery"])
            self.assertEqual(read_runtime_probe_observation_events(app_home), ())

            app = create_server_app(
                app_home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            with TestClient(app) as client:
                response = client.get("/api/v1/plugins/runtime")

            events = read_runtime_probe_observation_events(app_home)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()["started"])
            self.assertEqual(response.json()["app_lifecycle_ready_delivery"]["delivered_count"], 1)
            self.assertEqual(response.json()["app_lifecycle_ready_delivery"]["failed_count"], 0)
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0].event_type, PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE)
            self.assertEqual(events[0].source, PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE)
            self.assertEqual(events[0].actor_id, PLUGIN_ID)
            self.assertEqual(
                events[0].payload,
                {
                    "plugin_id": PLUGIN_ID,
                    "hook_id": "ready",
                    "signal_name": "app.lifecycle.ready",
                    "kind": "ready",
                    "data": {"probe": "app_lifecycle_ready"},
                },
            )

    def test_runtime_probe_source_only_state_records_no_observation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            runtime_json = observe_with_lifespan(app_home)

            self.assertEqual(read_runtime_probe_observation_events(app_home), ())
            probe_result = next(
                result
                for result in runtime_json["plugin_results"]
                if result["plugin_id"] == PLUGIN_ID
            )
            self.assertEqual(probe_result["state"], "skipped_not_activated")
            self.assertEqual(runtime_json["loaded_plugin_count"], 0)
            self.assertEqual(runtime_json["app_lifecycle_hook_count"], 0)
            self.assertEqual(runtime_json["app_lifecycle_ready_delivery"]["delivered_count"], 0)

    def test_runtime_probe_enabled_but_not_activated_state_records_no_observation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            enable_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            runtime_json = observe_with_lifespan(app_home)

            self.assertEqual(read_runtime_probe_observation_events(app_home), ())
            probe_result = next(
                result
                for result in runtime_json["plugin_results"]
                if result["plugin_id"] == PLUGIN_ID
            )
            self.assertEqual(probe_result["state"], "skipped_not_activated")
            self.assertEqual(runtime_json["loaded_plugin_count"], 0)
            self.assertEqual(runtime_json["app_lifecycle_hook_count"], 0)
            self.assertEqual(runtime_json["app_lifecycle_ready_delivery"]["delivered_count"], 0)

    def test_runtime_probe_disabled_after_activation_records_no_observation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_runtime_probe(app_home)
            disable_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            runtime_json = observe_with_lifespan(app_home)

            self.assertEqual(read_runtime_probe_observation_events(app_home), ())
            probe_result = next(
                result
                for result in runtime_json["plugin_results"]
                if result["plugin_id"] == PLUGIN_ID
            )
            self.assertEqual(probe_result["state"], "skipped_not_activated")
            self.assertEqual(runtime_json["loaded_plugin_count"], 0)
            self.assertEqual(runtime_json["app_lifecycle_hook_count"], 0)
            self.assertEqual(runtime_json["app_lifecycle_ready_delivery"]["delivered_count"], 0)


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


def install_enable_activate_runtime_probe(app_home: Path) -> None:
    install_plugin(
        home=app_home,
        plugin_id=PLUGIN_ID,
        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    activate_plugin(
        home=app_home,
        plugin_id=PLUGIN_ID,
        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def observe_with_lifespan(app_home: Path) -> dict:
    app = create_server_app(
        app_home=app_home,
        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
    )
    with TestClient(app) as client:
        response = client.get("/api/v1/plugins/runtime")
    return response.json()


def read_runtime_probe_observation_events(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(
            event
            for event in SQLiteEventStore(connection).list_events()
            if event.event_type == PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE
        )


if __name__ == "__main__":
    unittest.main()
