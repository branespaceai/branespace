from __future__ import annotations

import unittest

from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.domain.plugins import PluginManifest
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityRegistry,
    CapabilityAmbiguityError,
    CapabilityDescriptor,
    CapabilityNotFoundError,
    CapabilityRegistrationError,
)


class ActiveCapabilityRegistryTests(unittest.TestCase):
    def test_capability_descriptor_validates_contract_fields(self) -> None:
        descriptor = CapabilityDescriptor(
            name="filesystem.read",
            provider_plugin_id="core.filesystem",
            risk_class="low",  # type: ignore[arg-type]
        )

        self.assertIs(descriptor.risk_class, RiskClass.LOW)

        invalid_descriptors = (
            {
                "name": " filesystem.read ",
                "provider_plugin_id": "core.filesystem",
                "risk_class": RiskClass.LOW,
            },
            {
                "name": "filesystem.read",
                "provider_plugin_id": "",
                "risk_class": RiskClass.LOW,
            },
            {
                "name": "filesystem.read",
                "provider_plugin_id": "core.filesystem",
                "risk_class": "low ",  # type: ignore[dict-item]
            },
        )

        for kwargs in invalid_descriptors:
            with self.subTest(kwargs=kwargs), self.assertRaises(CapabilityRegistrationError):
                CapabilityDescriptor(**kwargs)  # type: ignore[arg-type]

    def test_registers_provided_and_required_capabilities_from_manifest(self) -> None:
        registry = ActiveCapabilityRegistry.from_active_manifests(
            [
                plugin_manifest(
                    "core.chat",
                    provides=("conversation.create",),
                    requires=("model.infer", "memory.retrieve"),
                )
            ]
        )

        self.assertEqual(registry.providers_for("conversation.create"), ("core.chat",))
        descriptor = registry.descriptor_for("conversation.create")
        self.assertEqual(descriptor.name, "conversation.create")
        self.assertEqual(descriptor.provider_plugin_id, "core.chat")
        self.assertEqual(descriptor.risk_class, RiskClass.LOW)
        self.assertEqual(registry.providers_for("model.infer"), ())
        self.assertEqual(registry.required_by("model.infer"), ("core.chat",))
        self.assertEqual(registry.required_by("memory.retrieve"), ("core.chat",))
        self.assertEqual(registry.provided_by_plugin("core.chat"), ("conversation.create",))
        self.assertEqual(
            registry.required_by_plugin("core.chat"),
            ("memory.retrieve", "model.infer"),
        )
        self.assertTrue(registry.has_plugin("core.chat"))
        self.assertFalse(registry.has_plugin("missing.plugin"))
        self.assertTrue(registry.plugin_requires("core.chat", "model.infer"))
        self.assertFalse(registry.plugin_requires("core.chat", "filesystem.read"))
        self.assertFalse(registry.plugin_requires("missing.plugin", "model.infer"))

    def test_missing_provider_lookup_fails_cleanly(self) -> None:
        registry = ActiveCapabilityRegistry.from_active_manifests(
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
        registry = ActiveCapabilityRegistry.from_active_manifests(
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
        with self.assertRaises(CapabilityAmbiguityError):
            registry.descriptor_for("model.infer")

    def test_single_provider_lookup_returns_the_only_provider(self) -> None:
        registry = ActiveCapabilityRegistry.from_active_manifests(
            [plugin_manifest("core.models.openai", provides=("model.infer",))]
        )

        self.assertEqual(registry.provider_for("model.infer"), "core.models.openai")

    def test_duplicate_plugin_ids_are_rejected(self) -> None:
        with self.assertRaises(CapabilityRegistrationError):
            ActiveCapabilityRegistry.from_active_manifests(
                [
                    plugin_manifest("core.chat", provides=("conversation.create",)),
                    plugin_manifest("core.chat", requires=("model.infer",)),
                ]
            )

    def test_registry_does_not_import_or_execute_manifest_entrypoints(self) -> None:
        registry = ActiveCapabilityRegistry.from_active_manifests(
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
    risk_class: RiskClass = RiskClass.LOW,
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
                "provides": [
                    {"name": capability_name, "risk_class": risk_class.value}
                    for capability_name in provides
                ],
                "requires": list(requires),
            },
            "brane_types": [],
            "relation_types": [],
            "event_types": [],
            "projections": [],
            "streams": [],
            "migrations": [],
            "settings_schema": {},
        }
    )


if __name__ == "__main__":
    unittest.main()
