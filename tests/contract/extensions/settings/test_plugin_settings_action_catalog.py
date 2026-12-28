from __future__ import annotations

import json
import unittest

from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_REVECTORIZE_CONTRACT_DIGEST,
    MEMORY_REVECTORIZE_CONTRACT_ID,
    MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.services.extensions.plugins.settings_schema_catalog import (
    DeclaredPluginSettingsAction,
    DeclaredPluginSettingsSchemaCatalog,
    DeclaredPluginSettingsSchemaCatalogError,
)
from tests.support.extensions.plugin_activation import feature_manifest_data
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

CORE_MEMORY_MANIFEST_PATH = PROJECT_ROOT / "plugins" / "core.memory" / "plugin.json"


class DeclaredPluginSettingsActionCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.core_memory_manifest = PluginManifest.from_source_mapping(
            json.loads(CORE_MEMORY_MANIFEST_PATH.read_text(encoding="utf-8"))
        )

    def test_exact_reference_remains_inert_when_contract_package_is_unavailable(self) -> None:
        memory_plugin = plugin_manifest(
            "ai.branespace.fixture.memory",
            settings_actions=[settings_action("revectorize")],
        )

        catalog = DeclaredPluginSettingsSchemaCatalog.from_manifests([memory_plugin])

        self.assertEqual(catalog.action_count(), 1)
        self.assertIsNone(catalog.actions()[0].host_command_name)

    def test_catalog_record_rejects_caller_authored_command_string(self) -> None:
        with self.assertRaisesRegex(
            DeclaredPluginSettingsSchemaCatalogError,
            "recognized host-owned command",
        ):
            DeclaredPluginSettingsAction(
                plugin_id="ai.branespace.fixture.memory",
                id="revectorize",
                label="Revectorize memories",
                description="Rebuild the private memory vector space.",
                placement="plugin.settings",
                steward_plugin_id=MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
                contract_id=MEMORY_REVECTORIZE_CONTRACT_ID,
                contract_digest=MEMORY_REVECTORIZE_CONTRACT_DIGEST,
                _host_command="kernel.plugin_chosen.execute",  # type: ignore[arg-type]
            )


def plugin_manifest(
    plugin_id: str,
    *,
    settings_actions: list[dict[str, object]],
) -> PluginManifest:
    data = feature_manifest_data(plugin_id)
    data["settings_schema"] = {"type": "object"}
    data["settings_actions"] = settings_actions
    return PluginManifest.from_source_mapping(data)


def settings_action(action_id: str) -> dict[str, object]:
    return {
        "id": action_id,
        "label": "Revectorize memories",
        "description": "Rebuild the private memory vector space.",
        "placement": "plugin.settings",
        "operation_contract_reference": {
            "steward_plugin_id": MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
            "contract_id": MEMORY_REVECTORIZE_CONTRACT_ID,
            "contract_digest": MEMORY_REVECTORIZE_CONTRACT_DIGEST,
        },
    }


if __name__ == "__main__":
    unittest.main()
