from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace

from branespace.kernel.domain.capabilities.capability_binding import (
    CapabilityBindingValidationError,
    CapabilityRoleBinding,
    CapabilityRoleBindingProvider,
    CapabilityRoleBindingRequirement,
    CapabilityRoleBindingState,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_composites import (
    MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE,
    ModelInferenceDownstreamProviderRequirementDescriptor,
)
from branespace.kernel.services.capabilities.binding import CapabilityBindingPolicy
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)

MODEL_INFER_PRIMARY_PROVIDER_ROLE = "model.infer.primary_provider"
MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE = "model.infer.downstream_provider"

READY_REASON = "model inference downstream binding plan is ready."
PROVIDER_BINDING_READY_REASON = "model inference provider binding plan is ready."
BLOCKED_REASON = "one or more model inference provider roles could not be bound."
SELF_RECURSIVE_REASON = "downstream provider must be distinct from primary provider."
SELF_RECURSIVE_BINDING_REASON = "downstream provider matches primary provider."
NO_DISTINCT_DOWNSTREAM_REASON = (
    "required downstream provider role has no distinct active providers."
)
NO_DOWNSTREAM_REQUIREMENT_REASON = (
    "primary provider did not declare downstream model inference requirement."
)
UNDECLARED_DOWNSTREAM_REASON = "downstream provider binding is not declared for primary provider."
UNDECLARED_DOWNSTREAM_BINDING_REASON = (
    "downstream provider binding supplied without declared downstream requirement."
)
EXPLICIT_DOWNSTREAM_REQUIRED_REASON = (
    "required downstream provider must be selected explicitly by the host."
)
CALLER_SUPPLIED_DOWNSTREAM_REQUIREMENT_REASON = (
    "caller-supplied downstream requirement declarations are not authoritative."
)
_BINDING_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")


@dataclass(frozen=True)
class ModelInferenceDownstreamProviderRequirementDeclaration:
    """Legacy caller declaration retained only for fail-closed API compatibility."""

    primary_provider_id: str
    role: str = MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE
    capability_name: str = MODEL_INFER_CAPABILITY_NAME
    required: bool = True
    execution_profile: str = MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "primary_provider_id",
            require_non_empty_binding_field(
                "primary_provider_id",
                self.primary_provider_id,
            ),
        )
        if self.role != MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE:
            raise CapabilityBindingValidationError("role must be model.infer.downstream_provider.")
        if self.capability_name != MODEL_INFER_CAPABILITY_NAME:
            raise CapabilityBindingValidationError("capability_name must be model.infer.")
        if self.required is not True:
            raise CapabilityBindingValidationError("downstream provider requirement is required.")
        if self.execution_profile != MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE:
            raise CapabilityBindingValidationError("execution_profile is unsupported.")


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
    downstream_required: bool
    execution_profile: str | None
    binding_digest: str | None
    primary: ModelInferenceProviderRoleBindingResult
    downstream: ModelInferenceProviderRoleBindingResult
    bindings: tuple[ModelInferenceProviderRoleBindingResult, ...]


@dataclass(frozen=True)
class ModelInferenceProviderBindingContextBinding:
    role: str
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "role",
            require_non_empty_binding_field("role", self.role),
        )
        object.__setattr__(
            self,
            "provider_id",
            require_non_empty_binding_field("provider_id", self.provider_id),
        )
        object.__setattr__(
            self,
            "provider_plugin_id",
            require_non_empty_binding_field("provider_plugin_id", self.provider_plugin_id),
        )
        object.__setattr__(
            self,
            "capability_name",
            require_non_empty_binding_field("capability_name", self.capability_name),
        )
        object.__setattr__(
            self,
            "risk_class",
            require_non_empty_binding_field("risk_class", self.risk_class),
        )
        if self.role not in (
            MODEL_INFER_PRIMARY_PROVIDER_ROLE,
            MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE,
        ):
            raise CapabilityBindingValidationError(
                "binding context role must be a model inference provider role."
            )
        if self.capability_name != MODEL_INFER_CAPABILITY_NAME:
            raise CapabilityBindingValidationError("capability_name must be model.infer.")
        try:
            RiskClass(self.risk_class)
        except ValueError as exc:
            raise CapabilityBindingValidationError("risk_class is not supported.") from exc


@dataclass(frozen=True)
class ModelInferenceProviderBindingContext:
    state: str
    downstream_required: bool
    execution_profile: str | None
    binding_digest: str
    primary: ModelInferenceProviderBindingContextBinding
    downstream: ModelInferenceProviderBindingContextBinding | None
    bindings: tuple[ModelInferenceProviderBindingContextBinding, ...]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "state",
            require_non_empty_binding_field("state", self.state),
        )
        if self.state != "ready":
            raise CapabilityBindingValidationError("binding context state must be ready.")
        if not isinstance(self.downstream_required, bool):
            raise CapabilityBindingValidationError("downstream_required must be a bool.")
        if self.downstream_required:
            if self.execution_profile != MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE:
                raise CapabilityBindingValidationError(
                    "composite binding context execution_profile is unsupported."
                )
        elif self.execution_profile is not None:
            raise CapabilityBindingValidationError(
                "primary-only binding context must not have an execution_profile."
            )
        if (
            not isinstance(self.binding_digest, str)
            or _BINDING_DIGEST_PATTERN.fullmatch(self.binding_digest) is None
        ):
            raise CapabilityBindingValidationError("binding_digest must be a sha256 digest.")
        if not isinstance(self.primary, ModelInferenceProviderBindingContextBinding):
            raise CapabilityBindingValidationError(
                "primary must be a ModelInferenceProviderBindingContextBinding."
            )
        if self.primary.role != MODEL_INFER_PRIMARY_PROVIDER_ROLE:
            raise CapabilityBindingValidationError(
                "primary binding role must be model.infer.primary_provider."
            )
        if self.downstream is not None and not isinstance(
            self.downstream,
            ModelInferenceProviderBindingContextBinding,
        ):
            raise CapabilityBindingValidationError(
                "downstream must be a ModelInferenceProviderBindingContextBinding."
            )
        if (
            self.downstream is not None
            and self.downstream.role != MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE
        ):
            raise CapabilityBindingValidationError(
                "downstream binding role must be model.infer.downstream_provider."
            )
        object.__setattr__(self, "bindings", tuple(self.bindings))
        for binding in self.bindings:
            if not isinstance(binding, ModelInferenceProviderBindingContextBinding):
                raise CapabilityBindingValidationError(
                    "bindings must contain ModelInferenceProviderBindingContextBinding values."
                )
        if not self.bindings or self.bindings[0] != self.primary:
            raise CapabilityBindingValidationError("bindings must start with primary.")
        if self.downstream_required and self.downstream is None:
            raise CapabilityBindingValidationError("downstream binding is required.")
        if not self.downstream_required and self.downstream is not None:
            raise CapabilityBindingValidationError("downstream binding must not be present.")
        if self.downstream is None and len(self.bindings) != 1:
            raise CapabilityBindingValidationError(
                "primary-only binding context must contain one binding."
            )
        if self.downstream is not None and self.bindings != (self.primary, self.downstream):
            raise CapabilityBindingValidationError(
                "downstream binding context must contain primary and downstream."
            )

    @property
    def binding_count(self) -> int:
        return len(self.bindings)


def plan_model_inference_provider_bindings(
    *,
    active_capabilities: ActiveCapabilityRegistry,
    primary_provider_id: str | None,
    downstream_provider_id: str | None,
    downstream_requirements: Iterable[ModelInferenceDownstreamProviderRequirementDescriptor] = (),
) -> ModelInferenceDownstreamBindingPlanResult:
    requirements = downstream_requirements_by_provider(downstream_requirements)
    primary_binding = bind_model_infer_provider_role(
        active_capabilities=active_capabilities,
        provider_id=primary_provider_id,
    )
    primary = binding_result(
        role=MODEL_INFER_PRIMARY_PROVIDER_ROLE,
        binding=primary_binding,
    )

    if primary.binding_state != CapabilityRoleBindingState.SELECTED.value:
        downstream = downstream_not_required_result(
            active_capabilities=active_capabilities,
            primary=primary,
            downstream_provider_id=downstream_provider_id,
            binding_state=CapabilityRoleBindingState.OMITTED.value,
            reason=NO_DOWNSTREAM_REQUIREMENT_REASON,
        )
        return plan_result(
            state="blocked",
            reason=BLOCKED_REASON,
            primary=primary,
            downstream=downstream,
            downstream_required=False,
            execution_profile=None,
        )

    requirement = requirements.get(primary.selected_provider_id)
    downstream_required = requirement is not None
    if not downstream_required:
        binding_state = CapabilityRoleBindingState.OMITTED.value
        reason = NO_DOWNSTREAM_REQUIREMENT_REASON
        plan_state = "ready"
        plan_reason = PROVIDER_BINDING_READY_REASON
        if downstream_provider_id is not None:
            binding_state = "undeclared"
            reason = UNDECLARED_DOWNSTREAM_BINDING_REASON
            plan_state = "blocked"
            plan_reason = UNDECLARED_DOWNSTREAM_REASON
        downstream = downstream_not_required_result(
            active_capabilities=active_capabilities,
            primary=primary,
            downstream_provider_id=downstream_provider_id,
            binding_state=binding_state,
            reason=reason,
        )
        return plan_result(
            state=plan_state,
            reason=plan_reason,
            primary=primary,
            downstream=downstream,
            downstream_required=False,
            execution_profile=None,
        )

    return plan_required_model_inference_downstream_binding(
        active_capabilities=active_capabilities,
        primary=primary,
        downstream_provider_id=downstream_provider_id,
        execution_profile=requirement.execution_profile,
    )


def model_inference_provider_binding_context_from_plan(
    plan: ModelInferenceDownstreamBindingPlanResult,
) -> ModelInferenceProviderBindingContext | None:
    if plan.state != "ready":
        return None
    primary = selected_context_binding(plan.primary)
    if primary is None:
        return None
    if not plan.downstream_required:
        return ModelInferenceProviderBindingContext(
            state="ready",
            downstream_required=False,
            execution_profile=None,
            binding_digest=require_plan_binding_digest(plan),
            primary=primary,
            downstream=None,
            bindings=(primary,),
        )
    downstream = selected_context_binding(plan.downstream)
    if downstream is None:
        return None
    return ModelInferenceProviderBindingContext(
        state="ready",
        downstream_required=True,
        execution_profile=plan.execution_profile,
        binding_digest=require_plan_binding_digest(plan),
        primary=primary,
        downstream=downstream,
        bindings=(primary, downstream),
    )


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

    return plan_required_model_inference_downstream_binding(
        active_capabilities=active_capabilities,
        primary=primary,
        downstream_provider_id=downstream_provider_id,
        execution_profile=MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE,
    )


def plan_required_model_inference_downstream_binding(
    *,
    active_capabilities: ActiveCapabilityRegistry,
    primary: ModelInferenceProviderRoleBindingResult,
    downstream_provider_id: str | None,
    execution_profile: str,
) -> ModelInferenceDownstreamBindingPlanResult:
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

    if downstream_provider_id is None:
        downstream = replace(
            downstream,
            binding_state="missing_explicit",
            reason=EXPLICIT_DOWNSTREAM_REQUIRED_REASON,
            selected_provider_id=None,
            selected_provider_plugin_id=None,
            selected_capability_name=None,
            selected_risk_class=None,
        )
        return plan_result(
            state="blocked",
            reason=EXPLICIT_DOWNSTREAM_REQUIRED_REASON,
            primary=primary,
            downstream=downstream,
            downstream_required=True,
            execution_profile=execution_profile,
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
                downstream_required=True,
                execution_profile=execution_profile,
            )
        return plan_result(
            state="ready",
            reason=READY_REASON,
            primary=primary,
            downstream=downstream,
            downstream_required=True,
            execution_profile=execution_profile,
        )

    return plan_result(
        state="blocked",
        reason=BLOCKED_REASON,
        primary=primary,
        downstream=downstream,
        downstream_required=True,
        execution_profile=execution_profile,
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
    downstream_required: bool,
    execution_profile: str | None,
) -> ModelInferenceDownstreamBindingPlanResult:
    bindings = (primary, downstream)
    binding_digest = None
    if state == "ready":
        binding_digest = model_inference_binding_digest(
            primary=primary,
            downstream=downstream if downstream_required else None,
            execution_profile=execution_profile,
        )
    return ModelInferenceDownstreamBindingPlanResult(
        state=state,
        reason=reason,
        downstream_required=downstream_required,
        execution_profile=execution_profile,
        binding_digest=binding_digest,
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


def selected_context_binding(
    binding: ModelInferenceProviderRoleBindingResult,
) -> ModelInferenceProviderBindingContextBinding | None:
    if binding.binding_state != CapabilityRoleBindingState.SELECTED.value:
        return None
    if (
        binding.selected_provider_id is None
        or binding.selected_provider_plugin_id is None
        or binding.selected_capability_name is None
        or binding.selected_risk_class is None
    ):
        return None
    return ModelInferenceProviderBindingContextBinding(
        role=binding.role,
        provider_id=binding.selected_provider_id,
        provider_plugin_id=binding.selected_provider_plugin_id,
        capability_name=binding.selected_capability_name,
        risk_class=binding.selected_risk_class,
    )


def downstream_not_required_result(
    *,
    active_capabilities: ActiveCapabilityRegistry,
    primary: ModelInferenceProviderRoleBindingResult,
    downstream_provider_id: str | None,
    binding_state: str,
    reason: str,
) -> ModelInferenceProviderRoleBindingResult:
    downstream_capabilities = downstream_active_capabilities(
        active_capabilities=active_capabilities,
        primary=primary,
        downstream_provider_id=downstream_provider_id,
    )
    providers = tuple(
        ModelInferenceProviderBindingProviderResult(
            provider_id=descriptor.provider_id,
            provider_plugin_id=descriptor.provider_plugin_id,
            capability_name=descriptor.capability_name,
            risk_class=descriptor.risk_class.value,
        )
        for descriptor in downstream_capabilities.descriptors_for(MODEL_INFER_CAPABILITY_NAME)
    )
    return ModelInferenceProviderRoleBindingResult(
        role=MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        required=False,
        requested_provider_id=downstream_provider_id,
        binding_state=binding_state,
        reason=reason,
        provider_count=len(providers),
        selected_provider_id=None,
        selected_provider_plugin_id=None,
        selected_capability_name=None,
        selected_risk_class=None,
        providers=providers,
    )


def downstream_requirements_by_provider(
    requirements: Iterable[ModelInferenceDownstreamProviderRequirementDescriptor],
) -> dict[str, ModelInferenceDownstreamProviderRequirementDescriptor]:
    requirements_by_provider = {}
    for requirement in requirements:
        if not isinstance(
            requirement,
            ModelInferenceDownstreamProviderRequirementDescriptor,
        ):
            raise CapabilityBindingValidationError(
                "downstream requirements must contain runtime-owned "
                "ModelInferenceDownstreamProviderRequirementDescriptor values."
            )
        provider_id = requirement.provider_id
        if provider_id in requirements_by_provider:
            raise CapabilityBindingValidationError(
                "downstream requirements must not contain duplicate primary providers."
            )
        requirements_by_provider[provider_id] = requirement
    return requirements_by_provider


def require_plan_binding_digest(plan: ModelInferenceDownstreamBindingPlanResult) -> str:
    if plan.binding_digest is None:
        raise CapabilityBindingValidationError("ready binding plan must have a digest.")
    return plan.binding_digest


def model_inference_binding_digest(
    *,
    primary: ModelInferenceProviderRoleBindingResult,
    downstream: ModelInferenceProviderRoleBindingResult | None,
    execution_profile: str | None,
) -> str:
    bindings = [binding_digest_data(primary)]
    if downstream is not None:
        bindings.append(binding_digest_data(downstream))
    return _model_inference_binding_digest_from_data(
        bindings=bindings,
        execution_profile=execution_profile,
    )


def model_inference_binding_context_digest(
    context: ModelInferenceProviderBindingContext,
) -> str:
    """Recompute one binding-context digest without trusting its claimed digest."""
    if not isinstance(context, ModelInferenceProviderBindingContext):
        raise CapabilityBindingValidationError(
            "context must be a ModelInferenceProviderBindingContext."
        )
    return _model_inference_binding_digest_from_data(
        bindings=[
            {
                "role": binding.role,
                "capability_name": binding.capability_name,
                "provider_id": binding.provider_id,
                "provider_plugin_id": binding.provider_plugin_id,
                "risk_class": binding.risk_class,
            }
            for binding in context.bindings
        ],
        execution_profile=context.execution_profile,
    )


def _model_inference_binding_digest_from_data(
    *,
    bindings: list[dict[str, str]],
    execution_profile: str | None,
) -> str:
    encoded = json.dumps(
        {
            "schema_version": 1,
            "execution_profile": execution_profile,
            "bindings": bindings,
        },
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def binding_digest_data(
    binding: ModelInferenceProviderRoleBindingResult,
) -> dict[str, str]:
    values = {
        "role": binding.role,
        "capability_name": binding.selected_capability_name,
        "provider_id": binding.selected_provider_id,
        "provider_plugin_id": binding.selected_provider_plugin_id,
        "risk_class": binding.selected_risk_class,
    }
    if any(value is None for value in values.values()):
        raise CapabilityBindingValidationError("selected binding identity is incomplete.")
    return {key: value for key, value in values.items() if value is not None}


def require_non_empty_binding_field(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise CapabilityBindingValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise CapabilityBindingValidationError(f"{field_name} must not be empty or padded.")
    return value
