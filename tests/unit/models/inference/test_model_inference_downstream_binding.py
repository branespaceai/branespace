from __future__ import annotations

import unittest
from dataclasses import FrozenInstanceError, replace

from branespace.app.services.extensions.runtime import (
    MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE,
    ModelInferenceDownstreamProviderRequirementDescriptor,
)
from branespace.app.services.models.inference import (
    MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE,
    MODEL_INFER_PRIMARY_PROVIDER_ROLE,
    ModelInferenceDownstreamProviderRequirementDeclaration,
    ModelInferenceProviderBindingContext,
    ModelInferenceProviderBindingContextBinding,
    model_inference_binding_context_digest,
    model_inference_provider_binding_context_from_plan,
    plan_model_inference_downstream_binding,
    plan_model_inference_provider_bindings,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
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
    def test_ready_declared_provider_binding_plan_yields_immutable_context(self) -> None:
        plan = plan_model_inference_provider_bindings(
            active_capabilities=registry_with_model_providers(
                (
                    (COMPOSITE_PLUGIN_ID, COMPOSITE_PROVIDER_ID),
                    (DOWNSTREAM_PLUGIN_ID, DOWNSTREAM_PROVIDER_ID),
                )
            ),
            primary_provider_id=COMPOSITE_PROVIDER_ID,
            downstream_provider_id=DOWNSTREAM_PROVIDER_ID,
            downstream_requirements=(
                runtime_downstream_requirement(
                    primary_provider_id=COMPOSITE_PROVIDER_ID,
                ),
            ),
        )

        context = model_inference_provider_binding_context_from_plan(plan)

        self.assertIsNotNone(context)
        assert context is not None
        self.assertEqual(context.state, "ready")
        self.assertTrue(context.downstream_required)
        self.assertEqual(context.binding_count, 2)
        self.assertEqual(context.primary.role, MODEL_INFER_PRIMARY_PROVIDER_ROLE)
        self.assertEqual(context.primary.provider_id, COMPOSITE_PROVIDER_ID)
        self.assertEqual(context.primary.provider_plugin_id, COMPOSITE_PLUGIN_ID)
        self.assertEqual(context.primary.capability_name, MODEL_INFER_CAPABILITY_NAME)
        self.assertEqual(context.primary.risk_class, "high")
        self.assertIsNotNone(context.downstream)
        assert context.downstream is not None
        self.assertEqual(context.downstream.role, MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE)
        self.assertEqual(context.downstream.provider_id, DOWNSTREAM_PROVIDER_ID)
        self.assertEqual(context.downstream.provider_plugin_id, DOWNSTREAM_PLUGIN_ID)
        self.assertEqual(
            tuple(binding.provider_id for binding in context.bindings),
            (COMPOSITE_PROVIDER_ID, DOWNSTREAM_PROVIDER_ID),
        )
        self.assertEqual(
            model_inference_binding_context_digest(context),
            context.binding_digest,
        )

        with self.assertRaises(FrozenInstanceError):
            context.primary.provider_id = DOWNSTREAM_PROVIDER_ID

    def test_binding_context_digest_is_recomputed_without_trusting_claimed_digest(self) -> None:
        context = model_inference_provider_binding_context_from_plan(
            ready_declared_provider_binding_plan()
        )
        self.assertIsNotNone(context)
        assert context is not None
        forged = replace(context, binding_digest="sha256:" + ("0" * 64))

        self.assertEqual(
            model_inference_binding_context_digest(forged),
            context.binding_digest,
        )
        self.assertNotEqual(
            model_inference_binding_context_digest(forged),
            forged.binding_digest,
        )

    def test_ready_primary_only_plan_yields_context_without_downstream_binding(self) -> None:
        plan = plan_model_inference_provider_bindings(
            active_capabilities=registry_with_model_providers(
                (
                    (COMPOSITE_PLUGIN_ID, COMPOSITE_PROVIDER_ID),
                    (DOWNSTREAM_PLUGIN_ID, DOWNSTREAM_PROVIDER_ID),
                )
            ),
            primary_provider_id=DOWNSTREAM_PROVIDER_ID,
            downstream_provider_id=None,
            downstream_requirements=(
                runtime_downstream_requirement(
                    primary_provider_id=COMPOSITE_PROVIDER_ID,
                ),
            ),
        )

        context = model_inference_provider_binding_context_from_plan(plan)

        self.assertIsNotNone(context)
        assert context is not None
        self.assertEqual(context.state, "ready")
        self.assertFalse(context.downstream_required)
        self.assertEqual(context.binding_count, 1)
        self.assertEqual(context.primary.provider_id, DOWNSTREAM_PROVIDER_ID)
        self.assertIsNone(context.downstream)
        self.assertEqual(
            tuple(binding.role for binding in context.bindings),
            (MODEL_INFER_PRIMARY_PROVIDER_ROLE,),
        )

    def test_blocked_provider_binding_plan_yields_no_context(self) -> None:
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
            downstream_requirements=(
                runtime_downstream_requirement(
                    primary_provider_id=COMPOSITE_PROVIDER_ID,
                ),
            ),
        )

        self.assertIsNone(model_inference_provider_binding_context_from_plan(plan))

    def test_malformed_ready_provider_binding_context_rejects_wrong_primary_role(
        self,
    ) -> None:
        plan = ready_declared_provider_binding_plan()
        malformed = replace(
            plan,
            primary=replace(plan.primary, role=MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE),
        )

        with self.assertRaises(ValueError):
            model_inference_provider_binding_context_from_plan(malformed)

    def test_malformed_ready_provider_binding_context_rejects_wrong_downstream_role(
        self,
    ) -> None:
        plan = ready_declared_provider_binding_plan()
        malformed = replace(
            plan,
            downstream=replace(plan.downstream, role=MODEL_INFER_PRIMARY_PROVIDER_ROLE),
        )

        with self.assertRaises(ValueError):
            model_inference_provider_binding_context_from_plan(malformed)

    def test_malformed_ready_provider_binding_context_rejects_wrong_capability(
        self,
    ) -> None:
        plan = ready_declared_provider_binding_plan()
        malformed = replace(
            plan,
            primary=replace(plan.primary, selected_capability_name="model.embed"),
        )

        with self.assertRaises(ValueError):
            model_inference_provider_binding_context_from_plan(malformed)

    def test_malformed_ready_provider_binding_context_rejects_unknown_risk_class(
        self,
    ) -> None:
        plan = ready_declared_provider_binding_plan()
        malformed = replace(
            plan,
            primary=replace(plan.primary, selected_risk_class="unsupported"),
        )

        with self.assertRaises(ValueError):
            model_inference_provider_binding_context_from_plan(malformed)

    def test_malformed_provider_binding_context_rejects_unrequired_downstream(
        self,
    ) -> None:
        primary = ModelInferenceProviderBindingContextBinding(
            role=MODEL_INFER_PRIMARY_PROVIDER_ROLE,
            provider_id=COMPOSITE_PROVIDER_ID,
            provider_plugin_id=COMPOSITE_PLUGIN_ID,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class="high",
        )
        downstream = ModelInferenceProviderBindingContextBinding(
            role=MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE,
            provider_id=DOWNSTREAM_PROVIDER_ID,
            provider_plugin_id=DOWNSTREAM_PLUGIN_ID,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class="high",
        )

        with self.assertRaises(ValueError):
            ModelInferenceProviderBindingContext(
                state="ready",
                downstream_required=False,
                execution_profile=None,
                binding_digest="sha256:" + ("0" * 64),
                primary=primary,
                downstream=downstream,
                bindings=(primary, downstream),
            )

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
            downstream_requirements=(),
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
            downstream_requirements=(
                runtime_downstream_requirement(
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
            downstream_requirements=(
                runtime_downstream_requirement(
                    primary_provider_id=COMPOSITE_PROVIDER_ID,
                ),
            ),
        )

        self.assertEqual(plan.state, "blocked")
        self.assertTrue(plan.downstream_required)
        self.assertEqual(plan.downstream.role, MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE)
        self.assertEqual(plan.downstream.binding_state, "missing_explicit")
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
            downstream_requirements=(),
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

    def test_runtime_downstream_requirement_validates_primary_provider_id(
        self,
    ) -> None:
        valid = runtime_downstream_requirement(
            primary_provider_id=COMPOSITE_PROVIDER_ID,
        )

        self.assertEqual(valid.provider_id, COMPOSITE_PROVIDER_ID)
        self.assertEqual(valid.role, MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE)
        self.assertEqual(valid.capability_name, MODEL_INFER_CAPABILITY_NAME)

        invalid_primary_provider_ids = ("", " padded", "padded ", 1)
        for primary_provider_id in invalid_primary_provider_ids:
            with (
                self.subTest(primary_provider_id=primary_provider_id),
                self.assertRaises(ValueError),
            ):
                runtime_downstream_requirement(
                    primary_provider_id=primary_provider_id,  # type: ignore[arg-type]
                )

    def test_caller_owned_requirement_is_rejected_by_runtime_planner(self) -> None:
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
                downstream_requirements=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=COMPOSITE_PROVIDER_ID,
                    ),  # type: ignore[arg-type]
                ),
            )

    def test_duplicate_runtime_downstream_requirements_are_rejected(self) -> None:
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
                downstream_requirements=(
                    runtime_downstream_requirement(
                        primary_provider_id=COMPOSITE_PROVIDER_ID,
                    ),
                    runtime_downstream_requirement(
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
            "required downstream provider must be selected explicitly by the host.",
        )
        self.assertEqual(plan.primary.binding_state, "selected")
        self.assertEqual(plan.downstream.role, MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE)
        self.assertEqual(plan.downstream.binding_state, "missing_explicit")
        self.assertEqual(
            plan.downstream.reason,
            "required downstream provider must be selected explicitly by the host.",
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
        self.assertEqual(plan.downstream.binding_state, "missing_explicit")
        self.assertEqual(
            plan.downstream.reason,
            "required downstream provider must be selected explicitly by the host.",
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


def ready_declared_provider_binding_plan():
    return plan_model_inference_provider_bindings(
        active_capabilities=registry_with_model_providers(
            (
                (COMPOSITE_PLUGIN_ID, COMPOSITE_PROVIDER_ID),
                (DOWNSTREAM_PLUGIN_ID, DOWNSTREAM_PROVIDER_ID),
            )
        ),
        primary_provider_id=COMPOSITE_PROVIDER_ID,
        downstream_provider_id=DOWNSTREAM_PROVIDER_ID,
        downstream_requirements=(
            runtime_downstream_requirement(
                primary_provider_id=COMPOSITE_PROVIDER_ID,
            ),
        ),
    )


def runtime_downstream_requirement(
    *,
    primary_provider_id: str,
) -> ModelInferenceDownstreamProviderRequirementDescriptor:
    return ModelInferenceDownstreamProviderRequirementDescriptor(
        provider_id=primary_provider_id,
        provider_plugin_id=COMPOSITE_PLUGIN_ID,
        execution_profile=MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE,
    )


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
