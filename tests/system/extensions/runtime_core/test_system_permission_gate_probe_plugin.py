from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from branespace.app.runtime.plugins.manifest_io import load_plugin_manifest
from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadState,
    load_plugin_runtime_providers,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import initialize_database
from branespace.kernel.domain.extensions.plugins import ManifestValidationPhase
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from tests.support.plugins.catalog import CONFORMANCE_PLUGIN_SOURCE_ROOT

PLUGIN_SOURCE_ROOT = CONFORMANCE_PLUGIN_SOURCE_ROOT

PERMISSION_GATE_PROVIDER_PLUGIN_DIR = PLUGIN_SOURCE_ROOT / "system.permission_gate_probe"
PERMISSION_GATE_PROVIDER_MANIFEST_PATH = PERMISSION_GATE_PROVIDER_PLUGIN_DIR / "plugin.json"
PERMISSION_GATE_PROVIDER_PLUGIN_ID = "ai.branespace.system.permission_gate_probe"
PERMISSION_GATE_PROVIDER_ID = "ai.branespace.system.permission_gate_probe.default"

PERMISSION_GATE_CALLER_PLUGIN_DIR = PLUGIN_SOURCE_ROOT / "system.permission_gate_probe_caller"
PERMISSION_GATE_CALLER_MANIFEST_PATH = PERMISSION_GATE_CALLER_PLUGIN_DIR / "plugin.json"
PERMISSION_GATE_CALLER_PLUGIN_ID = "ai.branespace.system.permission_gate_probe_caller"

PERMISSION_GATE_CAPABILITY_NAME = "system.permission_gate_probe.observe"
PROVIDER_RUNTIME_MODULE_NAME = "permission_gate_probe"
CALLER_RUNTIME_MODULE_NAME = "permission_gate_probe_caller"


class SystemPermissionGateProbePluginTests(unittest.TestCase):
    def test_source_catalog_discovers_permission_gate_provider_without_importing_runtime(
        self,
    ) -> None:
        sys.modules.pop(PROVIDER_RUNTIME_MODULE_NAME, None)

        discovery = discover_source_plugins((PLUGIN_SOURCE_ROOT,))

        records_by_id = {record.manifest.id: record for record in discovery.records}
        self.assertIn(PERMISSION_GATE_PROVIDER_PLUGIN_ID, records_by_id)
        record = records_by_id[PERMISSION_GATE_PROVIDER_PLUGIN_ID]
        self.assertEqual(Path(record.manifest_path), PERMISSION_GATE_PROVIDER_MANIFEST_PATH)
        self.assertEqual(record.manifest.name, "System Permission Gate Probe")
        self.assertEqual(record.manifest.type, "system")
        self.assertEqual(
            record.manifest.entrypoints,
            {"python": "permission_gate_probe:register"},
        )
        self.assertEqual(record.manifest.capabilities.requires, ())
        self.assertEqual(len(record.manifest.capabilities.provides), 1)
        provided = record.manifest.capabilities.provides[0]
        self.assertEqual(provided.name, PERMISSION_GATE_CAPABILITY_NAME)
        self.assertIs(provided.risk_class, RiskClass.HIGH)
        self.assertNotIn(PROVIDER_RUNTIME_MODULE_NAME, sys.modules)

    def test_source_catalog_discovers_permission_gate_caller_without_importing_runtime(
        self,
    ) -> None:
        sys.modules.pop(CALLER_RUNTIME_MODULE_NAME, None)

        discovery = discover_source_plugins((PLUGIN_SOURCE_ROOT,))

        records_by_id = {record.manifest.id: record for record in discovery.records}
        self.assertIn(PERMISSION_GATE_CALLER_PLUGIN_ID, records_by_id)
        record = records_by_id[PERMISSION_GATE_CALLER_PLUGIN_ID]
        self.assertEqual(Path(record.manifest_path), PERMISSION_GATE_CALLER_MANIFEST_PATH)
        self.assertEqual(record.manifest.name, "System Permission Gate Probe Caller")
        self.assertEqual(record.manifest.type, "system")
        self.assertEqual(
            record.manifest.entrypoints,
            {"python": "permission_gate_probe_caller:register"},
        )
        self.assertEqual(record.manifest.capabilities.provides, ())
        self.assertEqual(
            record.manifest.capabilities.requires,
            (PERMISSION_GATE_CAPABILITY_NAME,),
        )
        self.assertNotIn(CALLER_RUNTIME_MODULE_NAME, sys.modules)

    def test_permission_gate_provider_activation_manifest_is_minimal_and_executable(
        self,
    ) -> None:
        manifest = load_plugin_manifest(
            PERMISSION_GATE_PROVIDER_MANIFEST_PATH,
            phase=ManifestValidationPhase.ACTIVATION,
        )

        self.assertEqual(manifest.id, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
        self.assertEqual(manifest.name, "System Permission Gate Probe")
        self.assertEqual(manifest.version, "0.1.0")
        self.assertEqual(manifest.type, "system")
        self.assertEqual(
            manifest.entrypoints,
            {"python": "permission_gate_probe:register"},
        )
        self.assertEqual(manifest.capabilities.requires, ())
        self.assertEqual(len(manifest.capabilities.provides), 1)
        provided = manifest.capabilities.provides[0]
        self.assertEqual(provided.name, PERMISSION_GATE_CAPABILITY_NAME)
        self.assertIs(provided.risk_class, RiskClass.HIGH)
        self.assertEqual(manifest.brane_types, ())
        self.assertEqual(manifest.relation_types, ())
        self.assertEqual(manifest.event_types, ())
        self.assertEqual(manifest.projections, ())
        self.assertEqual(manifest.streams, ())
        self.assertEqual(manifest.migrations, ())
        self.assertEqual(manifest.settings_schema, {})

    def test_permission_gate_caller_activation_manifest_is_minimal_and_executable(
        self,
    ) -> None:
        manifest = load_plugin_manifest(
            PERMISSION_GATE_CALLER_MANIFEST_PATH,
            phase=ManifestValidationPhase.ACTIVATION,
        )

        self.assertEqual(manifest.id, PERMISSION_GATE_CALLER_PLUGIN_ID)
        self.assertEqual(manifest.name, "System Permission Gate Probe Caller")
        self.assertEqual(manifest.version, "0.1.0")
        self.assertEqual(manifest.type, "system")
        self.assertEqual(
            manifest.entrypoints,
            {"python": "permission_gate_probe_caller:register"},
        )
        self.assertEqual(manifest.capabilities.provides, ())
        self.assertEqual(
            manifest.capabilities.requires,
            (PERMISSION_GATE_CAPABILITY_NAME,),
        )
        self.assertEqual(manifest.brane_types, ())
        self.assertEqual(manifest.relation_types, ())
        self.assertEqual(manifest.event_types, ())
        self.assertEqual(manifest.projections, ())
        self.assertEqual(manifest.streams, ())
        self.assertEqual(manifest.migrations, ())
        self.assertEqual(manifest.settings_schema, {})

    def test_permission_gate_runtime_registers_high_risk_provider_and_requirement(
        self,
    ) -> None:
        sys.modules.pop(PROVIDER_RUNTIME_MODULE_NAME, None)
        sys.modules.pop(CALLER_RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)

            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            provider_result = permission_gate_provider_load_result(
                runtime_result.plugin_results,
            )
            caller_result = permission_gate_caller_load_result(
                runtime_result.plugin_results,
            )
            self.assertIs(provider_result.state, PluginRuntimeLoadState.LOADED)
            self.assertEqual(
                provider_result.provider_ids,
                (PERMISSION_GATE_PROVIDER_ID,),
            )
            self.assertEqual(
                provider_result.provider_handler_ids,
                (PERMISSION_GATE_PROVIDER_ID,),
            )
            self.assertIs(caller_result.state, PluginRuntimeLoadState.LOADED)
            self.assertEqual(caller_result.provider_ids, ())
            self.assertEqual(runtime_result.provider_handler_count, 1)
            self.assertEqual(
                tuple(handler.provider_id for handler in runtime_result.provider_handlers),
                (PERMISSION_GATE_PROVIDER_ID,),
            )
            descriptors = runtime_result.active_capabilities.descriptors()
            self.assertEqual(len(descriptors), 1)
            descriptor = descriptors[0]
            self.assertEqual(descriptor.provider_id, PERMISSION_GATE_PROVIDER_ID)
            self.assertEqual(
                descriptor.provider_plugin_id,
                PERMISSION_GATE_PROVIDER_PLUGIN_ID,
            )
            self.assertEqual(
                descriptor.capability_name,
                PERMISSION_GATE_CAPABILITY_NAME,
            )
            self.assertIs(descriptor.risk_class, RiskClass.HIGH)
            self.assertEqual(
                runtime_result.active_capabilities.providers_for(
                    PERMISSION_GATE_CAPABILITY_NAME,
                ),
                (PERMISSION_GATE_PROVIDER_ID,),
            )
            self.assertEqual(
                runtime_result.active_capabilities.required_by(
                    PERMISSION_GATE_CAPABILITY_NAME,
                ),
                (PERMISSION_GATE_CALLER_PLUGIN_ID,),
            )
            self.assertEqual(
                runtime_result.active_capabilities.required_by_plugin(
                    PERMISSION_GATE_CALLER_PLUGIN_ID,
                ),
                (PERMISSION_GATE_CAPABILITY_NAME,),
            )
            self.assertEqual(runtime_result.app_lifecycle_hooks, ())
            self.assertNotIn(PROVIDER_RUNTIME_MODULE_NAME, sys.modules)
            self.assertNotIn(CALLER_RUNTIME_MODULE_NAME, sys.modules)

    def test_permission_gate_source_only_state_registers_no_provider(self) -> None:
        sys.modules.pop(PROVIDER_RUNTIME_MODULE_NAME, None)
        sys.modules.pop(CALLER_RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            provider_result = permission_gate_provider_load_result(
                runtime_result.plugin_results,
            )
            caller_result = permission_gate_caller_load_result(
                runtime_result.plugin_results,
            )
            self.assertIs(
                provider_result.state,
                PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
            )
            self.assertEqual(provider_result.provider_ids, ())
            self.assertIs(
                caller_result.state,
                PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
            )
            self.assertEqual(caller_result.provider_ids, ())
            self.assertEqual(runtime_result.provider_handlers, ())
            self.assertEqual(runtime_result.active_capabilities.descriptors(), ())
            self.assertEqual(
                runtime_result.active_capabilities.providers_for(
                    PERMISSION_GATE_CAPABILITY_NAME,
                ),
                (),
            )
            self.assertEqual(
                runtime_result.active_capabilities.required_by(
                    PERMISSION_GATE_CAPABILITY_NAME,
                ),
                (),
            )
            self.assertNotIn(PROVIDER_RUNTIME_MODULE_NAME, sys.modules)
            self.assertNotIn(CALLER_RUNTIME_MODULE_NAME, sys.modules)


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


def install_enable_activate_plugin(app_home: Path, plugin_id: str) -> None:
    install_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=plugin_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    activate_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def permission_gate_provider_load_result(plugin_results):
    return next(
        result
        for result in plugin_results
        if result.plugin_id == PERMISSION_GATE_PROVIDER_PLUGIN_ID
    )


def permission_gate_caller_load_result(plugin_results):
    return next(
        result for result in plugin_results if result.plugin_id == PERMISSION_GATE_CALLER_PLUGIN_ID
    )


if __name__ == "__main__":
    unittest.main()
