"""Closed, content-free plan validation for ADR-124 construction flows."""

from __future__ import annotations

from branespace.kernel.domain.construction_flows.plans import (
    ConstructionPlanPreparation,
    ConstructionPlanRequest,
    SealedConstructionPlan,
    SealedConstructionStage,
    gate_binding_commitment,
    initiator_binding_commitment,
    plan_request_from_sealed,
    require_canonical_sealed_plan,
    sealed_plan_commitment,
    sink_binding_commitment,
    source_binding_commitment,
    stage_binding_commitment,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionFailurePolicy,
    ConstructionFlowValidationError,
    ConstructionHandlerShape,
    ConstructionPlanReason,
    ConstructionPlanState,
    require_exact_type,
)


class ConstructionPlanPolicy:
    """Validate and seal one exact V1 plan without discovery or runtime custody."""

    @staticmethod
    def prepare(request: ConstructionPlanRequest) -> ConstructionPlanPreparation:
        require_exact_type("request", request, ConstructionPlanRequest)
        reason = _blocked_reason(request)
        if reason is not None:
            return ConstructionPlanPreparation(
                state=ConstructionPlanState.BLOCKED,
                reason=reason,
                plan=None,
            )

        sealed_stages = tuple(
            SealedConstructionStage(
                selection=selection,
                binding_commitment=stage_binding_commitment(selection),
            )
            for selection in request.stages
        )
        source_commitment = source_binding_commitment(request.source)
        gate_commitment = gate_binding_commitment(request.gate)
        sink_commitment = sink_binding_commitment(request.sink)
        plan_commitment = sealed_plan_commitment(
            request=request,
            source_commitment=source_commitment,
            stages=sealed_stages,
            gate_commitment=gate_commitment,
            sink_commitment=sink_commitment,
        )
        plan = SealedConstructionPlan(
            operation_id=request.operation_id,
            initiator=request.initiator,
            initiator_binding_commitment=initiator_binding_commitment(request.initiator),
            profile=request.profile,
            source=request.source,
            source_binding_commitment=source_commitment,
            port=request.port,
            subject_contract=request.port.subject_contract,
            stages=sealed_stages,
            gate=request.gate,
            gate_binding_commitment=gate_commitment,
            sink=request.sink,
            sink_binding_commitment=sink_commitment,
            failure_policy=ConstructionFailurePolicy.WITHHOLD,
            plan_commitment=plan_commitment,
        )
        return ConstructionPlanPreparation(
            state=ConstructionPlanState.READY,
            reason=ConstructionPlanReason.READY,
            plan=plan,
        )

    @staticmethod
    def require_ready(plan: SealedConstructionPlan) -> None:
        """Reject a semantically incompatible sealed value before execution opens."""

        require_exact_type("plan", plan, SealedConstructionPlan)
        require_canonical_sealed_plan(plan)
        reason = _blocked_reason(plan_request_from_sealed(plan))
        if reason is not None:
            raise ConstructionFlowValidationError(
                f"sealed construction plan is not executable: {reason.value}."
            )


def _blocked_reason(request: ConstructionPlanRequest) -> ConstructionPlanReason | None:
    if request.profile_port_contract != request.port.port_contract:
        return ConstructionPlanReason.PROFILE_PORT_MISMATCH
    if request.source.subject_contract != request.port.subject_contract:
        return ConstructionPlanReason.SOURCE_SUBJECT_MISMATCH
    if request.port.sink_contract != request.sink.sink_contract:
        return ConstructionPlanReason.PORT_SINK_MISMATCH
    if request.stages and request.port.port_contract not in request.source.supported_port_contracts:
        return ConstructionPlanReason.SOURCE_PORT_CLOSED

    expected_ordinals = tuple(range(1, len(request.stages) + 1))
    actual_ordinals = tuple(stage.ordinal for stage in request.stages)
    if actual_ordinals != expected_ordinals:
        return ConstructionPlanReason.STAGE_ORDINAL_INVALID
    if len({stage.stage_id for stage in request.stages}) != len(request.stages):
        return ConstructionPlanReason.STAGE_ID_DUPLICATE

    for stage in request.stages:
        operator = stage.operator
        if (
            operator.transform_protocol != request.port.transform_protocol
            or operator.handler_shape
            not in {
                ConstructionHandlerShape.IMMUTABLE_SUBJECT_TRANSFORM_V1,
                ConstructionHandlerShape.FROZEN_MAPPING_TRANSFORM_V1,
            }
        ):
            return ConstructionPlanReason.OPERATOR_PROTOCOL_MISMATCH
        if (
            operator.input_subject_contract != request.port.subject_contract
            or operator.output_subject_contract != request.port.subject_contract
        ):
            return ConstructionPlanReason.OPERATOR_SUBJECT_MISMATCH

    if request.gate.subject_contract != request.port.subject_contract:
        return ConstructionPlanReason.GATE_SUBJECT_MISMATCH
    if request.sink.subject_contract != request.port.subject_contract:
        return ConstructionPlanReason.SINK_SUBJECT_MISMATCH
    return None
