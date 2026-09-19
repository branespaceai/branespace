from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from branespace.app.services.agents.runs.core.dtos import (
    AgentRunInvocationResult,
    MemoryAwareAgentRunInvocationResult,
    MemoryAwareAgentRunLaneResult,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunResponse
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_INVOKE_COMMAND,
    AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
    AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyReservationResult,
    CommandIdempotencyReservationState,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN

from .dtos import (
    LocalHttpMemoryAwareAgentRunLaneResult,
    LocalHttpMemoryAwareAgentRunResult,
)

IDEMPOTENCY_OUTCOME_UNKNOWN_REASON = "Memory-aware agent run idempotency outcome is unknown."


def close_unexpected_host_failure(
    *,
    app_home: Path,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    agent_run_invocation_id: str,
    reservation: CommandIdempotencyReservationResult,
) -> LocalHttpMemoryAwareAgentRunResult:
    result = result_without_invocation(
        app_home=app_home,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        result_state="outcome_unknown",
        result_reason=IDEMPOTENCY_OUTCOME_UNKNOWN_REASON,
    )
    return replace(
        result,
        idempotency_state=reservation.state.value,
        idempotency_reason=reservation.reason,
        idempotency_record_state=(
            reservation.record.state.value if reservation.record is not None else None
        ),
        idempotency_failure_category=(
            reservation.record.failure_category if reservation.record is not None else None
        ),
        idempotency_failure_reason=(
            reservation.record.failure_reason if reservation.record is not None else None
        ),
        invocation_state="outcome_unknown",
        invocation_reason=IDEMPOTENCY_OUTCOME_UNKNOWN_REASON,
        agent_run_invocation_id=agent_run_invocation_id,
    )


def result_from_invocation(
    invocation: AgentRunInvocationResult,
    *,
    result_state: str,
    result_reason: str,
    idempotency_state: str | None,
    idempotency_reason: str | None,
    idempotency_record: CommandIdempotencyRecord | None,
    reserved_invocation_id: str,
    include_response: bool = True,
) -> LocalHttpMemoryAwareAgentRunResult:
    response = invocation.response_envelope
    response_payload = (
        response.payload
        if (
            include_response
            and invocation.invocation_state == "succeeded"
            and isinstance(response, AgentRunResponse)
        )
        else None
    )
    memory_aware = invocation if type(invocation) is MemoryAwareAgentRunInvocationResult else None
    return LocalHttpMemoryAwareAgentRunResult(
        command_name=invocation.command_name,
        command_origin=invocation.command_origin,
        initiator_kind=invocation.initiator_kind,
        initiator_id=invocation.initiator_id,
        capability_name=AGENT_RUN_CAPABILITY_NAME,
        requested_agent_provider_id=invocation.requested_agent_provider_id,
        requested_model_provider_id=invocation.requested_model_provider_id,
        selected_model_id=invocation.selected_model_id,
        result_state=result_state,
        result_reason=result_reason,
        idempotency_state=idempotency_state,
        idempotency_reason=idempotency_reason,
        idempotency_record_state=(
            idempotency_record.state.value if idempotency_record is not None else None
        ),
        idempotency_failure_category=(
            idempotency_record.failure_category if idempotency_record is not None else None
        ),
        idempotency_failure_reason=(
            idempotency_record.failure_reason if idempotency_record is not None else None
        ),
        invocation_state=invocation.invocation_state,
        invocation_reason=invocation.invocation_reason,
        agent_run_invocation_id=reserved_invocation_id,
        job_id=invocation.job_id,
        run_id=invocation.run_id,
        move_id=invocation.move_id,
        child_model_invocation_id=invocation.child_model_invocation_id,
        response_payload=response_payload,
        trace_event_id=invocation.trace_event_id,
        trace_event_sequence=invocation.trace_event_sequence,
        execution_profile=(None if memory_aware is None else memory_aware.execution_profile),
        agent_provider_plugin_id=(
            None if memory_aware is None else memory_aware.agent_provider_plugin_id
        ),
        model_provider_plugin_id=(
            None if memory_aware is None else memory_aware.model_provider_plugin_id
        ),
        binding_schema_id=None if memory_aware is None else memory_aware.binding_schema_id,
        binding_digest=None if memory_aware is None else memory_aware.binding_digest,
        authority_scope_schema_id=(
            None if memory_aware is None else memory_aware.authority_scope_schema_id
        ),
        authority_scope_digest=(
            None if memory_aware is None else memory_aware.authority_scope_digest
        ),
        model_authority_scope_schema_id=(
            None if memory_aware is None else memory_aware.model_authority_scope_schema_id
        ),
        model_authority_scope_digest=(
            None if memory_aware is None else memory_aware.model_authority_scope_digest
        ),
        runtime_requirement_digest=(
            None if memory_aware is None else memory_aware.runtime_requirement_digest
        ),
        memory_recall_lanes=(
            None
            if memory_aware is None
            else tuple(local_http_lane_result(lane) for lane in memory_aware.memory_recall_lanes)
        ),
        memory_observe_lanes=(
            None
            if memory_aware is None
            else tuple(local_http_lane_result(lane) for lane in memory_aware.memory_observe_lanes)
        ),
    )


def local_http_lane_result(
    lane: MemoryAwareAgentRunLaneResult,
) -> LocalHttpMemoryAwareAgentRunLaneResult:
    return LocalHttpMemoryAwareAgentRunLaneResult(
        role=lane.role,
        capability_name=lane.capability_name,
        provider_id=lane.provider_id,
        provider_plugin_id=lane.provider_plugin_id,
        participant_ordinal=lane.participant_ordinal,
        participant_required=lane.participant_required,
        memory_scope_digest=lane.memory_scope_digest,
        binding_schema_id=lane.binding_schema_id,
        binding_digest=lane.binding_digest,
        authority_scope_schema_id=lane.authority_scope_schema_id,
        authority_scope_digest=lane.authority_scope_digest,
    )


def result_without_invocation(
    *,
    app_home: Path | None,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    result_state: str,
    result_reason: str,
) -> LocalHttpMemoryAwareAgentRunResult:
    return LocalHttpMemoryAwareAgentRunResult(
        command_name=AGENT_RUN_INVOKE_COMMAND,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        initiator_kind=AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
        initiator_id=AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
        capability_name=AGENT_RUN_CAPABILITY_NAME,
        requested_agent_provider_id=agent_provider_id,
        requested_model_provider_id=model_provider_id,
        selected_model_id=model_id,
        result_state=result_state,
        result_reason=result_reason,
        idempotency_state=None,
        idempotency_reason=None,
        idempotency_record_state=None,
        idempotency_failure_category=None,
        idempotency_failure_reason=None,
        invocation_state=None,
        invocation_reason=None,
        agent_run_invocation_id=None,
        job_id=None,
        run_id=None,
        move_id=None,
        child_model_invocation_id=None,
        response_payload=None,
        trace_event_id=None,
        trace_event_sequence=None,
        execution_profile=None,
        agent_provider_plugin_id=None,
        model_provider_plugin_id=None,
        binding_schema_id=None,
        binding_digest=None,
        authority_scope_schema_id=None,
        authority_scope_digest=None,
        model_authority_scope_schema_id=None,
        model_authority_scope_digest=None,
        runtime_requirement_digest=None,
        memory_recall_lanes=None,
        memory_observe_lanes=None,
    )


def result_from_duplicate_or_conflict(
    *,
    app_home: Path,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    reservation: CommandIdempotencyReservationResult,
) -> LocalHttpMemoryAwareAgentRunResult:
    record = reservation.record
    result = result_without_invocation(
        app_home=app_home,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        result_state=(
            "idempotency_conflict"
            if reservation.state is CommandIdempotencyReservationState.CONFLICT
            else reservation.state.value
        ),
        result_reason=reservation.reason,
    )
    replay_identifiers = reservation.state is not CommandIdempotencyReservationState.CONFLICT
    return replace(
        result,
        idempotency_state=reservation.state.value,
        idempotency_reason=reservation.reason,
        idempotency_record_state=record.state.value if record is not None else None,
        idempotency_failure_category=(record.failure_category if record is not None else None),
        idempotency_failure_reason=record.failure_reason if record is not None else None,
        agent_run_invocation_id=(
            record.invocation_id if replay_identifiers and record is not None else None
        ),
        trace_event_id=(
            record.trace_event_id if replay_identifiers and record is not None else None
        ),
        trace_event_sequence=(
            record.trace_event_sequence if replay_identifiers and record is not None else None
        ),
    )
