from __future__ import annotations

import unittest

from branespace.kernel.domain.capabilities.capability_binding import (
    CapabilityBindingPlanState,
    CapabilityBindingValidationError,
    CapabilityRoleBindingRequirement,
    CapabilityRoleBindingState,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.capabilities.binding import CapabilityBindingPolicy
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)


class CapabilityBindingPolicyTests(unittest.TestCase):
    def test_required_role_with_explicit_provider_returns_ready_plan(self) -> None:
        registry = registry_with(
            plugins=[active_plugin("context.composer.plugin")],
            providers=[
                active_provider(
                    "context.composer.default",
                    provider_plugin_id="context.composer.plugin",
                    capability_name="context.composer",
                    risk_class=RiskClass.HIGH,
                )
            ],
        )

        plan = CapabilityBindingPolicy(registry).plan(
            [
                CapabilityRoleBindingRequirement(
                    capability_name="context.composer",
                    provider_id="context.composer.default",
                )
            ]
        )

        self.assertIs(plan.state, CapabilityBindingPlanState.READY)
        self.assertEqual(plan.reason, "all required capability roles are bound.")
        self.assertEqual(len(plan.bindings), 1)
        binding = plan.bindings[0]
        self.assertIs(binding.state, CapabilityRoleBindingState.SELECTED)
        self.assertEqual(binding.reason, "explicit provider matched capability.")
        self.assertEqual(binding.capability_name, "context.composer")
        self.assertEqual(binding.requested_provider_id, "context.composer.default")
        self.assertEqual(binding.provider_count, 1)
        self.assertIsNotNone(binding.selected_provider)
        self.assertEqual(binding.selected_provider.provider_id, "context.composer.default")
        self.assertEqual(binding.selected_provider.provider_plugin_id, "context.composer.plugin")
        self.assertEqual(binding.selected_provider.capability_name, "context.composer")
        self.assertEqual(binding.selected_provider.risk_class, "high")

    def test_single_available_required_role_without_binding_is_blocked_unbound(self) -> None:
        registry = registry_with(
            plugins=[active_plugin("context.composer.plugin")],
            providers=[
                active_provider(
                    "context.composer.default",
                    provider_plugin_id="context.composer.plugin",
                    capability_name="context.composer",
                )
            ],
        )

        plan = CapabilityBindingPolicy(registry).plan(
            [CapabilityRoleBindingRequirement(capability_name="context.composer")]
        )

        self.assertIs(plan.state, CapabilityBindingPlanState.BLOCKED)
        self.assertEqual(plan.reason, "one or more capability roles could not be bound.")
        self.assertEqual(len(plan.bindings), 1)
        binding = plan.bindings[0]
        self.assertIs(binding.state, CapabilityRoleBindingState.UNBOUND_REQUIRED)
        self.assertEqual(
            binding.reason,
            "required capability role has available providers but no binding.",
        )
        self.assertEqual(binding.provider_count, 1)
        self.assertIsNone(binding.selected_provider)

    def test_multiple_required_role_providers_without_binding_are_ambiguous(self) -> None:
        registry = registry_with(
            plugins=[
                active_plugin("context.composer.zed"),
                active_plugin("context.composer.alpha"),
            ],
            providers=[
                active_provider(
                    "context.composer.zed.default",
                    provider_plugin_id="context.composer.zed",
                    capability_name="context.composer",
                ),
                active_provider(
                    "context.composer.alpha.default",
                    provider_plugin_id="context.composer.alpha",
                    capability_name="context.composer",
                    risk_class=RiskClass.HIGH,
                ),
            ],
        )

        plan = CapabilityBindingPolicy(registry).plan(
            [CapabilityRoleBindingRequirement(capability_name="context.composer")]
        )

        self.assertIs(plan.state, CapabilityBindingPlanState.BLOCKED)
        binding = plan.bindings[0]
        self.assertIs(binding.state, CapabilityRoleBindingState.AMBIGUOUS)
        self.assertEqual(binding.reason, "required capability role has multiple providers.")
        self.assertEqual(binding.provider_count, 2)
        self.assertIsNone(binding.selected_provider)
        self.assertEqual(
            tuple(provider.provider_id for provider in binding.providers),
            ("context.composer.alpha.default", "context.composer.zed.default"),
        )

    def test_optional_role_without_explicit_binding_is_omitted_even_when_available(self) -> None:
        registry = registry_with(
            plugins=[active_plugin("context.auditor.plugin")],
            providers=[
                active_provider(
                    "context.auditor.default",
                    provider_plugin_id="context.auditor.plugin",
                    capability_name="context.auditor",
                )
            ],
        )

        plan = CapabilityBindingPolicy(registry).plan(
            [
                CapabilityRoleBindingRequirement(
                    capability_name="context.auditor",
                    required=False,
                )
            ]
        )

        self.assertIs(plan.state, CapabilityBindingPlanState.READY)
        binding = plan.bindings[0]
        self.assertIs(binding.state, CapabilityRoleBindingState.OMITTED)
        self.assertEqual(binding.reason, "optional capability role was not explicitly bound.")
        self.assertEqual(binding.provider_count, 1)
        self.assertIsNone(binding.selected_provider)

    def test_explicit_invalid_provider_and_capability_mismatch_block_plan(self) -> None:
        registry = registry_with(
            plugins=[active_plugin("context.filter.plugin")],
            providers=[
                active_provider(
                    "context.filter.default",
                    provider_plugin_id="context.filter.plugin",
                    capability_name="context.filter",
                )
            ],
        )

        plan = CapabilityBindingPolicy(registry).plan(
            [
                CapabilityRoleBindingRequirement(
                    capability_name="context.composer",
                    provider_id="missing.provider",
                ),
                CapabilityRoleBindingRequirement(
                    capability_name="context.composer",
                    provider_id="context.filter.default",
                ),
            ]
        )

        self.assertIs(plan.state, CapabilityBindingPlanState.BLOCKED)
        self.assertEqual(
            [binding.state for binding in plan.bindings],
            [
                CapabilityRoleBindingState.INVALID_PROVIDER,
                CapabilityRoleBindingState.CAPABILITY_MISMATCH,
            ],
        )
        self.assertEqual(
            [binding.reason for binding in plan.bindings],
            [
                "requested provider is not active.",
                "requested provider does not provide requested capability.",
            ],
        )
        self.assertTrue(all(binding.selected_provider is None for binding in plan.bindings))

    def test_requirements_validate_capability_name_provider_id_and_required_flag(self) -> None:
        valid = CapabilityRoleBindingRequirement(
            capability_name="context.contributor",
            provider_id="context.contributor.default",
            required=False,
        )

        self.assertEqual(valid.capability_name, "context.contributor")
        self.assertEqual(valid.provider_id, "context.contributor.default")
        self.assertFalse(valid.required)

        invalid_requirements = (
            {"capability_name": "", "provider_id": None, "required": True},
            {"capability_name": " context.contributor", "provider_id": None, "required": True},
            {"capability_name": "context.contributor ", "provider_id": None, "required": True},
            {"capability_name": 1, "provider_id": None, "required": True},
            {"capability_name": "context.contributor", "provider_id": "", "required": True},
            {
                "capability_name": "context.contributor",
                "provider_id": " context.contributor.default",
                "required": True,
            },
            {
                "capability_name": "context.contributor",
                "provider_id": "context.contributor.default ",
                "required": True,
            },
            {"capability_name": "context.contributor", "provider_id": 1, "required": True},
            {"capability_name": "context.contributor", "provider_id": None, "required": 1},
        )

        for kwargs in invalid_requirements:
            with self.subTest(kwargs=kwargs), self.assertRaises(CapabilityBindingValidationError):
                CapabilityRoleBindingRequirement(**kwargs)  # type: ignore[arg-type]


def registry_with(
    *,
    plugins: list[ActivePluginDescriptor],
    providers: list[ActiveCapabilityProviderDescriptor],
) -> ActiveCapabilityRegistry:
    return ActiveCapabilityRegistry.from_descriptors(
        active_plugins=plugins,
        providers=providers,
    )


def active_plugin(plugin_id: str) -> ActivePluginDescriptor:
    return ActivePluginDescriptor(plugin_id=plugin_id)


def active_provider(
    provider_id: str,
    *,
    provider_plugin_id: str,
    capability_name: str,
    risk_class: RiskClass = RiskClass.LOW,
) -> ActiveCapabilityProviderDescriptor:
    return ActiveCapabilityProviderDescriptor(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        capability_name=capability_name,
        risk_class=risk_class,
    )


if __name__ == "__main__":
    unittest.main()
