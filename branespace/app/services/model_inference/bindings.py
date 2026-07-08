from __future__ import annotations

from dataclasses import dataclass, replace

from branespace.kernel.domain.capability_binding import (
    CapabilityRoleBinding,
    CapabilityRoleBindingProvider,
    CapabilityRoleBindingRequirement,
    CapabilityRoleBindingState,
)
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.services.capabilities.binding import CapabilityBindingPolicy
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)

MODEL_INFER_PRIMARY_PROVIDER_ROLE = "model.infer.primary_provider"
MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE = "model.infer.downstream_provider"

READY_REASON = "model inference downstream binding plan is ready."
BLOCKED_REASON = "one or more model inference provider roles could not be bound."
SELF_RECURSIVE_REASON = "downstream provider must be distinct from primary provider."
SELF_RECURSIVE_BINDING_REASON = "downstream provider matches primary provider."
NO_DISTINCT_DOWNSTREAM_REASON = (
    "required downstream provider role has no distinct active providers."
)


@dataclass(frozen=True)
class ModelInferenceProviderBindingProviderResult:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: str


@dataclass(frozen=True)
class ModelInferenceProviderRoleBindingResult:
    role: str
    capability_name: str
    required: bool
    requested_provider_id: str | None
    binding_state: str
    reason: str
    provider_count: int
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_capability_name: str | None
    selected_risk_class: str | None
    providers: tuple[ModelInferenceProviderBindingProviderResult, ...]


@dataclass(frozen=True)
class ModelInferenceDownstreamBindingPlanResult:
    state: str
    reason: str
    primary: ModelInferenceProviderRoleBindingResult
    downstream: ModelInferenceProviderRoleBindingResult
    bindings: tuple[ModelInferenceProviderRoleBindingResult, ...]


def plan_model_inference_downstream_binding(
    *,
    active_capabilities: ActiveCapabilityRegistry,
    primary_provider_id: str | None,
    downstream_provider_id: str | None,
) -> ModelInferenceDownstreamBindingPlanResult:
    primary_binding = bind_model_infer_provider_role(
        active_capabilities=active_capabilities,
        provider_id=primary_provider_id,
    )
    primary = binding_result(
        role=MODEL_INFER_PRIMARY_PROVIDER_ROLE,
        binding=primary_binding,
    )

    downstream_capabilities = downstream_active_capabilities(
        active_capabilities=active_capabilities,
        primary=primary,
        downstream_provider_id=downstream_provider_id,
    )
    downstream_binding = bind_model_infer_provider_role(
        active_capabilities=downstream_capabilities,
        provider_id=downstream_provider_id,
    )
    downstream = binding_result(
        role=MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE,
        binding=downstream_binding,
    )

    if (
        downstream.binding_state == CapabilityRoleBindingState.MISSING_REQUIRED.value
        and primary.selected_provider_id is not None
    ):
        downstream = replace(downstream, reason=NO_DISTINCT_DOWNSTREAM_REASON)

    if primary.binding_state == "selected" and downstream.binding_state == "selected":
        if primary.selected_provider_id == downstream.selected_provider_id:
            downstream = replace(
                downstream,
                binding_state="self_recursive",
                reason=SELF_RECURSIVE_BINDING_REASON,
            )
            return plan_result(
                state="blocked",
                reason=SELF_RECURSIVE_REASON,
                primary=primary,
                downstream=downstream,
            )
        return plan_result(
            state="ready",
            reason=READY_REASON,
            primary=primary,
            downstream=downstream,
        )

    return plan_result(
        state="blocked",
        reason=BLOCKED_REASON,
        primary=primary,
        downstream=downstream,
    )


def bind_model_infer_provider_role(
    *,
    active_capabilities: ActiveCapabilityRegistry,
    provider_id: str | None,
) -> CapabilityRoleBinding:
    plan = CapabilityBindingPolicy(active_capabilities).plan(
        (
            CapabilityRoleBindingRequirement(
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                provider_id=provider_id,
            ),
        )
    )
    return plan.bindings[0]


def downstream_active_capabilities(
    *,
    active_capabilities: ActiveCapabilityRegistry,
    primary: ModelInferenceProviderRoleBindingResult,
    downstream_provider_id: str | None,
) -> ActiveCapabilityRegistry:
    if (
        primary.selected_provider_id is None
        or downstream_provider_id == primary.selected_provider_id
    ):
        return active_capabilities
    return registry_without_provider(
        active_capabilities=active_capabilities,
        provider_id=primary.selected_provider_id,
    )


def registry_without_provider(
    *,
    active_capabilities: ActiveCapabilityRegistry,
    provider_id: str,
) -> ActiveCapabilityRegistry:
    providers = tuple(
        descriptor
        for descriptor in active_capabilities.descriptors()
        if descriptor.provider_id != provider_id
    )
    plugin_ids = tuple(sorted({descriptor.provider_plugin_id for descriptor in providers}))
    return ActiveCapabilityRegistry.from_descriptors(
        active_plugins=tuple(ActivePluginDescriptor(plugin_id) for plugin_id in plugin_ids),
        providers=providers,
    )


def plan_result(
    *,
    state: str,
    reason: str,
    primary: ModelInferenceProviderRoleBindingResult,
    downstream: ModelInferenceProviderRoleBindingResult,
) -> ModelInferenceDownstreamBindingPlanResult:
    bindings = (primary, downstream)
    return ModelInferenceDownstreamBindingPlanResult(
        state=state,
        reason=reason,
        primary=primary,
        downstream=downstream,
        bindings=bindings,
    )


def binding_result(
    *,
    role: str,
    binding: CapabilityRoleBinding,
) -> ModelInferenceProviderRoleBindingResult:
    selected_provider = binding.selected_provider
    return ModelInferenceProviderRoleBindingResult(
        role=role,
        capability_name=binding.capability_name,
        required=binding.required,
        requested_provider_id=binding.requested_provider_id,
        binding_state=binding.state.value,
        reason=binding.reason,
        provider_count=binding.provider_count,
        selected_provider_id=selected_provider.provider_id if selected_provider else None,
        selected_provider_plugin_id=(
            selected_provider.provider_plugin_id if selected_provider else None
        ),
        selected_capability_name=selected_provider.capability_name if selected_provider else None,
        selected_risk_class=selected_provider.risk_class if selected_provider else None,
        providers=tuple(provider_result(provider) for provider in binding.providers),
    )


def provider_result(
    provider: CapabilityRoleBindingProvider,
) -> ModelInferenceProviderBindingProviderResult:
    return ModelInferenceProviderBindingProviderResult(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        risk_class=provider.risk_class,
    )
