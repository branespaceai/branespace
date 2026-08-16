"""Content-free plan values for ADR-124 construction flows."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from branespace.kernel.domain.governance.permissions import RiskClass

from .primitives import (
    MAX_CONSTRUCTION_SOURCE_PORTS,
    MAX_CONSTRUCTION_STAGES,
    ConstructionAdapterIdentity,
    ConstructionAuthorityBinding,
    ConstructionContractIdentity,
    ConstructionFailurePolicy,
    ConstructionFlowValidationError,
    ConstructionHandlerShape,
    ConstructionInitiatorKind,
    ConstructionOperationId,
    ConstructionPlanReason,
    ConstructionPlanState,
    ConstructionProfileIdentity,
    Sha256Digest,
    require_exact_type,
    require_namespaced_id,
    require_opaque_id,
)


@dataclass(frozen=True, slots=True)
class ConstructionPortBinding:
    port_contract: ConstructionContractIdentity
    subject_contract: ConstructionContractIdentity
    transform_protocol: ConstructionContractIdentity
    sink_contract: ConstructionContractIdentity

    def __post_init__(self) -> None:
        _require_contract_fields(self)


@dataclass(frozen=True, slots=True)
class ConstructionSourceBinding:
    adapter: ConstructionAdapterIdentity
    source_contract: ConstructionContractIdentity
    subject_contract: ConstructionContractIdentity
    supported_port_contracts: tuple[ConstructionContractIdentity, ...]
    authority: ConstructionAuthorityBinding

    def __post_init__(self) -> None:
        require_exact_type("adapter", self.adapter, ConstructionAdapterIdentity)
        require_exact_type("source_contract", self.source_contract, ConstructionContractIdentity)
        require_exact_type(
            "subject_contract",
            self.subject_contract,
            ConstructionContractIdentity,
        )
        ports = _require_contract_tuple("supported_port_contracts", self.supported_port_contracts)
        if len(ports) > MAX_CONSTRUCTION_SOURCE_PORTS:
            raise ConstructionFlowValidationError(
                "supported_port_contracts exceeds the V1 source-port limit."
            )
        if len(ports) != len(set(ports)):
            raise ConstructionFlowValidationError(
                "supported_port_contracts must not contain duplicates."
            )
        object.__setattr__(self, "supported_port_contracts", ports)
        require_exact_type("authority", self.authority, ConstructionAuthorityBinding)


@dataclass(frozen=True, slots=True)
class ConstructionInitiatorBinding:
    kind: ConstructionInitiatorKind
    initiator_id: str
    initiator_revision: Sha256Digest
    authority: ConstructionAuthorityBinding

    def __post_init__(self) -> None:
        if type(self.kind) is not ConstructionInitiatorKind:
            raise ConstructionFlowValidationError("kind must be a ConstructionInitiatorKind.")
        object.__setattr__(
            self,
            "initiator_id",
            require_namespaced_id("initiator_id", self.initiator_id),
        )
        require_exact_type("initiator_revision", self.initiator_revision, Sha256Digest)
        require_exact_type("authority", self.authority, ConstructionAuthorityBinding)


@dataclass(frozen=True, slots=True)
class ConstructionOperatorRuntimeIdentity:
    """Exact selected provider and ADR-118 sidecar/package identity."""

    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: RiskClass
    activated_manifest_digest: Sha256Digest
    runtime_artifact_revision: Sha256Digest
    operator_contract: ConstructionContractIdentity
    transform_protocol: ConstructionContractIdentity
    input_subject_contract: ConstructionContractIdentity
    output_subject_contract: ConstructionContractIdentity
    handler_shape: ConstructionHandlerShape

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "provider_id",
            require_namespaced_id("provider_id", self.provider_id),
        )
        object.__setattr__(
            self,
            "provider_plugin_id",
            require_namespaced_id("provider_plugin_id", self.provider_plugin_id),
        )
        if self.provider_id == self.provider_plugin_id:
            raise ConstructionFlowValidationError(
                "provider_id must differ from provider_plugin_id."
            )
        object.__setattr__(
            self,
            "capability_name",
            require_namespaced_id("capability_name", self.capability_name),
        )
        if type(self.risk_class) is not RiskClass:
            raise ConstructionFlowValidationError("risk_class must be an exact RiskClass value.")
        require_exact_type(
            "activated_manifest_digest",
            self.activated_manifest_digest,
            Sha256Digest,
        )
        require_exact_type(
            "runtime_artifact_revision",
            self.runtime_artifact_revision,
            Sha256Digest,
        )
        for field_name in (
            "operator_contract",
            "transform_protocol",
            "input_subject_contract",
            "output_subject_contract",
        ):
            require_exact_type(
                field_name,
                object.__getattribute__(self, field_name),
                ConstructionContractIdentity,
            )
        if type(self.handler_shape) is not ConstructionHandlerShape:
            raise ConstructionFlowValidationError(
                "handler_shape must be an exact ConstructionHandlerShape value."
            )


@dataclass(frozen=True, slots=True)
class ConstructionStageSelection:
    ordinal: int
    stage_id: str
    operator: ConstructionOperatorRuntimeIdentity
    configuration_commitment: Sha256Digest
    reveal_authority: ConstructionAuthorityBinding

    def __post_init__(self) -> None:
        if type(self.ordinal) is not int or self.ordinal <= 0:
            raise ConstructionFlowValidationError("ordinal must be a positive integer.")
        object.__setattr__(self, "stage_id", require_opaque_id("stage_id", self.stage_id))
        require_exact_type("operator", self.operator, ConstructionOperatorRuntimeIdentity)
        require_exact_type(
            "configuration_commitment",
            self.configuration_commitment,
            Sha256Digest,
        )
        require_exact_type(
            "reveal_authority",
            self.reveal_authority,
            ConstructionAuthorityBinding,
        )


@dataclass(frozen=True, slots=True)
class ConstructionGateBinding:
    adapter: ConstructionAdapterIdentity
    gate_contract: ConstructionContractIdentity
    subject_contract: ConstructionContractIdentity
    authority: ConstructionAuthorityBinding

    def __post_init__(self) -> None:
        require_exact_type("adapter", self.adapter, ConstructionAdapterIdentity)
        require_exact_type("gate_contract", self.gate_contract, ConstructionContractIdentity)
        require_exact_type(
            "subject_contract",
            self.subject_contract,
            ConstructionContractIdentity,
        )
        require_exact_type("authority", self.authority, ConstructionAuthorityBinding)


@dataclass(frozen=True, slots=True)
class ConstructionSinkBinding:
    adapter: ConstructionAdapterIdentity
    sink_contract: ConstructionContractIdentity
    subject_contract: ConstructionContractIdentity
    destination_scope_commitment: Sha256Digest
    authority: ConstructionAuthorityBinding

    def __post_init__(self) -> None:
        require_exact_type("adapter", self.adapter, ConstructionAdapterIdentity)
        require_exact_type("sink_contract", self.sink_contract, ConstructionContractIdentity)
        require_exact_type(
            "subject_contract",
            self.subject_contract,
            ConstructionContractIdentity,
        )
        require_exact_type(
            "destination_scope_commitment",
            self.destination_scope_commitment,
            Sha256Digest,
        )
        require_exact_type("authority", self.authority, ConstructionAuthorityBinding)


@dataclass(frozen=True, slots=True)
class ConstructionPlanRequest:
    operation_id: ConstructionOperationId
    initiator: ConstructionInitiatorBinding
    profile: ConstructionProfileIdentity
    profile_port_contract: ConstructionContractIdentity
    source: ConstructionSourceBinding
    port: ConstructionPortBinding
    stages: tuple[ConstructionStageSelection, ...]
    gate: ConstructionGateBinding
    sink: ConstructionSinkBinding

    def __post_init__(self) -> None:
        require_exact_type("operation_id", self.operation_id, ConstructionOperationId)
        require_exact_type("initiator", self.initiator, ConstructionInitiatorBinding)
        require_exact_type("profile", self.profile, ConstructionProfileIdentity)
        require_exact_type(
            "profile_port_contract",
            self.profile_port_contract,
            ConstructionContractIdentity,
        )
        require_exact_type("source", self.source, ConstructionSourceBinding)
        require_exact_type("port", self.port, ConstructionPortBinding)
        if type(self.stages) is not tuple or any(
            type(stage) is not ConstructionStageSelection for stage in self.stages
        ):
            raise ConstructionFlowValidationError(
                "stages must be a tuple of exact ConstructionStageSelection values."
            )
        if len(self.stages) > MAX_CONSTRUCTION_STAGES:
            raise ConstructionFlowValidationError("stages exceeds the V1 plan limit.")
        require_exact_type("gate", self.gate, ConstructionGateBinding)
        require_exact_type("sink", self.sink, ConstructionSinkBinding)


@dataclass(frozen=True, slots=True, repr=False)
class SealedConstructionStage:
    selection: ConstructionStageSelection
    binding_commitment: Sha256Digest

    def __post_init__(self) -> None:
        require_exact_type("selection", self.selection, ConstructionStageSelection)
        require_exact_type("binding_commitment", self.binding_commitment, Sha256Digest)
        if self.binding_commitment != stage_binding_commitment(self.selection):
            raise ConstructionFlowValidationError("binding_commitment is not canonical.")

    def __repr__(self) -> str:
        return f"<sealed construction stage ordinal={self.selection.ordinal}>"


@dataclass(frozen=True, slots=True, repr=False)
class SealedConstructionPlan:
    operation_id: ConstructionOperationId
    initiator: ConstructionInitiatorBinding
    initiator_binding_commitment: Sha256Digest
    profile: ConstructionProfileIdentity
    source: ConstructionSourceBinding
    source_binding_commitment: Sha256Digest
    port: ConstructionPortBinding
    subject_contract: ConstructionContractIdentity
    stages: tuple[SealedConstructionStage, ...]
    gate: ConstructionGateBinding
    gate_binding_commitment: Sha256Digest
    sink: ConstructionSinkBinding
    sink_binding_commitment: Sha256Digest
    failure_policy: ConstructionFailurePolicy
    plan_commitment: Sha256Digest

    def __post_init__(self) -> None:
        require_exact_type("operation_id", self.operation_id, ConstructionOperationId)
        require_exact_type("initiator", self.initiator, ConstructionInitiatorBinding)
        require_exact_type(
            "initiator_binding_commitment",
            self.initiator_binding_commitment,
            Sha256Digest,
        )
        require_exact_type("profile", self.profile, ConstructionProfileIdentity)
        require_exact_type("source", self.source, ConstructionSourceBinding)
        require_exact_type(
            "source_binding_commitment",
            self.source_binding_commitment,
            Sha256Digest,
        )
        require_exact_type("port", self.port, ConstructionPortBinding)
        require_exact_type(
            "subject_contract",
            self.subject_contract,
            ConstructionContractIdentity,
        )
        if type(self.stages) is not tuple or any(
            type(stage) is not SealedConstructionStage for stage in self.stages
        ):
            raise ConstructionFlowValidationError(
                "stages must be a tuple of exact SealedConstructionStage values."
            )
        if len(self.stages) > MAX_CONSTRUCTION_STAGES:
            raise ConstructionFlowValidationError("stages exceeds the V1 plan limit.")
        require_exact_type("gate", self.gate, ConstructionGateBinding)
        require_exact_type(
            "gate_binding_commitment",
            self.gate_binding_commitment,
            Sha256Digest,
        )
        require_exact_type("sink", self.sink, ConstructionSinkBinding)
        require_exact_type(
            "sink_binding_commitment",
            self.sink_binding_commitment,
            Sha256Digest,
        )
        if self.failure_policy is not ConstructionFailurePolicy.WITHHOLD:
            raise ConstructionFlowValidationError("failure_policy must be withhold in V1.")
        require_exact_type("plan_commitment", self.plan_commitment, Sha256Digest)
        require_canonical_sealed_plan(self)

    def __repr__(self) -> str:
        return f"<sealed construction plan stages={len(self.stages)}>"


def require_canonical_sealed_plan(plan: SealedConstructionPlan) -> None:
    """Recompute every seal so mutated or forged values fail before execution."""

    require_exact_type("plan", plan, SealedConstructionPlan)
    for stage in plan.stages:
        if stage.binding_commitment != stage_binding_commitment(stage.selection):
            raise ConstructionFlowValidationError("stage binding_commitment is not canonical.")
    if plan.subject_contract != plan.port.subject_contract:
        raise ConstructionFlowValidationError(
            "subject_contract must equal the sealed port subject contract."
        )
    if plan.initiator_binding_commitment != initiator_binding_commitment(plan.initiator):
        raise ConstructionFlowValidationError("initiator_binding_commitment is not canonical.")
    if plan.source_binding_commitment != source_binding_commitment(plan.source):
        raise ConstructionFlowValidationError("source_binding_commitment is not canonical.")
    if plan.gate_binding_commitment != gate_binding_commitment(plan.gate):
        raise ConstructionFlowValidationError("gate_binding_commitment is not canonical.")
    if plan.sink_binding_commitment != sink_binding_commitment(plan.sink):
        raise ConstructionFlowValidationError("sink_binding_commitment is not canonical.")
    request = plan_request_from_sealed(plan)
    expected_plan_commitment = sealed_plan_commitment(
        request=request,
        source_commitment=plan.source_binding_commitment,
        stages=plan.stages,
        gate_commitment=plan.gate_binding_commitment,
        sink_commitment=plan.sink_binding_commitment,
    )
    if plan.plan_commitment != expected_plan_commitment:
        raise ConstructionFlowValidationError("plan_commitment is not canonical.")


@dataclass(frozen=True, slots=True)
class ConstructionPlanPreparation:
    state: ConstructionPlanState
    reason: ConstructionPlanReason
    plan: SealedConstructionPlan | None

    def __post_init__(self) -> None:
        if type(self.state) is not ConstructionPlanState:
            raise ConstructionFlowValidationError("state must be a ConstructionPlanState.")
        if type(self.reason) is not ConstructionPlanReason:
            raise ConstructionFlowValidationError("reason must be a ConstructionPlanReason.")
        if self.state is ConstructionPlanState.READY:
            if (
                self.reason is not ConstructionPlanReason.READY
                or type(self.plan) is not SealedConstructionPlan
            ):
                raise ConstructionFlowValidationError("ready preparation must carry a ready plan.")
        elif self.reason is ConstructionPlanReason.READY or self.plan is not None:
            raise ConstructionFlowValidationError("blocked preparation must not carry a plan.")


def source_binding_commitment(binding: ConstructionSourceBinding) -> Sha256Digest:
    require_exact_type("binding", binding, ConstructionSourceBinding)
    return _commit(
        "construction.source_binding",
        (
            *_adapter_fields(binding.adapter),
            *_contract_fields(binding.source_contract),
            *_contract_fields(binding.subject_contract),
            *(
                field
                for port in binding.supported_port_contracts
                for field in _contract_fields(port)
            ),
            *_authority_fields(binding.authority),
        ),
    )


def initiator_binding_commitment(binding: ConstructionInitiatorBinding) -> Sha256Digest:
    require_exact_type("binding", binding, ConstructionInitiatorBinding)
    return _commit(
        "construction.initiator_binding",
        (
            binding.kind.value,
            binding.initiator_id,
            binding.initiator_revision.value,
            *_authority_fields(binding.authority),
        ),
    )


def stage_binding_commitment(selection: ConstructionStageSelection) -> Sha256Digest:
    require_exact_type("selection", selection, ConstructionStageSelection)
    operator = selection.operator
    return _commit(
        "construction.stage_binding",
        (
            str(selection.ordinal),
            selection.stage_id,
            operator.provider_id,
            operator.provider_plugin_id,
            operator.capability_name,
            operator.risk_class.value,
            operator.activated_manifest_digest.value,
            operator.runtime_artifact_revision.value,
            *_contract_fields(operator.operator_contract),
            *_contract_fields(operator.transform_protocol),
            *_contract_fields(operator.input_subject_contract),
            *_contract_fields(operator.output_subject_contract),
            operator.handler_shape.value,
            selection.configuration_commitment.value,
            *_authority_fields(selection.reveal_authority),
        ),
    )


def gate_binding_commitment(binding: ConstructionGateBinding) -> Sha256Digest:
    require_exact_type("binding", binding, ConstructionGateBinding)
    return _commit(
        "construction.gate_binding",
        (
            *_adapter_fields(binding.adapter),
            *_contract_fields(binding.gate_contract),
            *_contract_fields(binding.subject_contract),
            *_authority_fields(binding.authority),
        ),
    )


def sink_binding_commitment(binding: ConstructionSinkBinding) -> Sha256Digest:
    require_exact_type("binding", binding, ConstructionSinkBinding)
    return _commit(
        "construction.sink_binding",
        (
            *_adapter_fields(binding.adapter),
            *_contract_fields(binding.sink_contract),
            *_contract_fields(binding.subject_contract),
            binding.destination_scope_commitment.value,
            *_authority_fields(binding.authority),
        ),
    )


def sealed_plan_commitment(
    *,
    request: ConstructionPlanRequest,
    source_commitment: Sha256Digest,
    stages: tuple[SealedConstructionStage, ...],
    gate_commitment: Sha256Digest,
    sink_commitment: Sha256Digest,
) -> Sha256Digest:
    require_exact_type("request", request, ConstructionPlanRequest)
    stage_fields = tuple(
        field
        for stage in stages
        for field in (str(stage.selection.ordinal), stage.binding_commitment.value)
    )
    return _commit(
        "construction.plan",
        (
            request.operation_id.value,
            initiator_binding_commitment(request.initiator).value,
            request.profile.profile_id,
            request.profile.profile_revision.value,
            *_contract_fields(request.port.port_contract),
            *_contract_fields(request.port.subject_contract),
            *_contract_fields(request.port.transform_protocol),
            *_contract_fields(request.port.sink_contract),
            source_commitment.value,
            *stage_fields,
            gate_commitment.value,
            sink_commitment.value,
            ConstructionFailurePolicy.WITHHOLD.value,
        ),
    )


def plan_request_from_sealed(plan: SealedConstructionPlan) -> ConstructionPlanRequest:
    require_exact_type("plan", plan, SealedConstructionPlan)
    return ConstructionPlanRequest(
        operation_id=plan.operation_id,
        initiator=plan.initiator,
        profile=plan.profile,
        profile_port_contract=plan.port.port_contract,
        source=plan.source,
        port=plan.port,
        stages=tuple(stage.selection for stage in plan.stages),
        gate=plan.gate,
        sink=plan.sink,
    )


def _require_contract_fields(value: ConstructionPortBinding) -> None:
    for field_name in (
        "port_contract",
        "subject_contract",
        "transform_protocol",
        "sink_contract",
    ):
        require_exact_type(
            field_name,
            object.__getattribute__(value, field_name),
            ConstructionContractIdentity,
        )


def _require_contract_tuple(
    field_name: str,
    values: tuple[ConstructionContractIdentity, ...],
) -> tuple[ConstructionContractIdentity, ...]:
    if type(values) is not tuple or any(
        type(value) is not ConstructionContractIdentity for value in values
    ):
        raise ConstructionFlowValidationError(
            f"{field_name} must be a tuple of exact ConstructionContractIdentity values."
        )
    return values


def _contract_fields(identity: ConstructionContractIdentity) -> tuple[str, ...]:
    return (
        identity.steward_id,
        identity.contract_id,
        identity.contract_digest.value,
    )


def _adapter_fields(identity: ConstructionAdapterIdentity) -> tuple[str, ...]:
    return (identity.adapter_id, identity.adapter_revision.value)


def _authority_fields(binding: ConstructionAuthorityBinding) -> tuple[str, ...]:
    return (*_contract_fields(binding.authority_contract), binding.scope_commitment.value)


def _commit(domain: str, fields: tuple[str, ...]) -> Sha256Digest:
    digest = hashlib.sha256()
    _update_field(digest, domain)
    for field in fields:
        _update_field(digest, field)
    return Sha256Digest("sha256:" + digest.hexdigest())


def _update_field(digest: object, value: str) -> None:
    encoded = value.encode("utf-8", errors="strict")
    digest.update(len(encoded).to_bytes(8, "big"))
    digest.update(encoded)
