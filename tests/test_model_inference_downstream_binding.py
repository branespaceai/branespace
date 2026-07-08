from __future__ import annotations

import unittest

from branespace.app.services.model_inference import (
    MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE,
    MODEL_INFER_PRIMARY_PROVIDER_ROLE,
    ModelInferenceDownstreamProviderRequirementDeclaration,
    plan_model_inference_downstream_binding,
    plan_model_inference_provider_bindings,
)
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)

COMPOSITE_PLUGIN_ID = "ai.branespace.fixture.agentic_engine"
COMPOSITE_PROVIDER_ID = "ai.branespace.fixture.agentic_engine.model_infer"
DOWNSTREAM_PLUGIN_ID = "ai.branespace.fixture.deterministic_model"
DOWNSTREAM_PROVIDER_ID = "ai.branespace.fixture.deterministic_model.default"
SECOND_DOWNSTREAM_PLUGIN_ID = "ai.branespace.fixture.second_model"
SECOND_DOWNSTREAM_PROVIDER_ID = "ai.branespace.fixture.second_model.default"


class ModelInferenceDownstreamBindingTests(unittest.TestCase):
    def test_primary_without_downstream_requirement_omits_downstream_role(self) -> None:
        plan = plan_model_inference_provider_bindings(
            active_capabilities=registry_with_model_providers(
                (
                    (COMPOSITE_PLUGIN_ID, COMPOSITE_PROVIDER_ID),
                    (DOWNSTREAM_PLUGIN_ID, DOWNSTREAM_PROVIDER_ID),
                )
            ),
            primary_provider_id=DOWNSTREAM_PROVIDER_ID,
            downstream_provider_id=None,
            downstream_requirement_declarations=(),
        )

        self.assertEqual(plan.state, "ready")
        self.assertEqual(plan.reason, "model inference provider binding plan is ready.")
        self.assertFalse(plan.downstream_required)
        self.assertEqual(plan.primary.role, MODEL_INFER_PRIMARY_PROVIDER_ROLE)
        self.assertEqual(plan.primary.binding_state, "selected")
        self.assertEqual(plan.primary.selected_provider_id, DOWNSTREAM_PROVIDER_ID)
        self.assertEqual(plan.downstream.role, MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE)
        self.assertFalse(plan.downstream.required)
        self.assertEqual(plan.downstream.binding_state, "omitted")
        self.assertEqual(
            plan.downstream.reason,
            "primary provider did not declare downstream model inference requirement.",
        )
        self.assertIsNone(plan.downstream.selected_provider_id)
        self.assertEqual(
            tuple(binding.role for binding in plan.bindings),
            (
                MODEL_INFER_PRIMARY_PROVIDER_ROLE,
                MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE,
            ),
        )

    def test_declared_downstream_requirement_binds_explicit_downstream_provider(self) -> None:
        plan = plan_model_inference_provider_bindings(
            active_capabilities=registry_with_model_providers(
                (
                    (COMPOSITE_PLUGIN_ID, COMPOSITE_PROVIDER_ID),
                    (DOWNSTREAM_PLUGIN_ID, DOWNSTREAM_PROVIDER_ID),
                )
            ),
            primary_provider_id=COMPOSITE_PROVIDER_ID,
            downstream_provider_id=DOWNSTREAM_PROVIDER_ID,
            downstream_requirement_declarations=(
                ModelInferenceDownstreamProviderRequirementDeclaration(
                    primary_provider_id=COMPOSITE_PROVIDER_ID,
                ),
            ),
        )

        self.assertEqual(plan.state, "ready")
        self.assertEqual(plan.reason, "model inference downstream binding plan is ready.")
        self.assertTrue(plan.downstream_required)
        self.assertEqual(plan.primary.binding_state, "selected")
        self.assertEqual(plan.primary.selected_provider_id, COMPOSITE_PROVIDER_ID)
        self.assertEqual(plan.downstream.binding_state, "selected")
        self.assertTrue(plan.downstream.required)
        self.assertEqual(plan.downstream.selected_provider_id, DOWNSTREAM_PROVIDER_ID)

    def test_declared_downstream_requirement_keeps_implicit_downstream_ambiguous(
        self,
    ) -> None:
        plan = plan_model_inference_provider_bindings(
            active_capabilities=registry_with_model_providers(
                (
                    (COMPOSITE_PLUGIN_ID, COMPOSITE_PROVIDER_ID),
                    (DOWNSTREAM_PLUGIN_ID, DOWNSTREAM_PROVIDER_ID),
                    (SECOND_DOWNSTREAM_PLUGIN_ID, SECOND_DOWNSTREAM_PROVIDER_ID),
                )
            ),
            primary_provider_id=COMPOSITE_PROVIDER_ID,
            downstream_provider_id=None,
            downstream_requirement_declarations=(
                ModelInferenceDownstreamProviderRequirementDeclaration(
                    primary_provider_id=COMPOSITE_PROVIDER_ID,
                ),
            ),
        )

        self.assertEqual(plan.state, "blocked")
        self.assertTrue(plan.downstream_required)
        self.assertEqual(plan.downstream.role, MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE)
        self.assertEqual(plan.downstream.binding_state, "ambiguous")
        self.assertEqual(plan.downstream.provider_count, 2)
        self.assertIsNone(plan.downstream.selected_provider_id)
        self.assertEqual(
            tuple(provider.provider_id for provider in plan.downstream.providers),
            (
                DOWNSTREAM_PROVIDER_ID,
                SECOND_DOWNSTREAM_PROVIDER_ID,
            ),
        )

    def test_undeclared_downstream_binding_is_rejected_without_selecting_provider(
        self,
    ) -> None:
        plan = plan_model_inference_provider_bindings(
            active_capabilities=registry_with_model_providers(
                (
                    (COMPOSITE_PLUGIN_ID, COMPOSITE_PROVIDER_ID),
                    (DOWNSTREAM_PLUGIN_ID, DOWNSTREAM_PROVIDER_ID),
                )
            ),
            primary_provider_id=DOWNSTREAM_PROVIDER_ID,
            downstream_provider_id=COMPOSITE_PROVIDER_ID,
            downstream_requirement_declarations=(),
        )

        self.assertEqual(plan.state, "blocked")
        self.assertEqual(
            plan.reason,
            "downstream provider binding is not declared for primary provider.",
        )
        self.assertFalse(plan.downstream_required)
        self.assertEqual(plan.downstream.role, MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE)
        self.assertEqual(plan.downstream.binding_state, "undeclared")
        self.assertEqual(
            plan.downstream.reason,
            "downstream provider binding supplied without declared downstream requirement.",
        )
        self.assertEqual(plan.downstream.requested_provider_id, COMPOSITE_PROVIDER_ID)
        self.assertIsNone(plan.downstream.selected_provider_id)

    def test_downstream_requirement_declarations_validate_primary_provider_id(
        self,
    ) -> None:
        valid = ModelInferenceDownstreamProviderRequirementDeclaration(
            primary_provider_id=COMPOSITE_PROVIDER_ID,
        )

        self.assertEqual(valid.primary_provider_id, COMPOSITE_PROVIDER_ID)
        self.assertEqual(valid.role, MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE)
        self.assertEqual(valid.capability_name, MODEL_INFER_CAPABILITY_NAME)

        invalid_primary_provider_ids = ("", " padded", "padded ", 1)
        for primary_provider_id in invalid_primary_provider_ids:
            with (
                self.subTest(primary_provider_id=primary_provider_id),
                self.assertRaises(ValueError),
            ):
                ModelInferenceDownstreamProviderRequirementDeclaration(
                    primary_provider_id=primary_provider_id,  # type: ignore[arg-type]
                )

    def test_duplicate_downstream_requirement_declarations_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            plan_model_inference_provider_bindings(
                active_capabilities=registry_with_model_providers(
                    (
                        (COMPOSITE_PLUGIN_ID, COMPOSITE_PROVIDER_ID),
                        (DOWNSTREAM_PLUGIN_ID, DOWNSTREAM_PROVIDER_ID),
                    )
                ),
                primary_provider_id=COMPOSITE_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=COMPOSITE_PROVIDER_ID,
                    ),
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=COMPOSITE_PROVIDER_ID,
                    ),
                ),
            )

    def test_explicit_distinct_primary_and_downstream_bindings_are_ready(self) -> None:
        plan = plan_model_inference_downstream_binding(
            active_capabilities=registry_with_model_providers(
                (
                    (COMPOSITE_PLUGIN_ID, COMPOSITE_PROVIDER_ID),
                    (DOWNSTREAM_PLUGIN_ID, DOWNSTREAM_PROVIDER_ID),
                )
            ),
            primary_provider_id=COMPOSITE_PROVIDER_ID,
            downstream_provider_id=DOWNSTREAM_PROVIDER_ID,
        )

        self.assertEqual(plan.state, "ready")
        self.assertEqual(plan.reason, "model inference downstream binding plan is ready.")
        self.assertEqual(plan.primary.role, MODEL_INFER_PRIMARY_PROVIDER_ROLE)
        self.assertEqual(plan.primary.binding_state, "selected")
        self.assertEqual(plan.primary.selected_provider_id, COMPOSITE_PROVIDER_ID)
        self.assertEqual(plan.primary.selected_provider_plugin_id, COMPOSITE_PLUGIN_ID)
        self.assertEqual(plan.downstream.role, MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE)
        self.assertEqual(plan.downstream.binding_state, "selected")
        self.assertEqual(plan.downstream.selected_provider_id, DOWNSTREAM_PROVIDER_ID)
        self.assertEqual(plan.downstream.selected_provider_plugin_id, DOWNSTREAM_PLUGIN_ID)
        self.assertEqual(
            tuple(binding.role for binding in plan.bindings),
            (
                MODEL_INFER_PRIMARY_PROVIDER_ROLE,
                MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE,
            ),
        )

    def test_missing_downstream_binding_blocks_without_selecting_provider(self) -> None:
        plan = plan_model_inference_downstream_binding(
            active_capabilities=registry_with_model_providers(
                ((COMPOSITE_PLUGIN_ID, COMPOSITE_PROVIDER_ID),)
            ),
            primary_provider_id=COMPOSITE_PROVIDER_ID,
            downstream_provider_id=None,
        )

        self.assertEqual(plan.state, "blocked")
        self.assertEqual(
            plan.reason,
            "one or more model inference provider roles could not be bound.",
        )
        self.assertEqual(plan.primary.binding_state, "selected")
        self.assertEqual(plan.downstream.role, MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE)
        self.assertEqual(plan.downstream.binding_state, "missing_required")
        self.assertEqual(
            plan.downstream.reason,
            "required downstream provider role has no distinct active providers.",
        )
        self.assertEqual(plan.downstream.provider_count, 0)
        self.assertIsNone(plan.downstream.selected_provider_id)
        self.assertEqual(plan.downstream.providers, ())

    def test_ambiguous_downstream_binding_blocks_without_selecting_provider(self) -> None:
        plan = plan_model_inference_downstream_binding(
            active_capabilities=registry_with_model_providers(
                (
                    (COMPOSITE_PLUGIN_ID, COMPOSITE_PROVIDER_ID),
                    (DOWNSTREAM_PLUGIN_ID, DOWNSTREAM_PROVIDER_ID),
                    (SECOND_DOWNSTREAM_PLUGIN_ID, SECOND_DOWNSTREAM_PROVIDER_ID),
                )
            ),
            primary_provider_id=COMPOSITE_PROVIDER_ID,
            downstream_provider_id=None,
        )

        self.assertEqual(plan.state, "blocked")
        self.assertEqual(plan.downstream.role, MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE)
        self.assertEqual(plan.downstream.binding_state, "ambiguous")
        self.assertEqual(
            plan.downstream.reason,
            "required capability role has multiple providers.",
        )
        self.assertEqual(plan.downstream.provider_count, 2)
        self.assertIsNone(plan.downstream.selected_provider_id)
        self.assertEqual(
            tuple(provider.provider_id for provider in plan.downstream.providers),
            (
                DOWNSTREAM_PROVIDER_ID,
                SECOND_DOWNSTREAM_PROVIDER_ID,
            ),
        )

    def test_self_recursive_downstream_binding_is_rejected_after_selection(self) -> None:
        plan = plan_model_inference_downstream_binding(
            active_capabilities=registry_with_model_providers(
                (
                    (COMPOSITE_PLUGIN_ID, COMPOSITE_PROVIDER_ID),
                    (DOWNSTREAM_PLUGIN_ID, DOWNSTREAM_PROVIDER_ID),
                )
            ),
            primary_provider_id=COMPOSITE_PROVIDER_ID,
            downstream_provider_id=COMPOSITE_PROVIDER_ID,
        )

        self.assertEqual(plan.state, "blocked")
        self.assertEqual(plan.reason, "downstream provider must be distinct from primary provider.")
        self.assertEqual(plan.primary.binding_state, "selected")
        self.assertEqual(plan.primary.selected_provider_id, COMPOSITE_PROVIDER_ID)
        self.assertEqual(plan.downstream.role, MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE)
        self.assertEqual(plan.downstream.binding_state, "self_recursive")
        self.assertEqual(plan.downstream.reason, "downstream provider matches primary provider.")
        self.assertEqual(plan.downstream.selected_provider_id, COMPOSITE_PROVIDER_ID)


def registry_with_model_providers(
    provider_pairs: tuple[tuple[str, str], ...],
) -> ActiveCapabilityRegistry:
    plugin_ids = tuple(plugin_id for plugin_id, _provider_id in provider_pairs)
    return ActiveCapabilityRegistry.from_descriptors(
        active_plugins=tuple(ActivePluginDescriptor(plugin_id) for plugin_id in plugin_ids),
        providers=tuple(
            ActiveCapabilityProviderDescriptor(
                provider_id=provider_id,
                provider_plugin_id=plugin_id,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
            )
            for plugin_id, provider_id in provider_pairs
        ),
    )


if __name__ == "__main__":
    unittest.main()
