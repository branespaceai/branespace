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
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    REQUIRED_CAPABILITY_UNAVAILABLE,
)
from tests.support.plugins.catalog import CONFORMANCE_PLUGIN_SOURCE_ROOT

PLUGIN_SOURCE_ROOT = CONFORMANCE_PLUGIN_SOURCE_ROOT

CALLER_PLUGIN_DIR = PLUGIN_SOURCE_ROOT / "system.caller_probe"
CALLER_MANIFEST_PATH = CALLER_PLUGIN_DIR / "plugin.json"
CALLER_PLUGIN_ID = "ai.branespace.system.caller_probe"
CALLER_RUNTIME_MODULE_NAME = "caller_probe"

PROVIDER_PLUGIN_DIR = PLUGIN_SOURCE_ROOT / "system.provider_probe"
PROVIDER_MANIFEST_PATH = PROVIDER_PLUGIN_DIR / "plugin.json"
PROVIDER_PLUGIN_ID = "ai.branespace.system.provider_probe"
PROVIDER_ID = "ai.branespace.system.provider_probe.default"
PROVIDER_RUNTIME_MODULE_NAME = "provider_probe"

REQUIRED_CAPABILITY_NAME = "system.provider_probe.observe"


class SystemCallerProbePluginTests(unittest.TestCase):
    def test_source_catalog_discovers_caller_probe_without_importing_runtime(
        self,
    ) -> None:
        sys.modules.pop(CALLER_RUNTIME_MODULE_NAME, None)

        discovery = discover_source_plugins((PLUGIN_SOURCE_ROOT,))

        records_by_id = {record.manifest.id: record for record in discovery.records}
        self.assertIn(CALLER_PLUGIN_ID, records_by_id)
        record = records_by_id[CALLER_PLUGIN_ID]
        self.assertEqual(Path(record.manifest_path), CALLER_MANIFEST_PATH)
        self.assertEqual(record.manifest.name, "System Caller Probe")
        self.assertEqual(record.manifest.type, "system")
        self.assertEqual(record.manifest.entrypoints, {"python": "caller_probe:register"})
        self.assertEqual(record.manifest.capabilities.provides, ())
        self.assertEqual(record.manifest.capabilities.requires, (REQUIRED_CAPABILITY_NAME,))
        self.assertNotIn(CALLER_RUNTIME_MODULE_NAME, sys.modules)

    def test_caller_probe_activation_manifest_is_minimal_and_executable(
        self,
    ) -> None:
        manifest = load_plugin_manifest(
            CALLER_MANIFEST_PATH,
            phase=ManifestValidationPhase.ACTIVATION,
        )

        self.assertEqual(manifest.id, CALLER_PLUGIN_ID)
        self.assertEqual(manifest.name, "System Caller Probe")
        self.assertEqual(manifest.version, "0.1.0")
        self.assertEqual(manifest.type, "system")
        self.assertEqual(manifest.entrypoints, {"python": "caller_probe:register"})
        self.assertEqual(manifest.capabilities.provides, ())
        self.assertEqual(manifest.capabilities.requires, (REQUIRED_CAPABILITY_NAME,))
        self.assertEqual(manifest.brane_types, ())
        self.assertEqual(manifest.relation_types, ())
        self.assertEqual(manifest.event_types, ())
        self.assertEqual(manifest.projections, ())
        self.assertEqual(manifest.streams, ())
        self.assertEqual(manifest.migrations, ())
        self.assertEqual(manifest.settings_schema, {})

    def test_caller_probe_activation_without_provider_candidate_fails_inertly(
        self,
    ) -> None:
        sys.modules.pop(CALLER_RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_caller_probe(app_home)

            activation = activate_plugin(
                home=app_home,
                plugin_id=CALLER_PLUGIN_ID,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            caller_result = caller_probe_load_result(runtime_result.plugin_results)
            self.assertFalse(activation.activated)
            self.assertTrue(activation.event_appended)
            self.assertEqual(activation.failure_code, REQUIRED_CAPABILITY_UNAVAILABLE)
            self.assertIn(
                f"required capability unavailable for {CALLER_PLUGIN_ID}: "
                f"{REQUIRED_CAPABILITY_NAME}.",
                activation.failure_detail,
            )
            self.assertIs(caller_result.state, PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED)
            self.assertEqual(caller_result.provider_ids, ())
            self.assertEqual(runtime_result.active_capabilities.descriptors(), ())
            self.assertEqual(
                runtime_result.active_capabilities.required_by(REQUIRED_CAPABILITY_NAME),
                (),
            )
            self.assertEqual(read_runtime_observation_event_types(app_home), ())
            self.assertNotIn(CALLER_RUNTIME_MODULE_NAME, sys.modules)

    def test_caller_probe_activation_with_provider_candidate_remains_inert(
        self,
    ) -> None:
        sys.modules.pop(CALLER_RUNTIME_MODULE_NAME, None)
        sys.modules.pop(PROVIDER_RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            install_enable_activate_provider_probe(app_home)
            caller_activation = install_enable_activate_caller_probe(app_home)

            self.assertTrue(caller_activation.activated)
            self.assertFalse(caller_activation.already_activated)
            self.assertEqual(caller_activation.failure_code, None)
            self.assertNotIn(CALLER_RUNTIME_MODULE_NAME, sys.modules)
            self.assertNotIn(PROVIDER_RUNTIME_MODULE_NAME, sys.modules)
            self.assertEqual(read_runtime_observation_event_types(app_home), ())

    def test_caller_probe_registers_active_requirement_after_explicit_activation(
        self,
    ) -> None:
        sys.modules.pop(CALLER_RUNTIME_MODULE_NAME, None)
        sys.modules.pop(PROVIDER_RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_provider_probe(app_home)
            install_enable_activate_caller_probe(app_home)

            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            provider_result = provider_probe_load_result(runtime_result.plugin_results)
            caller_result = caller_probe_load_result(runtime_result.plugin_results)
            self.assertIs(provider_result.state, PluginRuntimeLoadState.LOADED)
            self.assertEqual(provider_result.provider_ids, (PROVIDER_ID,))
            self.assertIs(caller_result.state, PluginRuntimeLoadState.LOADED)
            self.assertEqual(caller_result.provider_ids, ())
            descriptors = runtime_result.active_capabilities.descriptors()
            self.assertEqual(len(descriptors), 1)
            descriptor = descriptors[0]
            self.assertEqual(descriptor.provider_id, PROVIDER_ID)
            self.assertEqual(descriptor.provider_plugin_id, PROVIDER_PLUGIN_ID)
            self.assertEqual(descriptor.capability_name, REQUIRED_CAPABILITY_NAME)
            self.assertIs(descriptor.risk_class, RiskClass.LOW)
            self.assertEqual(
                runtime_result.active_capabilities.providers_for(REQUIRED_CAPABILITY_NAME),
                (PROVIDER_ID,),
            )
            self.assertEqual(
                runtime_result.active_capabilities.required_by(REQUIRED_CAPABILITY_NAME),
                (CALLER_PLUGIN_ID,),
            )
            self.assertEqual(
                runtime_result.active_capabilities.required_by_plugin(CALLER_PLUGIN_ID),
                (REQUIRED_CAPABILITY_NAME,),
            )
            self.assertEqual(
                runtime_result.active_capabilities.provided_by_plugin(CALLER_PLUGIN_ID),
                (),
            )
            self.assertEqual(runtime_result.app_lifecycle_hooks, ())
            self.assertNotIn(CALLER_RUNTIME_MODULE_NAME, sys.modules)
            self.assertNotIn(PROVIDER_RUNTIME_MODULE_NAME, sys.modules)

    def test_caller_probe_http_runtime_inspection_reports_loaded_without_provider(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_provider_probe(app_home)
            install_enable_activate_caller_probe(app_home)

            app = create_server_app(
                app_home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            response = TestClient(app).get("/api/v1/plugins/runtime")

            self.assertEqual(response.status_code, 200)
            body = response.json()
            provider_result = provider_probe_json_result(body["plugin_results"])
            caller_result = caller_probe_json_result(body["plugin_results"])
            self.assertFalse(body["started"])
            self.assertIsNone(body["app_lifecycle_ready_delivery"])
            self.assertEqual(provider_result["state"], "loaded")
            self.assertEqual(provider_result["provider_ids"], [PROVIDER_ID])
            self.assertEqual(provider_result["provider_handler_ids"], [PROVIDER_ID])
            self.assertEqual(caller_result["state"], "loaded")
            self.assertEqual(caller_result["provider_ids"], [])
            self.assertEqual(caller_result["provider_handler_ids"], [])
            self.assertEqual(body["active_provider_count"], 1)
            self.assertEqual(body["provider_handler_count"], 1)
            self.assertEqual(
                body["active_providers"],
                [
                    {
                        "provider_id": PROVIDER_ID,
                        "provider_plugin_id": PROVIDER_PLUGIN_ID,
                        "capability_name": REQUIRED_CAPABILITY_NAME,
                        "risk_class": "low",
                        "handler_registered": True,
                    }
                ],
            )
            self.assertEqual(body["app_lifecycle_hook_count"], 0)
            self.assertEqual(read_runtime_observation_event_types(app_home), ())

    def test_caller_probe_source_only_state_registers_no_active_requirement(self) -> None:
        sys.modules.pop(CALLER_RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            caller_result = caller_probe_load_result(runtime_result.plugin_results)
            self.assertIs(caller_result.state, PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED)
            self.assertEqual(caller_result.provider_ids, ())
            self.assertEqual(runtime_result.active_capabilities.descriptors(), ())
            self.assertEqual(
                runtime_result.active_capabilities.required_by(REQUIRED_CAPABILITY_NAME),
                (),
            )
            self.assertEqual(read_runtime_observation_event_types(app_home), ())
            self.assertNotIn(CALLER_RUNTIME_MODULE_NAME, sys.modules)

    def test_caller_probe_enabled_but_not_activated_registers_no_active_requirement(
        self,
    ) -> None:
        sys.modules.pop(CALLER_RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_caller_probe(app_home)

            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            caller_result = caller_probe_load_result(runtime_result.plugin_results)
            self.assertIs(caller_result.state, PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED)
            self.assertEqual(caller_result.provider_ids, ())
            self.assertEqual(runtime_result.active_capabilities.descriptors(), ())
            self.assertEqual(
                runtime_result.active_capabilities.required_by(REQUIRED_CAPABILITY_NAME),
                (),
            )
            self.assertEqual(read_runtime_observation_event_types(app_home), ())
            self.assertNotIn(CALLER_RUNTIME_MODULE_NAME, sys.modules)

    def test_caller_probe_disabled_after_activation_registers_no_active_requirement(
        self,
    ) -> None:
        sys.modules.pop(CALLER_RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_provider_probe(app_home)
            install_enable_activate_caller_probe(app_home)
            disable_plugin(
                home=app_home,
                plugin_id=CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            provider_result = provider_probe_load_result(runtime_result.plugin_results)
            caller_result = caller_probe_load_result(runtime_result.plugin_results)
            self.assertIs(provider_result.state, PluginRuntimeLoadState.LOADED)
            self.assertIs(caller_result.state, PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED)
            self.assertEqual(caller_result.provider_ids, ())
            self.assertEqual(
                runtime_result.active_capabilities.providers_for(REQUIRED_CAPABILITY_NAME),
                (PROVIDER_ID,),
            )
            self.assertEqual(
                runtime_result.active_capabilities.required_by(REQUIRED_CAPABILITY_NAME),
                (),
            )
            self.assertEqual(read_runtime_observation_event_types(app_home), ())
            self.assertNotIn(CALLER_RUNTIME_MODULE_NAME, sys.modules)

    def test_caller_probe_missing_python_runtime_entrypoint_keeps_manifest_requirement(
        self,
    ) -> None:
        sys.modules.pop(CALLER_RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_probe_source_variant(plugin_source_root)
            write_caller_probe_source_variant(
                plugin_source_root,
                entrypoints={"web": "caller_probe.js"},
                runtime_source="raise AssertionError('caller_probe.py was imported')\n",
            )
            install_enable_activate_provider_probe(
                app_home,
                plugin_source_roots=(plugin_source_root,),
            )
            install_enable_activate_caller_probe(
                app_home,
                plugin_source_roots=(plugin_source_root,),
            )

            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_source_root,),
            )

            provider_result = provider_probe_load_result(runtime_result.plugin_results)
            caller_result = caller_probe_load_result(runtime_result.plugin_results)
            self.assertIs(provider_result.state, PluginRuntimeLoadState.LOADED)
            self.assertIs(
                caller_result.state,
                PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT,
            )
            self.assertEqual(caller_result.provider_ids, ())
            self.assertEqual(
                runtime_result.active_capabilities.providers_for(REQUIRED_CAPABILITY_NAME),
                (PROVIDER_ID,),
            )
            self.assertEqual(
                runtime_result.active_capabilities.required_by(REQUIRED_CAPABILITY_NAME),
                (CALLER_PLUGIN_ID,),
            )
            self.assertEqual(read_runtime_observation_event_types(app_home), ())
            self.assertNotIn(CALLER_RUNTIME_MODULE_NAME, sys.modules)


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


def install_enable_caller_probe(
    app_home: Path,
    *,
    plugin_source_roots: tuple[Path, ...] = (PLUGIN_SOURCE_ROOT,),
) -> None:
    install_plugin(
        home=app_home,
        plugin_id=CALLER_PLUGIN_ID,
        plugin_source_roots=plugin_source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=CALLER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def install_enable_activate_caller_probe(
    app_home: Path,
    *,
    plugin_source_roots: tuple[Path, ...] = (PLUGIN_SOURCE_ROOT,),
):
    install_enable_caller_probe(
        app_home,
        plugin_source_roots=plugin_source_roots,
    )
    return activate_plugin(
        home=app_home,
        plugin_id=CALLER_PLUGIN_ID,
        plugin_source_roots=plugin_source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def install_enable_activate_provider_probe(
    app_home: Path,
    *,
    plugin_source_roots: tuple[Path, ...] = (PLUGIN_SOURCE_ROOT,),
) -> None:
    install_plugin(
        home=app_home,
        plugin_id=PROVIDER_PLUGIN_ID,
        plugin_source_roots=plugin_source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=PROVIDER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    activate_plugin(
        home=app_home,
        plugin_id=PROVIDER_PLUGIN_ID,
        plugin_source_roots=plugin_source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def write_provider_probe_source_variant(source_root: Path) -> Path:
    plugin_dir = source_root / "system.provider_probe"
    plugin_dir.mkdir(parents=True)

    manifest_path = plugin_dir / "plugin.json"
    manifest_path.write_text(
        PROVIDER_MANIFEST_PATH.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (plugin_dir / "provider_probe.py").write_text(
        (PROVIDER_PLUGIN_DIR / "provider_probe.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    return manifest_path


def write_caller_probe_source_variant(
    source_root: Path,
    *,
    entrypoints: dict[str, str],
    runtime_source: str | None = None,
) -> Path:
    plugin_dir = source_root / "system.caller_probe"
    plugin_dir.mkdir(parents=True)

    manifest_data = json.loads(CALLER_MANIFEST_PATH.read_text(encoding="utf-8"))
    manifest_data["entrypoints"] = entrypoints
    manifest_path = plugin_dir / "plugin.json"
    manifest_path.write_text(
        json.dumps(manifest_data, indent=2) + "\n",
        encoding="utf-8",
    )

    runtime_path = plugin_dir / "caller_probe.py"
    runtime_path.write_text(
        runtime_source
        if runtime_source is not None
        else (CALLER_PLUGIN_DIR / "caller_probe.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    return manifest_path


def provider_probe_load_result(plugin_results):
    return next(result for result in plugin_results if result.plugin_id == PROVIDER_PLUGIN_ID)


def caller_probe_load_result(plugin_results):
    return next(result for result in plugin_results if result.plugin_id == CALLER_PLUGIN_ID)


def provider_probe_json_result(plugin_results):
    return next(result for result in plugin_results if result["plugin_id"] == PROVIDER_PLUGIN_ID)


def caller_probe_json_result(plugin_results):
    return next(result for result in plugin_results if result["plugin_id"] == CALLER_PLUGIN_ID)


def read_runtime_observation_event_types(app_home: Path) -> tuple[str, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(
            event.event_type
            for event in SQLiteEventStore(connection).list_events()
            if event.event_type == PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE
        )


if __name__ == "__main__":
    unittest.main()
