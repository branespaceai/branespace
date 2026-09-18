from __future__ import annotations

import json
import unittest
from dataclasses import replace

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractReference,
)
from branespace.kernel.domain.capabilities.contract_manifests import (
    capability_contract_digest,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_REVECTORIZE_CONTRACT_DIGEST,
    MEMORY_REVECTORIZE_CONTRACT_ID,
    MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
    MemorySettingsActionHostCommandName,
)
from branespace.kernel.services.extensions.plugins.settings_schema_catalog import (
    PLUGIN_SETTINGS_ACTION_SCHEMA_ID,
    DeclaredPluginSettingsAction,
    DeclaredPluginSettingsSchemaCatalog,
    DeclaredPluginSettingsSchemaCatalogError,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

CORE_MEMORY_MANIFEST_PATH = PROJECT_ROOT / "plugins" / "core.memory" / "plugin.json"


class DeclaredPluginSettingsActionCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.core_memory_manifest = PluginManifest.from_source_mapping(
            json.loads(CORE_MEMORY_MANIFEST_PATH.read_text(encoding="utf-8"))
        )

    def test_exact_available_memory_action_maps_to_one_host_owned_command(self) -> None:
        memory_plugin = plugin_manifest(
            "ai.branespace.fixture.memory",
            settings_actions=[settings_action("revectorize")],
        )

        catalog = DeclaredPluginSettingsSchemaCatalog.from_manifests(
            [memory_plugin, self.core_memory_manifest]
        )

        self.assertEqual(catalog.action_count(), 1)
        action = catalog.actions()[0]
        self.assertEqual(action.schema_id, PLUGIN_SETTINGS_ACTION_SCHEMA_ID)
        self.assertEqual(action.schema_id, "plugin.settings.action.v1")
        self.assertEqual(action.plugin_id, memory_plugin.id)
        self.assertEqual(action.id, "revectorize")
        self.assertEqual(action.label, "Revectorize memories")
        self.assertEqual(action.description, "Rebuild the private memory vector space.")
        self.assertEqual(action.placement, "plugin.settings")
        self.assertEqual(
            (
                action.steward_plugin_id,
                action.contract_id,
                action.contract_digest,
            ),
            (
                MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
                MEMORY_REVECTORIZE_CONTRACT_ID,
                MEMORY_REVECTORIZE_CONTRACT_DIGEST,
            ),
        )
        self.assertEqual(
            action.host_command_name,
            MemorySettingsActionHostCommandName.START_REVECTORIZATION.value,
        )
        self.assertEqual(
            tuple(MemorySettingsActionHostCommandName),
            (MemorySettingsActionHostCommandName.START_REVECTORIZATION,),
        )

    def test_exact_reference_remains_inert_when_contract_package_is_unavailable(self) -> None:
        memory_plugin = plugin_manifest(
            "ai.branespace.fixture.memory",
            settings_actions=[settings_action("revectorize")],
        )

        catalog = DeclaredPluginSettingsSchemaCatalog.from_manifests([memory_plugin])

        self.assertEqual(catalog.action_count(), 1)
        self.assertIsNone(catalog.actions()[0].host_command_name)

    def test_available_but_unrecognized_operation_contract_remains_inert(self) -> None:
        observe_package = next(
            package
            for package in self.core_memory_manifest.capabilities.contracts
            if package.contract_id == "memory.observe.v1"
        )
        observe_reference = CapabilityContractReference(
            steward_plugin_id=MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
            contract_id=observe_package.contract_id,
            contract_digest=capability_contract_digest(
                steward_plugin_id=MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
                package=observe_package,
            ),
        )
        memory_plugin = plugin_manifest(
            "ai.branespace.fixture.memory",
            settings_actions=[settings_action("observe")],
        )
        declared_action = memory_plugin.settings_actions[0]
        memory_plugin = replace(
            memory_plugin,
            settings_actions=(
                replace(
                    declared_action,
                    operation_contract_reference=observe_reference,
                ),
            ),
        )

        catalog = DeclaredPluginSettingsSchemaCatalog.from_manifests(
            [memory_plugin, self.core_memory_manifest]
        )

        self.assertEqual(catalog.action_count(), 1)
        self.assertEqual(catalog.actions()[0].contract_id, "memory.observe.v1")
        self.assertIsNone(catalog.actions()[0].host_command_name)

    def test_tampered_contract_identity_never_maps_to_host_command(self) -> None:
        base_manifest = plugin_manifest(
            "ai.branespace.fixture.memory",
            settings_actions=[settings_action("revectorize")],
        )
        base_action = base_manifest.settings_actions[0]
        mutations = (
            CapabilityContractReference(
                steward_plugin_id="ai.branespace.fixture.other",
                contract_id=MEMORY_REVECTORIZE_CONTRACT_ID,
                contract_digest=MEMORY_REVECTORIZE_CONTRACT_DIGEST,
            ),
            CapabilityContractReference(
                steward_plugin_id=MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
                contract_id="memory.observe.v1",
                contract_digest=MEMORY_REVECTORIZE_CONTRACT_DIGEST,
            ),
            CapabilityContractReference(
                steward_plugin_id=MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
                contract_id=MEMORY_REVECTORIZE_CONTRACT_ID,
                contract_digest="sha256:" + ("0" * 64),
            ),
        )

        for reference in mutations:
            with self.subTest(reference=reference):
                tampered_manifest = replace(
                    base_manifest,
                    settings_actions=(
                        replace(
                            base_action,
                            operation_contract_reference=reference,
                        ),
                    ),
                )
                catalog = DeclaredPluginSettingsSchemaCatalog.from_manifests(
                    [tampered_manifest, self.core_memory_manifest]
                )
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

    def test_actions_are_flattened_and_sorted_without_changing_schema_semantics(self) -> None:
        alpha = plugin_manifest(
            "ai.branespace.fixture.alpha",
            settings_actions=[settings_action("zeta"), settings_action("alpha")],
        )
        beta = plugin_manifest(
            "ai.branespace.fixture.beta",
            settings_actions=[settings_action("middle")],
        )

        catalog = DeclaredPluginSettingsSchemaCatalog.from_manifests(
            [beta, self.core_memory_manifest, alpha]
        )

        self.assertEqual(catalog.count(), 2)
        self.assertEqual(
            [schema.plugin_id for schema in catalog.schemas()],
            [alpha.id, beta.id],
        )
        self.assertEqual(catalog.action_count(), 3)
        self.assertEqual(
            [(action.plugin_id, action.id) for action in catalog.actions()],
            [
                (alpha.id, "alpha"),
                (alpha.id, "zeta"),
                (beta.id, "middle"),
            ],
        )


def plugin_manifest(
    plugin_id: str,
    *,
    settings_actions: list[dict[str, object]],
) -> PluginManifest:
    return PluginManifest.from_source_mapping(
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
            "settings_schema": {"type": "object"},
            "settings_actions": settings_actions,
        }
    )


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
