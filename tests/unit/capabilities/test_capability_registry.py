from __future__ import annotations

import unittest

from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
    CapabilityAmbiguityError,
    CapabilityNotFoundError,
    CapabilityRegistrationError,
)


class ActiveCapabilityRegistryTests(unittest.TestCase):
    def test_active_provider_descriptor_validates_contract_fields(self) -> None:
        descriptor = ActiveCapabilityProviderDescriptor(
            provider_id="core.filesystem.local",
            provider_plugin_id="core.filesystem",
            capability_name="filesystem.read",
            risk_class="low",  # type: ignore[arg-type]
        )

        self.assertEqual(descriptor.provider_id, "core.filesystem.local")
        self.assertEqual(descriptor.provider_plugin_id, "core.filesystem")
        self.assertEqual(descriptor.capability_name, "filesystem.read")
        self.assertIs(descriptor.risk_class, RiskClass.LOW)

        valid_fields = {
            "provider_id": "core.filesystem.local",
            "provider_plugin_id": "core.filesystem",
            "capability_name": "filesystem.read",
            "risk_class": RiskClass.LOW,
        }
        invalid_descriptors = (
            {**valid_fields, "provider_id": ""},
            {**valid_fields, "provider_id": " core.filesystem.local "},
            {**valid_fields, "provider_plugin_id": ""},
            {**valid_fields, "provider_plugin_id": " core.filesystem "},
            {**valid_fields, "capability_name": ""},
            {**valid_fields, "capability_name": " filesystem.read "},
            {**valid_fields, "risk_class": ""},
            {**valid_fields, "risk_class": "low "},
            {**valid_fields, "risk_class": "unknown"},
        )

        for kwargs in invalid_descriptors:
            with self.subTest(kwargs=kwargs), self.assertRaises(CapabilityRegistrationError):
                ActiveCapabilityProviderDescriptor(**kwargs)  # type: ignore[arg-type]

    def test_active_plugin_descriptor_validates_and_normalizes_requirements(self) -> None:
        descriptor = ActivePluginDescriptor(
            plugin_id="core.chat",
            required_capabilities=("model.infer", "memory.retrieve"),
        )

        self.assertEqual(descriptor.plugin_id, "core.chat")
        self.assertEqual(descriptor.required_capabilities, ("memory.retrieve", "model.infer"))

        invalid_descriptors = (
            {
                "plugin_id": "",
                "required_capabilities": (),
            },
            {
                "plugin_id": " core.chat ",
                "required_capabilities": (),
            },
            {
                "plugin_id": "core.chat",
                "required_capabilities": ("",),
            },
            {
                "plugin_id": "core.chat",
                "required_capabilities": (" model.infer ",),
            },
            {
                "plugin_id": "core.chat",
                "required_capabilities": ("model.infer", "model.infer"),
            },
        )

        for kwargs in invalid_descriptors:
            with self.subTest(kwargs=kwargs), self.assertRaises(CapabilityRegistrationError):
                ActivePluginDescriptor(**kwargs)

    def test_registers_active_plugins_and_provider_descriptors(self) -> None:
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=[
                active_plugin(
                    "core.chat",
                    requires=("model.infer", "memory.retrieve"),
                )
            ],
            providers=[
                ActiveCapabilityProviderDescriptor(
                    provider_id="core.chat.default",
                    provider_plugin_id="core.chat",
                    capability_name="conversation.create",
                    risk_class=RiskClass.LOW,
                )
            ],
        )

        self.assertEqual(registry.providers_for("conversation.create"), ("core.chat.default",))
        descriptor = registry.descriptor_for("conversation.create")
        self.assertEqual(descriptor.provider_id, "core.chat.default")
        self.assertEqual(descriptor.provider_plugin_id, "core.chat")
        self.assertEqual(descriptor.capability_name, "conversation.create")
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

    def test_descriptors_for_returns_provider_descriptors_sorted_by_provider_id(self) -> None:
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=[
                active_plugin("core.models.openai"),
                active_plugin("core.models.local"),
            ],
            providers=[
                model_provider(
                    "provider.z",
                    provider_plugin_id="core.models.openai",
                    risk_class=RiskClass.MEDIUM,
                ),
                model_provider("provider.a", provider_plugin_id="core.models.local"),
            ],
        )

        descriptors = registry.descriptors_for("model.infer")

        self.assertEqual(
            tuple(descriptor.provider_id for descriptor in descriptors),
            ("provider.a", "provider.z"),
        )
        self.assertIs(descriptors[0].risk_class, RiskClass.LOW)
        self.assertIs(descriptors[1].risk_class, RiskClass.MEDIUM)

    def test_descriptors_returns_all_provider_descriptors_sorted_deterministically(self) -> None:
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=[
                active_plugin("core.models.openai"),
                active_plugin("core.embeddings.local"),
                active_plugin("core.browser"),
            ],
            providers=[
                ActiveCapabilityProviderDescriptor(
                    provider_id="openai.chat.strong",
                    provider_plugin_id="core.models.openai",
                    capability_name="model.chat.infer",
                    risk_class=RiskClass.MEDIUM,
                ),
                ActiveCapabilityProviderDescriptor(
                    provider_id="browser.default",
                    provider_plugin_id="core.browser",
                    capability_name="browser.navigate",
                    risk_class=RiskClass.HIGH,
                ),
                ActiveCapabilityProviderDescriptor(
                    provider_id="local.embedding",
                    provider_plugin_id="core.embeddings.local",
                    capability_name="embedding.create",
                    risk_class=RiskClass.LOW,
                ),
            ],
        )

        descriptors = registry.descriptors()

        self.assertEqual(
            [
                (
                    descriptor.capability_name,
                    descriptor.provider_id,
                    descriptor.provider_plugin_id,
                    descriptor.risk_class.value,
                )
                for descriptor in descriptors
            ],
            [
                (
                    "browser.navigate",
                    "browser.default",
                    "core.browser",
                    "high",
                ),
                (
                    "embedding.create",
                    "local.embedding",
                    "core.embeddings.local",
                    "low",
                ),
                (
                    "model.chat.infer",
                    "openai.chat.strong",
                    "core.models.openai",
                    "medium",
                ),
            ],
        )

    def test_register_provider_requires_registered_active_plugin(self) -> None:
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=[active_plugin("core.chat")],
            providers=[],
        )

        with self.assertRaises(CapabilityRegistrationError):
            registry.register_provider(
                model_provider("core.models.default", provider_plugin_id="core.models")
            )

    def test_register_provider_rejects_provider_id_matching_provider_plugin_id(self) -> None:
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=[active_plugin("core.models.openai")],
            providers=[],
        )

        with self.assertRaises(CapabilityRegistrationError):
            registry.register_provider(
                model_provider("core.models.openai", provider_plugin_id="core.models.openai")
            )

    def test_register_provider_rejects_provider_id_matching_different_active_plugin_id(
        self,
    ) -> None:
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=[
                active_plugin("core.models.openai"),
                active_plugin("core.models.local"),
            ],
            providers=[],
        )

        with self.assertRaises(CapabilityRegistrationError):
            registry.register_provider(
                model_provider("core.models.local", provider_plugin_id="core.models.openai")
            )

    def test_register_active_plugin_rejects_plugin_id_matching_existing_provider_id(self) -> None:
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=[active_plugin("core.models.openai")],
            providers=[model_provider("model.default", provider_plugin_id="core.models.openai")],
        )

        with self.assertRaises(CapabilityRegistrationError):
            registry.register_active_plugin(active_plugin("model.default"))

    def test_missing_provider_lookup_fails_cleanly(self) -> None:
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=[active_plugin("core.chat", requires=("model.infer",))],
            providers=[
                ActiveCapabilityProviderDescriptor(
                    provider_id="core.chat.default",
                    provider_plugin_id="core.chat",
                    capability_name="conversation.create",
                    risk_class=RiskClass.LOW,
                )
            ],
        )

        with self.assertRaises(CapabilityNotFoundError):
            registry.provider_for("model.infer")

    def test_multiple_providers_are_explicitly_represented_not_chosen_accidentally(self) -> None:
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=[
                active_plugin("core.models.openai"),
                active_plugin("core.models.ollama"),
            ],
            providers=[
                model_provider("openai.default", provider_plugin_id="core.models.openai"),
                model_provider("ollama.local", provider_plugin_id="core.models.ollama"),
            ],
        )

        self.assertEqual(
            registry.providers_for("model.infer"),
            ("ollama.local", "openai.default"),
        )
        with self.assertRaises(CapabilityAmbiguityError):
            registry.provider_for("model.infer")
        with self.assertRaises(CapabilityAmbiguityError):
            registry.descriptor_for("model.infer")

    def test_single_provider_lookup_returns_the_only_provider(self) -> None:
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=[active_plugin("core.models.openai")],
            providers=[model_provider("openai.default", provider_plugin_id="core.models.openai")],
        )

        self.assertEqual(registry.provider_for("model.infer"), "openai.default")
        self.assertEqual(registry.descriptor_for("model.infer").provider_id, "openai.default")

    def test_duplicate_plugin_ids_are_rejected(self) -> None:
        with self.assertRaises(CapabilityRegistrationError):
            ActiveCapabilityRegistry.from_descriptors(
                active_plugins=[
                    active_plugin("core.chat"),
                    active_plugin("core.chat", requires=("model.infer",)),
                ],
                providers=[],
            )

    def test_duplicate_provider_ids_are_rejected(self) -> None:
        with self.assertRaises(CapabilityRegistrationError):
            ActiveCapabilityRegistry.from_descriptors(
                active_plugins=[
                    active_plugin("core.models.openai"),
                    active_plugin("core.models.local"),
                ],
                providers=[
                    model_provider("model.default", provider_plugin_id="core.models.openai"),
                    model_provider("model.default", provider_plugin_id="core.models.local"),
                ],
            )

    def test_active_plugin_can_be_registered_before_its_provider(self) -> None:
        registry = ActiveCapabilityRegistry()

        registry.register_active_plugin(active_plugin("core.uninstalled"))
        registry.register_provider(
            ActiveCapabilityProviderDescriptor(
                provider_id="core.uninstalled.default",
                provider_plugin_id="core.uninstalled",
                capability_name="uninstalled.run",
                risk_class=RiskClass.LOW,
            )
        )

        self.assertEqual(registry.provider_for("uninstalled.run"), "core.uninstalled.default")

    def test_registry_built_for_publication_is_sealed(self) -> None:
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(active_plugin("core.models"),),
            providers=(model_provider("core.models.default", provider_plugin_id="core.models"),),
        )
        registry.seal()

        self.assertTrue(registry.sealed)
        with self.assertRaisesRegex(CapabilityRegistrationError, "registry is sealed"):
            registry.register_active_plugin(active_plugin("core.late"))
        with self.assertRaisesRegex(CapabilityRegistrationError, "registry is sealed"):
            registry.register_provider(
                model_provider("core.models.late", provider_plugin_id="core.models")
            )


def active_plugin(
    plugin_id: str,
    *,
    requires: tuple[str, ...] = (),
) -> ActivePluginDescriptor:
    return ActivePluginDescriptor(
        plugin_id=plugin_id,
        required_capabilities=requires,
    )


def model_provider(
    provider_id: str,
    *,
    provider_plugin_id: str,
    risk_class: RiskClass = RiskClass.LOW,
) -> ActiveCapabilityProviderDescriptor:
    return ActiveCapabilityProviderDescriptor(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        capability_name="model.infer",
        risk_class=risk_class,
    )


if __name__ == "__main__":
    unittest.main()
