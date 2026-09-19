from __future__ import annotations

import json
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
from branespace.kernel.domain.governance.permissions import RiskClass
from tests.support.plugins.catalog import CONFORMANCE_PLUGIN_SOURCE_ROOT

PLUGIN_SOURCE_ROOT = CONFORMANCE_PLUGIN_SOURCE_ROOT
PLUGIN_DIR = PLUGIN_SOURCE_ROOT / "system.provider_probe"
MANIFEST_PATH = PLUGIN_DIR / "plugin.json"
PLUGIN_ID = "ai.branespace.system.provider_probe"
PROVIDER_ID = "ai.branespace.system.provider_probe.default"
CAPABILITY_NAME = "system.provider_probe.observe"
RUNTIME_MODULE_NAME = "provider_probe"
MISMATCHED_CAPABILITY_NAME = "system.provider_probe.other"


class SystemProviderProbePluginTests(unittest.TestCase):
    def test_source_catalog_discovers_provider_probe_without_importing_runtime(
        self,
    ) -> None:
        sys.modules.pop(RUNTIME_MODULE_NAME, None)

        discovery = discover_source_plugins((PLUGIN_SOURCE_ROOT,))

        records_by_id = {record.manifest.id: record for record in discovery.records}
        self.assertIn(PLUGIN_ID, records_by_id)
        record = records_by_id[PLUGIN_ID]
        self.assertEqual(Path(record.manifest_path), MANIFEST_PATH)
        self.assertEqual(record.manifest.name, "System Provider Probe")
        self.assertEqual(record.manifest.type, "system")
        self.assertEqual(record.manifest.entrypoints, {"python": "provider_probe:register"})
        self.assertEqual(record.manifest.capabilities.requires, ())
        self.assertEqual(len(record.manifest.capabilities.provides), 1)
        provided = record.manifest.capabilities.provides[0]
        self.assertEqual(provided.name, CAPABILITY_NAME)
        self.assertIs(provided.risk_class, RiskClass.LOW)
        self.assertNotIn(RUNTIME_MODULE_NAME, sys.modules)

    def test_provider_probe_activation_manifest_is_minimal_and_executable(
        self,
    ) -> None:
        manifest = load_plugin_manifest(
            MANIFEST_PATH,
            phase=ManifestValidationPhase.ACTIVATION,
        )

        self.assertEqual(manifest.id, PLUGIN_ID)
        self.assertEqual(manifest.name, "System Provider Probe")
        self.assertEqual(manifest.version, "0.1.0")
        self.assertEqual(manifest.type, "system")
        self.assertEqual(manifest.entrypoints, {"python": "provider_probe:register"})
        self.assertEqual(manifest.capabilities.requires, ())
        self.assertEqual(len(manifest.capabilities.provides), 1)
        provided = manifest.capabilities.provides[0]
        self.assertEqual(provided.name, CAPABILITY_NAME)
        self.assertIs(provided.risk_class, RiskClass.LOW)
        self.assertEqual(manifest.brane_types, ())
        self.assertEqual(manifest.relation_types, ())
        self.assertEqual(manifest.event_types, ())
        self.assertEqual(manifest.projections, ())
        self.assertEqual(manifest.streams, ())
        self.assertEqual(manifest.migrations, ())
        self.assertEqual(manifest.settings_schema, {})

    def test_provider_probe_registers_one_active_provider_after_explicit_activation(
        self,
    ) -> None:
        sys.modules.pop(RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_provider_probe(app_home)

            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            probe_result = provider_probe_load_result(runtime_result.plugin_results)
            self.assertIs(probe_result.state, PluginRuntimeLoadState.LOADED)
            self.assertEqual(probe_result.provider_ids, (PROVIDER_ID,))
            self.assertEqual(probe_result.provider_handler_ids, (PROVIDER_ID,))
            self.assertEqual(runtime_result.provider_handler_count, 1)
            self.assertEqual(
                tuple(handler.provider_id for handler in runtime_result.provider_handlers),
                (PROVIDER_ID,),
            )
            self.assertEqual(runtime_result.app_lifecycle_hooks, ())
            descriptors = runtime_result.active_capabilities.descriptors()
            self.assertEqual(len(descriptors), 1)
            descriptor = descriptors[0]
            self.assertEqual(descriptor.provider_id, PROVIDER_ID)
            self.assertEqual(descriptor.provider_plugin_id, PLUGIN_ID)
            self.assertEqual(descriptor.capability_name, CAPABILITY_NAME)
            self.assertIs(descriptor.risk_class, RiskClass.LOW)
            self.assertEqual(
                runtime_result.active_capabilities.providers_for(CAPABILITY_NAME),
                (PROVIDER_ID,),
            )
            self.assertNotIn(RUNTIME_MODULE_NAME, sys.modules)

    def test_provider_probe_activation_without_runtime_loading_does_not_import_runtime(
        self,
    ) -> None:
        sys.modules.pop(RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            install_enable_activate_provider_probe(app_home)

            self.assertNotIn(RUNTIME_MODULE_NAME, sys.modules)
            self.assertEqual(read_runtime_observation_event_types(app_home), ())

    def test_provider_probe_http_runtime_inspection_reports_provider_without_start_work(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_provider_probe(app_home)

            app = create_server_app(
                app_home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            response = TestClient(app).get("/api/v1/plugins/runtime")

            self.assertEqual(response.status_code, 200)
            body = response.json()
            probe_result = provider_probe_json_result(body["plugin_results"])
            self.assertFalse(body["started"])
            self.assertIsNone(body["app_lifecycle_ready_delivery"])
            self.assertEqual(probe_result["state"], "loaded")
            self.assertEqual(probe_result["provider_ids"], [PROVIDER_ID])
            self.assertEqual(probe_result["provider_handler_ids"], [PROVIDER_ID])
            self.assertEqual(body["active_provider_count"], 1)
            self.assertEqual(body["provider_handler_count"], 1)
            self.assertEqual(
                body["active_providers"],
                [
                    {
                        "provider_id": PROVIDER_ID,
                        "provider_plugin_id": PLUGIN_ID,
                        "capability_name": CAPABILITY_NAME,
                        "risk_class": "low",
                        "handler_registered": True,
                    }
                ],
            )
            self.assertEqual(body["app_lifecycle_hook_count"], 0)
            self.assertEqual(read_runtime_observation_event_types(app_home), ())

    def test_provider_probe_source_only_state_registers_no_provider(self) -> None:
        sys.modules.pop(RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            runtime_json = inspect_without_lifespan(app_home)

            probe_result = provider_probe_json_result(runtime_json["plugin_results"])
            self.assertEqual(probe_result["state"], "skipped_not_activated")
            self.assertEqual(probe_result["provider_ids"], [])
            self.assertEqual(runtime_json["loaded_plugin_count"], 0)
            self.assertEqual(runtime_json["active_provider_count"], 0)
            self.assertEqual(runtime_json["active_providers"], [])
            self.assertEqual(read_runtime_observation_event_types(app_home), ())
            self.assertNotIn(RUNTIME_MODULE_NAME, sys.modules)

    def test_provider_probe_enabled_but_not_activated_state_registers_no_provider(
        self,
    ) -> None:
        sys.modules.pop(RUNTIME_MODULE_NAME, None)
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

            runtime_json = inspect_without_lifespan(app_home)

            probe_result = provider_probe_json_result(runtime_json["plugin_results"])
            self.assertEqual(probe_result["state"], "skipped_not_activated")
            self.assertEqual(probe_result["provider_ids"], [])
            self.assertEqual(runtime_json["loaded_plugin_count"], 0)
            self.assertEqual(runtime_json["active_provider_count"], 0)
            self.assertEqual(runtime_json["active_providers"], [])
            self.assertEqual(read_runtime_observation_event_types(app_home), ())
            self.assertNotIn(RUNTIME_MODULE_NAME, sys.modules)

    def test_provider_probe_disabled_after_activation_registers_no_provider(self) -> None:
        sys.modules.pop(RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_provider_probe(app_home)
            disable_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            runtime_json = inspect_without_lifespan(app_home)

            probe_result = provider_probe_json_result(runtime_json["plugin_results"])
            self.assertEqual(probe_result["state"], "skipped_not_activated")
            self.assertEqual(probe_result["provider_ids"], [])
            self.assertEqual(runtime_json["loaded_plugin_count"], 0)
            self.assertEqual(runtime_json["active_provider_count"], 0)
            self.assertEqual(runtime_json["active_providers"], [])
            self.assertEqual(read_runtime_observation_event_types(app_home), ())
            self.assertNotIn(RUNTIME_MODULE_NAME, sys.modules)

    def test_provider_probe_missing_python_runtime_entrypoint_remains_inert(
        self,
    ) -> None:
        sys.modules.pop(RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_probe_source_variant(
                plugin_source_root,
                entrypoints={"web": "provider_probe.js"},
                runtime_source="raise AssertionError('provider_probe.py was imported')\n",
            )
            install_enable_activate_provider_probe(
                app_home,
                plugin_source_roots=(plugin_source_root,),
            )

            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_source_root,),
            )

            probe_result = provider_probe_load_result(runtime_result.plugin_results)
            self.assertIs(
                probe_result.state,
                PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT,
            )
            self.assertEqual(probe_result.provider_ids, ())
            self.assertEqual(probe_result.provider_handler_ids, ())
            self.assertEqual(runtime_result.provider_handlers, ())
            self.assertEqual(runtime_result.active_capabilities.descriptors(), ())
            self.assertEqual(
                runtime_result.active_capabilities.providers_for(CAPABILITY_NAME),
                (),
            )
            self.assertEqual(read_runtime_observation_event_types(app_home), ())
            self.assertNotIn(RUNTIME_MODULE_NAME, sys.modules)

    def test_provider_probe_manifest_runtime_provider_mismatch_fails_atomically(
        self,
    ) -> None:
        sys.modules.pop(RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_probe_source_variant(
                plugin_source_root,
                entrypoints={"python": "provider_probe:register"},
                provided_capability=MISMATCHED_CAPABILITY_NAME,
            )
            install_enable_activate_provider_probe(
                app_home,
                plugin_source_roots=(plugin_source_root,),
            )

            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_source_root,),
            )

            probe_result = provider_probe_load_result(runtime_result.plugin_results)
            self.assertIs(
                probe_result.state,
                PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
            )
            self.assertEqual(probe_result.provider_ids, ())
            self.assertEqual(probe_result.provider_handler_ids, ())
            self.assertEqual(runtime_result.provider_handlers, ())
            self.assertEqual(runtime_result.active_capabilities.descriptors(), ())
            self.assertEqual(
                runtime_result.active_capabilities.providers_for(CAPABILITY_NAME),
                (),
            )
            self.assertEqual(
                runtime_result.active_capabilities.providers_for(
                    MISMATCHED_CAPABILITY_NAME,
                ),
                (),
            )
            self.assertEqual(read_runtime_observation_event_types(app_home), ())
            self.assertIn(
                f"capability {CAPABILITY_NAME} is not declared",
                probe_result.detail,
            )


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


def install_enable_activate_provider_probe(
    app_home: Path,
    *,
    plugin_source_roots: tuple[Path, ...] = (PLUGIN_SOURCE_ROOT,),
) -> None:
    install_plugin(
        home=app_home,
        plugin_id=PLUGIN_ID,
        plugin_source_roots=plugin_source_roots,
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
        plugin_source_roots=plugin_source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def write_provider_probe_source_variant(
    source_root: Path,
    *,
    entrypoints: dict[str, str],
    provided_capability: str = CAPABILITY_NAME,
    runtime_source: str | None = None,
) -> Path:
    plugin_dir = source_root / "system.provider_probe"
    plugin_dir.mkdir(parents=True)

    manifest_data = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    manifest_data["entrypoints"] = entrypoints
    manifest_data["capabilities"]["provides"][0]["name"] = provided_capability
    manifest_path = plugin_dir / "plugin.json"
    manifest_path.write_text(
        json.dumps(manifest_data, indent=2) + "\n",
        encoding="utf-8",
    )

    runtime_path = plugin_dir / "provider_probe.py"
    runtime_path.write_text(
        runtime_source
        if runtime_source is not None
        else (PLUGIN_DIR / "provider_probe.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    return manifest_path


def inspect_without_lifespan(app_home: Path) -> dict:
    app = create_server_app(
        app_home=app_home,
        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
    )
    response = TestClient(app).get("/api/v1/plugins/runtime")
    return response.json()


def provider_probe_load_result(plugin_results):
    return next(result for result in plugin_results if result.plugin_id == PLUGIN_ID)


def provider_probe_json_result(plugin_results):
    return next(result for result in plugin_results if result["plugin_id"] == PLUGIN_ID)


def read_runtime_observation_event_types(app_home: Path) -> tuple[str, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(
            event.event_type
            for event in SQLiteEventStore(connection).list_events()
            if event.event_type == PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE
        )


if __name__ == "__main__":
    unittest.main()
