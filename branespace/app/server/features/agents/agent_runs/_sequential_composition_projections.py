"""Pure projections used by the sequential HTTP composition endpoint."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from branespace.app.services.agents.runs.core import (
    AgentRunInspectionDispatchReason,
    AgentRunInspectionProfileKind,
    AgentRunInspectionResult,
    ProfileAwareAgentRunInspectionResult,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpOperationApprovalDecisionResult,
    SequentialHttpOperationApprovalQueryResult,
)
from branespace.app.services.agents.runs.sequential.inspection.option_values import (
    SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON,
    SequentialRunCompositionOptions,
    SequentialRunCompositionOptionsResult,
    SequentialRunCompositionOptionsState,
    SequentialRunMemoryScopeCandidate,
)
from branespace.surfaces.http.features.agents.agent_runs.sequential.contracts import (
    ProfileAwareAgentRunInspectionKind,
    ProfileAwareAgentRunInspectionProjection,
    SequentialComputerOperationApprovalDecisionProjection,
    SequentialComputerOperationApprovalDecisionState,
    SequentialComputerOperationApprovalQueryProjection,
    SequentialComputerOperationApprovalQueryState,
    SequentialRunChallengePreparationProjection,
    SequentialRunChallengePreparationState,
    SequentialRunCompositionOptionsProjection,
    SequentialRunComputerOptionProjection,
    SequentialRunMemoryBoundOptionProjection,
    SequentialRunModelOptionProjection,
    SequentialRunResponseConstructionChallengePreparationProjection,
    SequentialRunResponseConstructionChallengePreparationState,
)


def sequential_run_composition_options_projection_from_result(
    result: SequentialRunCompositionOptionsResult,
) -> SequentialRunCompositionOptionsProjection | None:
    if (
        type(result) is not SequentialRunCompositionOptionsResult
        or type(result.state) is not SequentialRunCompositionOptionsState
    ):
        raise TypeError("sequential agent Run composition options are unavailable.")
    if result.state is SequentialRunCompositionOptionsState.UNAVAILABLE:
        if (
            result.reason != SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON
            or result.options is not None
        ):
            raise TypeError("sequential agent Run composition options are unavailable.")
        return None
    if (
        result.state is not SequentialRunCompositionOptionsState.READY
        or result.reason is not None
        or type(result.options) is not SequentialRunCompositionOptions
    ):
        raise TypeError("sequential agent Run composition options are unavailable.")

    options = result.options
    try:
        exact_options = SequentialRunCompositionOptions(
            schema_id=object.__getattribute__(options, "schema_id"),
            schema_version=object.__getattribute__(options, "schema_version"),
            execution_profile=object.__getattribute__(options, "execution_profile"),
            host_generation_id=object.__getattribute__(options, "host_generation_id"),
            agent_provider_id=object.__getattribute__(options, "agent_provider_id"),
            model_options=object.__getattribute__(options, "model_options"),
            memory_disabled_available=object.__getattribute__(
                options,
                "memory_disabled_available",
            ),
            memory_bound_options=object.__getattribute__(options, "memory_bound_options"),
            computer_options=object.__getattribute__(options, "computer_options"),
        )
    except Exception:
        raise TypeError("sequential agent Run composition options are unavailable.") from None
    if exact_options != options:
        raise TypeError("sequential agent Run composition options are unavailable.")
    options = exact_options

    return SequentialRunCompositionOptionsProjection(
        execution_profile=options.execution_profile,
        host_generation_id=options.host_generation_id,
        agent_provider_id=options.agent_provider_id,
        model_options=tuple(
            SequentialRunModelOptionProjection(
                model_provider_id=item.model_provider_id,
                model_id=item.model_id,
                model_provider_class=item.model_provider_class,
                model_data_egress_class=item.model_data_egress_class,
                model_advice=item.model_advice.payload if item.model_advice is not None else None,
            )
            for item in options.model_options
        ),
        memory_disabled_available=options.memory_disabled_available,
        memory_bound_options=tuple(
            SequentialRunMemoryBoundOptionProjection(
                memory_recall_provider_id=item.memory_recall_provider_id,
                memory_observe_provider_id=item.memory_observe_provider_id,
                memory_plugin_id=item.memory_plugin_id,
                memory_scope_id=item.memory_scope_id,
            )
            for item in options.memory_bound_options
        ),
        computer_options=tuple(
            SequentialRunComputerOptionProjection(
                computer_selection_id=item.computer_selection_id.value,
                resource_reference=item.resource_reference,
                descriptor=item.descriptor,
            )
            for item in options.computer_options
        ),
    )


def _sequential_memory_scope_candidate_snapshot(
    value: object,
) -> tuple[SequentialRunMemoryScopeCandidate, ...]:
    """Validate the HTTP surface's optional one-candidate Memory probe."""

    if type(value) is not tuple or len(value) > 1:
        raise TypeError("sequential agent Run composition options are unavailable.")
    candidates: list[SequentialRunMemoryScopeCandidate] = []
    for raw in value:
        if type(raw) is not tuple or len(raw) != 3 or any(type(item) is not str for item in raw):
            raise TypeError("sequential agent Run composition options are unavailable.")
        candidates.append(
            SequentialRunMemoryScopeCandidate(
                memory_recall_provider_id=raw[0],
                memory_observe_provider_id=raw[1],
                memory_scope_id=raw[2],
            )
        )
    return tuple(candidates)


def profile_aware_agent_run_inspection_projection_from_result(
    result: ProfileAwareAgentRunInspectionResult,
) -> ProfileAwareAgentRunInspectionProjection:
    """Map one exact metadata-only dispatcher result without widening its wire shape."""

    if type(result) is not ProfileAwareAgentRunInspectionResult:
        raise TypeError("profile-aware agent Run inspection is unavailable.")
    kind = result.profile_kind
    if kind is AgentRunInspectionProfileKind.SEQUENTIAL:
        inspection = result.sequential_inspection
        if inspection is None:
            raise ValueError("sequential agent Run inspection is unavailable.")
        return ProfileAwareAgentRunInspectionProjection(
            profile_kind=ProfileAwareAgentRunInspectionKind.SEQUENTIAL,
            execution_profile=result.execution_profile,
            sequential_payload=MappingProxyType(dict(inspection.to_payload())),
            legacy_payload=None,
        )
    if kind is AgentRunInspectionProfileKind.LEGACY:
        inspection = result.legacy_inspection
        if type(inspection) is not AgentRunInspectionResult:
            raise ValueError("legacy agent Run inspection is unavailable.")
        payload = _legacy_inspection_payload(inspection)
        return ProfileAwareAgentRunInspectionProjection(
            profile_kind=ProfileAwareAgentRunInspectionKind.LEGACY,
            execution_profile=None,
            sequential_payload=None,
            legacy_payload=MappingProxyType(payload),
        )

    state = "invalid" if kind is AgentRunInspectionProfileKind.INVALID else "unavailable"
    if kind not in {
        AgentRunInspectionProfileKind.INVALID,
        AgentRunInspectionProfileKind.UNAVAILABLE,
    }:
        raise ValueError("profile-aware agent Run inspection is unavailable.")
    reason = _safe_dispatch_reason(result.reason_code, state=state)
    payload = {
        "app_home": str(result.app_home),
        "job_id": result.job_id,
        "inspection_state": state,
        "inspection_reason": reason,
        "agent_run_invocation_id": None,
        "run_id": None,
        "move_id": None,
        "child_model_invocation_id": None,
        "job_state": None,
        "run_state": None,
        "move_state": None,
        "relation_id": None,
        "outer_trace_event_id": None,
        "failure_closure_event_id": None,
        "errors": [reason],
    }
    return ProfileAwareAgentRunInspectionProjection(
        profile_kind=ProfileAwareAgentRunInspectionKind(kind.value),
        execution_profile=None,
        sequential_payload=None,
        legacy_payload=MappingProxyType(payload),
    )


def _legacy_inspection_payload(result: AgentRunInspectionResult) -> dict[str, Any]:
    return {
        "app_home": str(result.app_home),
        "job_id": result.job_id,
        "inspection_state": result.inspection_state,
        "inspection_reason": result.inspection_reason,
        "agent_run_invocation_id": result.agent_run_invocation_id,
        "run_id": result.run_id,
        "move_id": result.move_id,
        "child_model_invocation_id": result.child_model_invocation_id,
        "job_state": result.job_state,
        "run_state": result.run_state,
        "move_state": result.move_state,
        "relation_id": result.relation_id,
        "outer_trace_event_id": result.outer_trace_event_id,
        "failure_closure_event_id": result.failure_closure_event_id,
        "errors": list(result.errors),
    }


def _safe_dispatch_reason(
    value: AgentRunInspectionDispatchReason | None,
    *,
    state: str,
) -> str:
    allowed = {
        AgentRunInspectionDispatchReason.DATABASE_MISSING,
        AgentRunInspectionDispatchReason.DATABASE_UNAVAILABLE,
        AgentRunInspectionDispatchReason.DATABASE_INCOMPATIBLE,
        AgentRunInspectionDispatchReason.JOB_NOT_FOUND,
        AgentRunInspectionDispatchReason.PROFILE_INVALID,
    }
    if value in allowed:
        return value.value
    return "agent_run_profile_invalid" if state == "invalid" else "agent_run_facts_unavailable"


def _unavailable_preparation() -> SequentialRunChallengePreparationProjection:
    return SequentialRunChallengePreparationProjection(
        state=SequentialRunChallengePreparationState.UNAVAILABLE,
        prepare_result=None,
    )


def _unavailable_response_construction_preparation() -> (
    SequentialRunResponseConstructionChallengePreparationProjection
):
    return SequentialRunResponseConstructionChallengePreparationProjection(
        state=SequentialRunResponseConstructionChallengePreparationState.UNAVAILABLE,
        prepare_result=None,
    )


def _operation_query_projection_from_result(
    result: SequentialHttpOperationApprovalQueryResult,
) -> SequentialComputerOperationApprovalQueryProjection:
    if type(result) is not SequentialHttpOperationApprovalQueryResult:
        raise TypeError("computer-operation approval query is unavailable.")
    state = SequentialComputerOperationApprovalQueryState(result.state.value)
    if result.packet is None:
        return _operation_query_projection(state=state)
    return SequentialComputerOperationApprovalQueryProjection(
        state=state,
        approval_id=result.approval_id,
        packet_payload=result.packet.payload,
        computer_contract_id=result.packet.plan.contract_id,
        folder=result.folder,
        can_remember_for_request=result.can_remember_for_request,
    )


def _operation_query_projection(
    *,
    state: SequentialComputerOperationApprovalQueryState,
) -> SequentialComputerOperationApprovalQueryProjection:
    return SequentialComputerOperationApprovalQueryProjection(
        state=state,
        approval_id=None,
        packet_payload=None,
        computer_contract_id=None,
    )


def _operation_decision_projection_from_result(
    result: SequentialHttpOperationApprovalDecisionResult,
) -> SequentialComputerOperationApprovalDecisionProjection:
    if type(result) is not SequentialHttpOperationApprovalDecisionResult:
        raise TypeError("computer-operation approval decision is unavailable.")
    return SequentialComputerOperationApprovalDecisionProjection(
        approval_id=result.approval_id,
        state=SequentialComputerOperationApprovalDecisionState(result.state.value),
    )


def _operation_decision_unavailable(
    approval_id: str,
) -> SequentialComputerOperationApprovalDecisionProjection:
    return SequentialComputerOperationApprovalDecisionProjection(
        approval_id=approval_id,
        state=SequentialComputerOperationApprovalDecisionState.UNAVAILABLE,
    )


def _exact_mapping(
    value: Mapping[str, Any],
    *,
    fields: set[str],
) -> dict[str, Any]:
    if not isinstance(value, Mapping) or set(value) != fields:
        raise ValueError("sequential HTTP command shape is unavailable.")
    return {field: value[field] for field in fields}


__all__ = ()
