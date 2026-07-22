from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from branespace.app.services.agent_runs.commands import (
    ADMISSION_DENIED_REASON,
    NOT_ROUTED_REASON,
    OUTCOME_UNKNOWN_REASON,
    read_agent_run_facts,
)
from branespace.app.services.agent_runs.dtos import (
    AgentRunInvocationResult,
    MemoryAwareAgentRunInvocationResult,
    MemoryAwareAgentRunLaneResult,
)
from branespace.app.services.agent_runs.lifecycle import (
    INITIALIZATION_UNAVAILABLE_REASON as LIFECYCLE_INITIALIZATION_UNAVAILABLE_REASON,
)
from branespace.app.services.agent_runs.memory_aware_commands import (
    _invoke_memory_aware_agent_run_from_local_http_with_id,
)
from branespace.app.services.agent_runs.memory_aware_dtos import (
    MemoryAwareAgentRunProfilePlan,
    MemoryAwareAgentRunProfileValidationError,
)
from branespace.app.services.command_idempotency import (
    complete_command_idempotency,
    fail_command_idempotency,
    reserve_command_idempotency,
)
from branespace.app.services.memory_operations.bindings import _profile_digest
from branespace.app.services.memory_operations.dtos import (
    MEMORY_SCOPE_PROFILE_SCHEMA_ID,
    validate_memory_operation_profile_id,
)
from branespace.app.services.plugin_runtime import MountedPluginRuntime
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agent_runs import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_INVOKE_COMMAND,
    AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
    AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
    AgentRunContractValidationError,
    AgentRunRequest,
    AgentRunResponse,
)
from branespace.kernel.domain.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyReservationResult,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    CommandIdempotencyValidationError,
    command_idempotency_request_digest,
    validate_digest,
)
from branespace.kernel.domain.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.memory_aware_agent_runs import (
    AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_CODES,
    AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
    AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
)
from branespace.kernel.domain.memory_operation_authority import (
    MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_OBSERVE_BINDING_SCHEMA_ID,
    MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_RECALL_BINDING_SCHEMA_ID,
)
from branespace.kernel.domain.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.model_inference_authority import (
    MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
)
from branespace.kernel.ports.secrets import SecretVault
from branespace.kernel.services.agent_runs import (
    AGENT_RUN_COMPLETED_REASON as DURABLE_AGENT_RUN_COMPLETED_REASON,
)
from branespace.kernel.services.agent_runs import (
    AgentRunFactValidationResult,
    AgentRunLifecycleIdentity,
    agent_run_terminal_readback_matches,
)

from .dtos import (
    LocalHttpMemoryAwareAgentRunLaneResult,
    LocalHttpMemoryAwareAgentRunResult,
)

IDEMPOTENCY_TTL = timedelta(hours=24)
MEMORY_AWARE_AGENT_RUN_FAILURE_CATEGORY = "agent_run"
IDEMPOTENCY_UNAVAILABLE_REASON = "Memory-aware agent run idempotency is unavailable."
IDEMPOTENCY_OUTCOME_UNKNOWN_REASON = "Memory-aware agent run idempotency outcome is unknown."
PAYLOAD_INVALID_REASON = "agent run request payload is invalid."
_KNOWN_INVOCATION_STATES = frozenset(
    (
        "succeeded",
        "command_denied",
        "payload_invalid",
        "unavailable",
        "not_routed",
        "handler_missing",
        "admission_denied",
        "failed",
        "outcome_unknown",
    )
)
_CLOSED_PRE_LIFECYCLE_STATES = frozenset(
    (
        "unavailable",
        "not_routed",
        "admission_denied",
    )
)
_AGENT_RUN_COMPLETED_REASON = "agent run completed."
_MEMORY_AWARE_COORDINATION_UNAVAILABLE_REASON = "Memory-aware agent coordination unavailable."
_UNAVAILABLE_INVOCATION_REASONS = frozenset(
    (
        _MEMORY_AWARE_COORDINATION_UNAVAILABLE_REASON,
        LIFECYCLE_INITIALIZATION_UNAVAILABLE_REASON,
    )
)


def utc_now() -> datetime:
    return datetime.now(UTC)


def invoke_memory_aware_agent_run_from_local_http(
    *,
    home: Path | None,
    authority_scope: str,
    idempotency_key: str,
    request_payload: Any,
    profile_plan: MemoryAwareAgentRunProfilePlan,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    mounted_runtime: MountedPluginRuntime,
    plugin_source_roots: Iterable[Path],
    vault: SecretVault | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> LocalHttpMemoryAwareAgentRunResult:
    """Reserve by selectors, then invoke one exact mounted Memory-aware profile.

    The request body is validated before reservation but is deliberately absent
    from the idempotency digest. A matching key and selector profile therefore
    suppresses every provider callback even when the submitted prompt changes.
    """

    app_home: Path | None = None
    try:
        app_home = resolve_home(home)
        request = AgentRunRequest.from_payload(request_payload)
        if type(profile_plan) is not MemoryAwareAgentRunProfilePlan:
            raise MemoryAwareAgentRunProfileValidationError
        profile_plan.__post_init__()
        if isinstance(plugin_source_roots, str | bytes | Path):
            raise TypeError
        source_roots = tuple(Path(root).expanduser() for root in plugin_source_roots)
        if not source_roots:
            raise ValueError
        scope = CommandIdempotencyScope(
            command_name=AGENT_RUN_INVOKE_COMMAND,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            authority_scope=authority_scope,
            capability_name=AGENT_RUN_CAPABILITY_NAME,
            requested_provider_id=None,
            profile_namespace=AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
        )
        request_digest = command_idempotency_request_digest(
            scope=scope,
            payload=idempotency_selector_payload(
                profile_plan=profile_plan,
                agent_provider_id=agent_provider_id,
                model_provider_id=model_provider_id,
                model_id=model_id,
            ),
        )
    except (
        AgentRunContractValidationError,
        CommandIdempotencyValidationError,
        MemoryAwareAgentRunProfileValidationError,
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
    ):
        return result_without_invocation(
            app_home=app_home,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            result_state="payload_invalid",
            result_reason=PAYLOAD_INVALID_REASON,
        )

    agent_run_invocation_id = str(uuid.uuid4())
    try:
        now, expires_at = idempotency_timestamps(clock)
        reservation = reserve_command_idempotency(
            home=app_home,
            scope=scope,
            idempotency_key=idempotency_key,
            request_digest=request_digest,
            selected_provider_id=None,
            invocation_id=agent_run_invocation_id,
            now=now,
            expires_at=expires_at,
        )
    except Exception:
        return result_without_invocation(
            app_home=app_home,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            result_state="unavailable",
            result_reason=IDEMPOTENCY_UNAVAILABLE_REASON,
        )

    if reservation.state is not CommandIdempotencyReservationState.RESERVED:
        return result_from_duplicate_or_conflict(
            app_home=app_home,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            reservation=reservation,
        )

    try:
        invocation = _invoke_memory_aware_agent_run_from_local_http_with_id(
            home=app_home,
            request_payload=request.payload,
            profile_plan=profile_plan,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            mounted_runtime=mounted_runtime,
            plugin_source_roots=source_roots,
            vault=vault,
            agent_run_invocation_id=agent_run_invocation_id,
        )
        invocation = require_invocation_matches_reservation(
            invocation,
            app_home=app_home,
            profile_plan=profile_plan,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            reserved_invocation_id=agent_run_invocation_id,
        )
    except Exception:
        return close_unexpected_host_failure(
            app_home=app_home,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            agent_run_invocation_id=agent_run_invocation_id,
            reservation=reservation,
        )

    if invocation.invocation_state == "outcome_unknown":
        return result_from_invocation(
            invocation,
            result_state="outcome_unknown",
            result_reason=invocation.invocation_reason,
            idempotency_state=reservation.state.value,
            idempotency_reason=reservation.reason,
            idempotency_record=reservation.record,
            reserved_invocation_id=agent_run_invocation_id,
            include_response=False,
        )

    try:
        final_record = finalize_idempotency(
            invocation=invocation,
            home=app_home,
            expected_reservation=reservation.record,
            scope=scope,
            idempotency_key=idempotency_key,
            reserved_invocation_id=agent_run_invocation_id,
            now=timestamp_string(clock()),
        )
    except Exception:
        return result_from_invocation(
            invocation,
            result_state="outcome_unknown",
            result_reason=IDEMPOTENCY_OUTCOME_UNKNOWN_REASON,
            idempotency_state=reservation.state.value,
            idempotency_reason=reservation.reason,
            idempotency_record=reservation.record,
            reserved_invocation_id=agent_run_invocation_id,
            include_response=False,
        )

    return result_from_invocation(
        invocation,
        result_state=("completed" if invocation.invocation_state == "succeeded" else "failed"),
        result_reason=invocation.invocation_reason,
        idempotency_state=reservation.state.value,
        idempotency_reason=reservation.reason,
        idempotency_record=final_record,
        reserved_invocation_id=agent_run_invocation_id,
    )


def idempotency_selector_payload(
    *,
    profile_plan: MemoryAwareAgentRunProfilePlan,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
) -> Mapping[str, Any]:
    return {
        "agent_provider_id": agent_provider_id,
        "model_provider_id": model_provider_id,
        "model_id": model_id,
        "memory_recall": [
            {
                "provider_id": selection.provider_id,
                "memory_scope_id": selection.memory_scope_id,
                "required": selection.required,
            }
            for selection in profile_plan.recall
        ],
        "memory_observe": [
            {
                "provider_id": selection.provider_id,
                "memory_scope_id": selection.memory_scope_id,
                "required": selection.required,
            }
            for selection in profile_plan.observe
        ],
    }


def require_invocation_matches_reservation(
    invocation: object,
    *,
    app_home: Path,
    profile_plan: MemoryAwareAgentRunProfilePlan,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    reserved_invocation_id: str,
) -> AgentRunInvocationResult:
    """Reject malformed host results before terminal idempotency is written."""

    if type(invocation) not in {AgentRunInvocationResult, MemoryAwareAgentRunInvocationResult}:
        raise TypeError
    if (
        invocation.app_home != app_home
        or invocation.command_name != AGENT_RUN_INVOKE_COMMAND
        or invocation.command_origin != LOCAL_HTTP_COMMAND_ORIGIN
        or invocation.command_allowed is not True
        or not _non_empty_text(invocation.command_reason)
        or invocation.initiator_kind != AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND
        or invocation.initiator_id != AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID
        or invocation.caller_plugin_id is not None
        or invocation.requested_agent_provider_id != agent_provider_id
        or invocation.requested_model_provider_id != model_provider_id
        or invocation.selected_model_id != model_id
        or invocation.invocation_state not in _KNOWN_INVOCATION_STATES
        or not _non_empty_text(invocation.invocation_reason)
        or (
            invocation.agent_run_invocation_id is not None
            and invocation.agent_run_invocation_id != reserved_invocation_id
        )
    ):
        raise TypeError
    for identifier in (
        invocation.agent_run_invocation_id,
        invocation.job_id,
        invocation.run_id,
        invocation.move_id,
        invocation.child_model_invocation_id,
        invocation.trace_event_id,
    ):
        if identifier is not None and not _is_canonical_uuid(identifier):
            raise TypeError
    if not _lifecycle_triplet_is_closed(invocation.job_id, invocation.run_id, invocation.move_id):
        raise TypeError
    _require_trace_pair(invocation)
    _require_state_specific_invocation_reason(invocation)
    if invocation.invocation_state == "succeeded":
        _require_success_response(invocation, reserved_invocation_id=reserved_invocation_id)
    elif invocation.response_envelope is not None:
        raise TypeError
    if type(invocation) is MemoryAwareAgentRunInvocationResult:
        if invocation.agent_run_invocation_id != reserved_invocation_id:
            raise TypeError
        _require_memory_aware_result_metadata(invocation, profile_plan=profile_plan)
    else:
        if invocation.invocation_state == "succeeded" or any(
            value is not None
            for value in (
                invocation.job_id,
                invocation.run_id,
                invocation.move_id,
                invocation.child_model_invocation_id,
                invocation.trace_event_id,
                invocation.trace_event_sequence,
            )
        ):
            raise TypeError
    proven_child_id = _require_durable_invocation_provenance(
        invocation,
        app_home=app_home,
    )
    if (
        invocation.invocation_state != "succeeded"
        and invocation.child_model_invocation_id != proven_child_id
    ):
        return replace(invocation, child_model_invocation_id=proven_child_id)
    return invocation


def _require_success_response(
    invocation: AgentRunInvocationResult,
    *,
    reserved_invocation_id: str,
) -> None:
    response = invocation.response_envelope
    if (
        type(response) is not AgentRunResponse
        or invocation.agent_run_invocation_id != reserved_invocation_id
        or not _non_empty_text(invocation.job_id)
        or not _non_empty_text(invocation.run_id)
        or not _non_empty_text(invocation.move_id)
        or not _non_empty_text(invocation.child_model_invocation_id)
        or not _non_empty_text(invocation.trace_event_id)
        or type(invocation.trace_event_sequence) is not int
        or invocation.trace_event_sequence < 1
        or response.payload["job_id"] != invocation.job_id
        or response.payload["run_id"] != invocation.run_id
        or response.payload["move_id"] != invocation.move_id
    ):
        raise TypeError


def _lifecycle_triplet_is_closed(
    job_id: str | None,
    run_id: str | None,
    move_id: str | None,
) -> bool:
    present = (job_id is not None, run_id is not None, move_id is not None)
    return all(present) or not any(present)


def _require_durable_invocation_provenance(
    invocation: AgentRunInvocationResult,
    *,
    app_home: Path,
) -> str | None:
    if invocation.job_id is None:
        if any(
            value is not None
            for value in (
                invocation.child_model_invocation_id,
                invocation.trace_event_id,
                invocation.trace_event_sequence,
            )
        ):
            raise TypeError
        if invocation.invocation_state not in _CLOSED_PRE_LIFECYCLE_STATES | {"outcome_unknown"}:
            raise TypeError
        return None
    if invocation.invocation_state not in {"succeeded", "failed", "outcome_unknown"}:
        raise TypeError
    facts = read_agent_run_facts(app_home=app_home, job_id=invocation.job_id)
    identity = AgentRunLifecycleIdentity(
        agent_run_invocation_id=invocation.agent_run_invocation_id,
        job_id=invocation.job_id,
        run_id=invocation.run_id,
        move_id=invocation.move_id,
    )
    if (
        type(facts) is not AgentRunFactValidationResult
        or not facts.is_valid
        or facts.job is None
        or facts.run is None
        or facts.move is None
        or facts.job.id != invocation.job_id
        or facts.run.id != invocation.run_id
        or facts.move.id != invocation.move_id
        or facts.agent_run_invocation_id != invocation.agent_run_invocation_id
    ):
        raise TypeError
    if type(invocation) is MemoryAwareAgentRunInvocationResult:
        _require_durable_memory_metadata(invocation, facts=facts)
    if invocation.invocation_state in {"succeeded", "failed"} and not (
        agent_run_terminal_readback_matches(
            facts,
            identity=identity,
            expected_state=(
                "completed" if invocation.invocation_state == "succeeded" else "failed"
            ),
            expected_failure_reason=(
                None if invocation.invocation_state == "succeeded" else invocation.invocation_reason
            ),
        )
    ):
        raise TypeError
    if (
        invocation.invocation_state == "succeeded"
        and facts.reason_code != DURABLE_AGENT_RUN_COMPLETED_REASON
    ):
        raise TypeError
    if (
        invocation.invocation_state == "succeeded"
        and facts.child_model_invocation_id != invocation.child_model_invocation_id
    ) or (
        invocation.invocation_state != "succeeded"
        and facts.child_model_invocation_id is not None
        and invocation.child_model_invocation_id is not None
        and facts.child_model_invocation_id != invocation.child_model_invocation_id
    ):
        raise TypeError
    proven_child_id = (
        invocation.child_model_invocation_id
        if invocation.child_model_invocation_id == facts.child_model_invocation_id
        else None
    )
    trace = facts.outer_trace_event
    if invocation.invocation_state in {"succeeded", "failed"} and (
        (trace is None) != (invocation.trace_event_id is None)
    ):
        raise TypeError
    if invocation.trace_event_id is not None and (
        trace is None
        or trace.id != invocation.trace_event_id
        or trace.sequence != invocation.trace_event_sequence
    ):
        raise TypeError
    return proven_child_id


def _require_state_specific_invocation_reason(invocation: AgentRunInvocationResult) -> None:
    reason = invocation.invocation_reason
    expected: frozenset[str]
    if invocation.invocation_state == "succeeded":
        expected = frozenset((_AGENT_RUN_COMPLETED_REASON,))
    elif invocation.invocation_state == "failed":
        expected = AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_CODES
    elif invocation.invocation_state == "admission_denied":
        expected = frozenset((ADMISSION_DENIED_REASON,))
    elif invocation.invocation_state == "not_routed":
        expected = frozenset((NOT_ROUTED_REASON,))
    elif invocation.invocation_state == "unavailable":
        expected = _UNAVAILABLE_INVOCATION_REASONS
    elif invocation.invocation_state == "outcome_unknown":
        expected = frozenset((OUTCOME_UNKNOWN_REASON,))
    else:
        raise TypeError
    if reason not in expected:
        raise TypeError


def _require_durable_memory_metadata(
    invocation: MemoryAwareAgentRunInvocationResult,
    *,
    facts: AgentRunFactValidationResult,
) -> None:
    assert facts.job is not None
    assert facts.move is not None
    job = facts.job.payload
    move = facts.move.payload
    if (
        job.get("agent_provider_id") != invocation.requested_agent_provider_id
        or job.get("agent_provider_plugin_id") != invocation.agent_provider_plugin_id
        or job.get("execution_profile") != invocation.execution_profile
        or job.get("binding_digest") != invocation.binding_digest
        or job.get("agent_authority_scope_schema_id") != invocation.authority_scope_schema_id
        or job.get("agent_authority_scope_digest") != invocation.authority_scope_digest
        or move.get("agent_provider_id") != invocation.requested_agent_provider_id
        or move.get("agent_provider_plugin_id") != invocation.agent_provider_plugin_id
        or move.get("model_provider_id") != invocation.requested_model_provider_id
        or move.get("model_provider_plugin_id") != invocation.model_provider_plugin_id
        or move.get("selected_model_id") != invocation.selected_model_id
        or move.get("execution_profile") != invocation.execution_profile
        or move.get("binding_digest") != invocation.binding_digest
        or move.get("model_authority_scope_schema_id") != invocation.model_authority_scope_schema_id
        or move.get("model_authority_scope_digest") != invocation.model_authority_scope_digest
    ):
        raise TypeError
    _require_durable_memory_lanes(
        job.get("memory_recall_providers"),
        invocation.memory_recall_lanes,
    )
    _require_durable_memory_lanes(
        job.get("memory_observe_providers"),
        invocation.memory_observe_lanes,
    )


def _require_durable_memory_lanes(
    durable_slots: object,
    lanes: tuple[MemoryAwareAgentRunLaneResult, ...],
) -> None:
    if (
        not isinstance(durable_slots, Sequence)
        or isinstance(durable_slots, str | bytes | bytearray)
        or len(durable_slots) != len(lanes)
    ):
        raise TypeError
    for slot, lane in zip(durable_slots, lanes, strict=True):
        if not isinstance(slot, Mapping) or any(
            slot.get(field_name) != getattr(lane, field_name)
            for field_name in (
                "provider_id",
                "provider_plugin_id",
                "participant_ordinal",
                "participant_required",
                "binding_digest",
                "authority_scope_schema_id",
                "authority_scope_digest",
            )
        ):
            raise TypeError


def _require_memory_aware_result_metadata(
    invocation: MemoryAwareAgentRunInvocationResult,
    *,
    profile_plan: MemoryAwareAgentRunProfilePlan,
) -> None:
    if (
        invocation.execution_profile != AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE
        or invocation.binding_schema_id != AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_ID
        or invocation.authority_scope_schema_id != AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID
        or invocation.model_authority_scope_schema_id != MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID
    ):
        raise TypeError
    validate_memory_operation_profile_id(
        "agent_provider_plugin_id",
        invocation.agent_provider_plugin_id,
    )
    validate_memory_operation_profile_id(
        "model_provider_plugin_id",
        invocation.model_provider_plugin_id,
    )
    for digest in (
        invocation.binding_digest,
        invocation.authority_scope_digest,
        invocation.model_authority_scope_digest,
        invocation.runtime_requirement_digest,
    ):
        validate_digest(digest)
    _require_memory_lanes(
        invocation.memory_recall_lanes,
        selections=profile_plan.recall,
        role=AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
        capability_name=MEMORY_RECALL_CAPABILITY_NAME,
        binding_schema_id=MEMORY_RECALL_BINDING_SCHEMA_ID,
        authority_scope_schema_id=MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    _require_memory_lanes(
        invocation.memory_observe_lanes,
        selections=profile_plan.observe,
        role=AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
        capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
        binding_schema_id=MEMORY_OBSERVE_BINDING_SCHEMA_ID,
        authority_scope_schema_id=MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID,
    )


def _require_memory_lanes(
    lanes: object,
    *,
    selections: tuple[object, ...],
    role: str,
    capability_name: str,
    binding_schema_id: str,
    authority_scope_schema_id: str,
) -> None:
    if type(lanes) is not tuple or len(lanes) != len(selections):
        raise TypeError
    for ordinal, (lane, selection) in enumerate(zip(lanes, selections, strict=True)):
        expected_scope_digest = _profile_digest(
            schema_id=MEMORY_SCOPE_PROFILE_SCHEMA_ID,
            identity_field="memory_scope_id",
            identity=selection.memory_scope_id,
        )
        if (
            type(lane) is not MemoryAwareAgentRunLaneResult
            or lane.role != role
            or lane.capability_name != capability_name
            or lane.provider_id != selection.provider_id
            or type(lane.participant_ordinal) is not int
            or lane.participant_ordinal != ordinal
            or lane.participant_required is not selection.required
            or lane.memory_scope_digest != expected_scope_digest
            or lane.binding_schema_id != binding_schema_id
            or lane.authority_scope_schema_id != authority_scope_schema_id
        ):
            raise TypeError
        validate_memory_operation_profile_id(
            "provider_plugin_id",
            lane.provider_plugin_id,
        )
        validate_digest(lane.binding_digest)
        validate_digest(lane.authority_scope_digest)


def _require_trace_pair(invocation: AgentRunInvocationResult) -> None:
    if (invocation.trace_event_id is None) != (invocation.trace_event_sequence is None):
        raise TypeError
    if invocation.trace_event_id is not None and (
        not _is_canonical_uuid(invocation.trace_event_id)
        or type(invocation.trace_event_sequence) is not int
        or invocation.trace_event_sequence < 1
    ):
        raise TypeError


def _non_empty_text(value: object) -> bool:
    return type(value) is str and bool(value) and value == value.strip()


def _is_canonical_uuid(value: object) -> bool:
    if type(value) is not str:
        return False
    try:
        return str(uuid.UUID(value)) == value
    except ValueError, AttributeError:
        return False


def idempotency_timestamps(clock: Callable[[], datetime]) -> tuple[str, str]:
    now = clock()
    return timestamp_string(now), timestamp_string(now + IDEMPOTENCY_TTL)


def timestamp_string(value: datetime) -> str:
    normalized = value.astimezone(UTC).replace(microsecond=0)
    return normalized.isoformat().replace("+00:00", "Z")


def finalize_idempotency(
    *,
    invocation: AgentRunInvocationResult,
    home: Path,
    expected_reservation: CommandIdempotencyRecord,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
    reserved_invocation_id: str,
    now: str,
) -> CommandIdempotencyRecord:
    arguments = {
        "home": home,
        "expected_reservation": expected_reservation,
        "scope": scope,
        "idempotency_key": idempotency_key,
        "selected_provider_id": None,
        "invocation_id": reserved_invocation_id,
        "trace_event_id": invocation.trace_event_id,
        "trace_event_sequence": invocation.trace_event_sequence,
        "now": now,
    }
    if invocation.invocation_state == "succeeded":
        return complete_command_idempotency(**arguments)
    return fail_command_idempotency(
        **arguments,
        failure_category=MEMORY_AWARE_AGENT_RUN_FAILURE_CATEGORY,
        failure_reason=invocation.invocation_state,
    )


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
