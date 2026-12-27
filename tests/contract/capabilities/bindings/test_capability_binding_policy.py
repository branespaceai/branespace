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
from tests.support.capabilities.registry import ProviderSpec, registry_with


class CapabilityBindingPolicyTests(unittest.TestCase):
    def test_required_role_with_explicit_provider_returns_ready_plan(self) -> None:
        registry = registry_with(
            ProviderSpec(
                "context.composer.default",
                plugin_id="context.composer.plugin",
                capability="context.composer",
                risk_class=RiskClass.HIGH,
            )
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

    def test_available_roles_without_explicit_binding(self) -> None:
        composer = "context.composer"
        single = ProviderSpec("context.composer.default", "context.composer.plugin", composer)
        zed = ProviderSpec("context.composer.zed.default", "context.composer.zed", composer)
        alpha = ProviderSpec(
            "context.composer.alpha.default", "context.composer.alpha", composer, RiskClass.HIGH
        )
        auditor = ProviderSpec(
            "context.auditor.default", "context.auditor.plugin", "context.auditor"
        )
        for role, specs, candidates, state, reason in (
            (
                CapabilityRoleBindingRequirement(composer),
                (single,),
                (single.provider_id,),
                CapabilityRoleBindingState.UNBOUND_REQUIRED,
                "required capability role has available providers but no binding.",
            ),
            (
                CapabilityRoleBindingRequirement(composer),
                (zed, alpha),
                (alpha.provider_id, zed.provider_id),
                CapabilityRoleBindingState.AMBIGUOUS,
                "required capability role has multiple providers.",
            ),
            (
                CapabilityRoleBindingRequirement("context.auditor", required=False),
                (auditor,),
                (auditor.provider_id,),
                CapabilityRoleBindingState.OMITTED,
                "optional capability role was not explicitly bound.",
            ),
        ):
            with self.subTest(state=state):
                plan = CapabilityBindingPolicy(registry_with(*specs)).plan([role])
                if state is CapabilityRoleBindingState.OMITTED:
                    self.assertIs(plan.state, CapabilityBindingPlanState.READY)
                    self.assertEqual(plan.reason, "all required capability roles are bound.")
                else:
                    self.assertIs(plan.state, CapabilityBindingPlanState.BLOCKED)
                    self.assertEqual(
                        plan.reason, "one or more capability roles could not be bound."
                    )
                self.assertEqual(len(plan.bindings), 1)
                binding = plan.bindings[0]
                self.assertIs(binding.state, state)
                self.assertEqual(binding.reason, reason)
                self.assertEqual(binding.capability_name, role.capability_name)
                self.assertIs(binding.required, role.required)
                self.assertIsNone(binding.requested_provider_id)
                self.assertIsNone(binding.selected_provider)
                self.assertEqual(binding.provider_count, len(candidates))
                self.assertEqual(tuple(p.provider_id for p in binding.providers), candidates)

    def test_explicit_invalid_provider_and_capability_mismatch_block_plan(self) -> None:
        registry = registry_with(
            ProviderSpec(
                "context.filter.default",
                plugin_id="context.filter.plugin",
                capability="context.filter",
            )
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


if __name__ == "__main__":
    unittest.main()
