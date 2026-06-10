from __future__ import annotations

import unittest

from branespace.kernel.domain.plugins import PluginManifest
from branespace.kernel.services.capabilities.registry import (
    CapabilityAmbiguityError,
    CapabilityNotFoundError,
    CapabilityRegistrationError,
    CapabilityRegistry,
)


class CapabilityRegistryTests(unittest.TestCase):
    def test_registers_provided_and_required_capabilities_from_manifest(self) -> None:
        registry = CapabilityRegistry.from_manifests(
            [
                plugin_manifest(
                    "core.chat",
                    provides=("conversation.create",),
                    requires=("model.infer", "memory.retrieve"),
                )
            ]
        )

        self.assertEqual(registry.providers_for("conversation.create"), ("core.chat",))
        self.assertEqual(registry.providers_for("model.infer"), ())
        self.assertEqual(registry.required_by("model.infer"), ("core.chat",))
        self.assertEqual(registry.required_by("memory.retrieve"), ("core.chat",))
        self.assertEqual(registry.provided_by_plugin("core.chat"), ("conversation.create",))
        self.assertEqual(
            registry.required_by_plugin("core.chat"),
            ("memory.retrieve", "model.infer"),
        )

    def test_missing_provider_lookup_fails_cleanly(self) -> None:
        registry = CapabilityRegistry.from_manifests(
            [
                plugin_manifest(
                    "core.chat",
                    provides=("conversation.create",),
                    requires=("model.infer",),
                )
            ]
        )

        with self.assertRaises(CapabilityNotFoundError):
            registry.provider_for("model.infer")

    def test_multiple_providers_are_explicitly_represented_not_chosen_accidentally(self) -> None:
        registry = CapabilityRegistry.from_manifests(
            [
                plugin_manifest("core.models.openai", provides=("model.infer",)),
                plugin_manifest("core.models.ollama", provides=("model.infer",)),
            ]
        )

        self.assertEqual(
            registry.providers_for("model.infer"),
            ("core.models.ollama", "core.models.openai"),
        )
        with self.assertRaises(CapabilityAmbiguityError):
            registry.provider_for("model.infer")

    def test_single_provider_lookup_returns_the_only_provider(self) -> None:
        registry = CapabilityRegistry.from_manifests(
            [plugin_manifest("core.models.openai", provides=("model.infer",))]
        )

        self.assertEqual(registry.provider_for("model.infer"), "core.models.openai")

    def test_duplicate_plugin_ids_are_rejected(self) -> None:
        with self.assertRaises(CapabilityRegistrationError):
            CapabilityRegistry.from_manifests(
                [
                    plugin_manifest("core.chat", provides=("conversation.create",)),
                    plugin_manifest("core.chat", requires=("model.infer",)),
                ]
            )

    def test_registry_does_not_import_or_execute_manifest_entrypoints(self) -> None:
        registry = CapabilityRegistry.from_manifests(
            [
                plugin_manifest(
                    "core.uninstalled",
                    provides=("uninstalled.run",),
                    entrypoint="missing_runtime.module:Plugin",
                )
            ]
        )

        self.assertEqual(registry.provider_for("uninstalled.run"), "core.uninstalled")


def plugin_manifest(
    plugin_id: str,
    *,
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
    entrypoint: str = "missing.module:Plugin",
) -> PluginManifest:
    return PluginManifest.from_mapping(
        {
            "id": plugin_id,
            "name": plugin_id,
            "version": "0.1.0",
            "type": "feature",
            "entrypoints": {"python": entrypoint},
            "capabilities": {
                "provides": list(provides),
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
    )


if __name__ == "__main__":
    unittest.main()
