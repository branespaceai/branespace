from __future__ import annotations

from typing import Annotated, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_CODES,
    AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
    AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunResponse
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_INVOKE_COMMAND,
    AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
    AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
)
from branespace.kernel.domain.extensions.plugins import validate_identifier
from branespace.kernel.domain.governance.command_idempotency import validate_digest
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.memory.memory_operation_authority import (
    MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_OBSERVE_BINDING_SCHEMA_ID,
    MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_RECALL_BINDING_SCHEMA_ID,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_inference_authority import (
    MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
)
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agents.agent_runs.model_profiles.contracts import (
    AgentRunCommandAdmissionPaused,
    MemoryAwareAgentRunCommand,
    MemoryAwareAgentRunCommandProjection,
    MemoryAwareAgentRunLaneProjection,
    MemoryAwareAgentRunSelection,
)
from branespace.surfaces.http.features.agents.agent_runs.model_profiles.schemas import (
    MemoryAwareAgentRunCommandRequest,
    MemoryAwareAgentRunCommandResponse,
)
from branespace.surfaces.http.transport.idempotency import require_idempotency_key
from branespace.surfaces.http.transport.request_validation import (
    parse_json_body,
    require_unpadded_request_string,
    sanitized_validation_errors,
)

router = APIRouter(prefix="/api/v1/agent-runs", tags=["agent-runs"])

NO_STORE_HEADERS = {"Cache-Control": "no-store"}

_RESULT_STATES = frozenset(
    (
        "completed",
        "failed",
        "payload_invalid",
        "unavailable",
        "outcome_unknown",
        "duplicate_in_progress",
        "duplicate_completed",
        "duplicate_failed",
        "idempotency_conflict",
    )
)
_NO_INVOCATION_RESULT_STATES = frozenset(
    (
        "payload_invalid",
        "unavailable",
        "duplicate_in_progress",
        "duplicate_completed",
        "duplicate_failed",
        "idempotency_conflict",
    )
)
_INVOCATION_STATES = frozenset(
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
_INVOCATION_REASON_FALLBACKS = {
    "succeeded": "agent run completed.",
    "command_denied": "agent run command denied.",
    "payload_invalid": "agent run request payload is invalid.",
    "unavailable": "agent run is unavailable.",
    "not_routed": "agent run binding is unavailable.",
    "handler_missing": "agent run handler is unavailable.",
    "admission_denied": "exact agent run authority is required.",
    "failed": "agent run failed.",
    "outcome_unknown": "agent run durable outcome is unknown.",
}
_SAFE_INVOCATION_REASONS_BY_STATE = {
    "succeeded": frozenset(("agent run completed.",)),
    "command_denied": frozenset(("agent run command denied.",)),
    "payload_invalid": frozenset(("agent run request payload is invalid.",)),
    "unavailable": frozenset(
        (
            "Memory-aware agent coordination unavailable.",
            "agent lifecycle initialization unavailable.",
        )
    ),
    "not_routed": frozenset(("agent run binding is unavailable.",)),
    "handler_missing": frozenset(("agent run handler is unavailable.",)),
    "admission_denied": frozenset(("exact agent run authority is required.",)),
    "failed": AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_CODES,
    "outcome_unknown": frozenset(("agent run durable outcome is unknown.",)),
}
_IDEMPOTENCY_REASON_BY_STATE = {
    "reserved": "idempotency key reserved.",
    "duplicate_in_progress": "idempotency key already has matching request.",
    "duplicate_completed": "idempotency key already has matching request.",
    "duplicate_failed": "idempotency key already has matching request.",
    "conflict": "idempotency key reused for different request.",
}
_RESULT_IDEMPOTENCY_STATES = {
    "completed": "reserved",
    "failed": "reserved",
    "outcome_unknown": "reserved",
    "duplicate_in_progress": "duplicate_in_progress",
    "duplicate_completed": "duplicate_completed",
    "duplicate_failed": "duplicate_failed",
    "idempotency_conflict": "conflict",
    "payload_invalid": None,
    "unavailable": None,
}
_IDEMPOTENCY_RECORD_STATE_BY_RESULT = {
    "completed": "completed",
    "failed": "failed",
    "outcome_unknown": "in_progress",
    "duplicate_in_progress": "in_progress",
    "duplicate_completed": "completed",
    "duplicate_failed": "failed",
}
_TERMINAL_FAILURE_STATES = frozenset(
    (
        "unavailable",
        "not_routed",
        "admission_denied",
        "failed",
    )
)


@router.post("/memory-aware", response_model=MemoryAwareAgentRunCommandResponse)
async def post_memory_aware_agent_run(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    exact_idempotency_key = require_memory_aware_idempotency_key(idempotency_key)
    body = await parse_json_body(request, headers=NO_STORE_HEADERS)
    invocation_request = validate_memory_aware_agent_run_request(body)
    command = require_command(services)

    agent_provider_id = require_unpadded_request_string(
        "agent_provider_id",
        invocation_request.agent_provider_id,
        headers=NO_STORE_HEADERS,
    )
    model_provider_id = require_unpadded_request_string(
        "model_provider_id",
        invocation_request.model_provider_id,
        headers=NO_STORE_HEADERS,
    )
    model_id = require_unpadded_request_string(
        "model_id",
        invocation_request.model_id,
        headers=NO_STORE_HEADERS,
    )
    memory_recall = selections_from_request(invocation_request.memory_recall)
    memory_observe = selections_from_request(invocation_request.memory_observe)

    try:
        projection = await run_in_threadpool(
            command.invoke,
            authority_scope=authority_scope,
            idempotency_key=exact_idempotency_key,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            memory_recall=memory_recall,
            memory_observe=memory_observe,
            request_payload=invocation_request.request.model_dump(mode="json"),
        )
        require_projection(
            projection,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            memory_recall=memory_recall,
            memory_observe=memory_observe,
        )
        result_reason = sanitized_result_reason(projection)
        invocation_reason = sanitized_invocation_reason(
            projection.invocation_state,
            projection.invocation_reason,
        )
        response = MemoryAwareAgentRunCommandResponse.from_projection(
            projection,
            result_reason=result_reason,
            invocation_reason=invocation_reason,
        )
    except AgentRunCommandAdmissionPaused:
        raise_http_error(503, "Branespace is preparing an update. This run was not started.")
    except Exception:
        raise_http_error(503, "Memory-aware agent run endpoint is unavailable.")

    return JSONResponse(
        status_code=status_code_for_projection(projection),
        content=response.model_dump(mode="json"),
        headers=NO_STORE_HEADERS,
    )


def require_authority(services: HttpServices, authorization: list[str] | None) -> str:
    verifier = services.local_http_command_authority_verifier
    if verifier is None:
        raise_http_error(503, "Local HTTP command authority verifier was not configured.")
    if type(authorization) is not list or len(authorization) != 1:
        raise_http_error(401, "Exactly one Authorization header is required.")
    authorization_header = authorization[0]
    if type(authorization_header) is not str:
        raise_http_error(401, "Exactly one Authorization header is required.")
    try:
        authority = verifier.verify(authorization_header=authorization_header)
        if type(authority) is not LocalHttpCommandAuthorityDecision:
            raise TypeError
        allowed = authority.allowed
        reason = authority.reason
        authority_scope = authority.authority_scope
    except Exception:
        raise_http_error(503, "Local HTTP command authority verifier is unavailable.")
    if not allowed:
        raise_http_error(401, reason)
    if authority_scope is None:
        raise_http_error(503, "Local HTTP command authority scope was not configured.")
    return authority_scope


def require_command(services: HttpServices) -> MemoryAwareAgentRunCommand:
    command = services.memory_aware_agent_run_command
    if command is None:
        raise_http_error(503, "Memory-aware agent run command was not configured.")
    return command


def require_memory_aware_idempotency_key(value: list[str] | None) -> str:
    candidate = value[0] if type(value) is list and len(value) == 1 else None
    if type(candidate) is not str:
        candidate = None
    try:
        return require_idempotency_key("Idempotency-Key", candidate)
    except HTTPException as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.detail,
            headers=NO_STORE_HEADERS,
        ) from None


def validate_memory_aware_agent_run_request(
    body: object,
) -> MemoryAwareAgentRunCommandRequest:
    try:
        return MemoryAwareAgentRunCommandRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=NO_STORE_HEADERS,
        ) from exc


def selections_from_request(selections: list[object]) -> tuple[MemoryAwareAgentRunSelection, ...]:
    return tuple(
        MemoryAwareAgentRunSelection(
            provider_id=require_unpadded_request_string(
                "provider_id",
                selection.provider_id,
                headers=NO_STORE_HEADERS,
            ),
            memory_scope_id=require_unpadded_request_string(
                "memory_scope_id",
                selection.memory_scope_id,
                headers=NO_STORE_HEADERS,
            ),
            required=selection.required,
        )
        for selection in selections
    )


def require_projection(
    projection: object,
    *,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    memory_recall: tuple[MemoryAwareAgentRunSelection, ...],
    memory_observe: tuple[MemoryAwareAgentRunSelection, ...],
) -> None:
    if type(projection) is not MemoryAwareAgentRunCommandProjection:
        raise TypeError
    if (
        projection.command_name != AGENT_RUN_INVOKE_COMMAND
        or projection.command_origin != "local.http"
        or projection.initiator_kind != AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND
        or projection.initiator_id != AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID
        or projection.capability_name != AGENT_RUN_CAPABILITY_NAME
        or projection.requested_agent_provider_id != agent_provider_id
        or projection.requested_model_provider_id != model_provider_id
        or projection.selected_model_id != model_id
        or projection.result_state not in _RESULT_STATES
        or projection.idempotency_state != _RESULT_IDEMPOTENCY_STATES[projection.result_state]
    ):
        raise TypeError
    require_idempotency_projection(projection)
    require_invocation_projection(projection)
    require_memory_metadata_projection(
        projection,
        memory_recall=memory_recall,
        memory_observe=memory_observe,
    )


def require_idempotency_projection(projection: MemoryAwareAgentRunCommandProjection) -> None:
    state = projection.idempotency_state
    if state is None:
        if any(
            value is not None
            for value in (
                projection.idempotency_reason,
                projection.idempotency_record_state,
                projection.idempotency_failure_category,
                projection.idempotency_failure_reason,
            )
        ):
            raise TypeError
        return
    if (
        state not in _IDEMPOTENCY_REASON_BY_STATE
        or projection.idempotency_reason != _IDEMPOTENCY_REASON_BY_STATE[state]
    ):
        raise TypeError
    if projection.idempotency_record_state not in {"in_progress", "completed", "failed"}:
        raise TypeError
    try:
        expected_record_state = _IDEMPOTENCY_RECORD_STATE_BY_RESULT[projection.result_state]
    except KeyError:
        expected_record_state = None
    if (
        expected_record_state is not None
        and projection.idempotency_record_state != expected_record_state
    ):
        raise TypeError
    if projection.idempotency_record_state == "failed":
        if (
            projection.idempotency_failure_category != "agent_run"
            or projection.idempotency_failure_reason not in _TERMINAL_FAILURE_STATES
        ):
            raise TypeError
    elif (
        projection.idempotency_failure_category is not None
        or projection.idempotency_failure_reason is not None
    ):
        raise TypeError
    if (
        projection.result_state == "failed"
        and projection.idempotency_failure_reason != projection.invocation_state
    ):
        raise TypeError


def require_invocation_projection(projection: MemoryAwareAgentRunCommandProjection) -> None:
    state = projection.invocation_state
    result_state = projection.result_state
    if result_state in _NO_INVOCATION_RESULT_STATES:
        if state is not None or projection.invocation_reason is not None:
            raise TypeError
    elif state not in _INVOCATION_STATES or projection.invocation_reason is None:
        raise TypeError
    for identifier in (
        projection.agent_run_invocation_id,
        projection.job_id,
        projection.run_id,
        projection.move_id,
        projection.child_model_invocation_id,
        projection.trace_event_id,
    ):
        if identifier is not None and not _is_canonical_uuid(identifier):
            raise TypeError
    lifecycle_present = (
        projection.job_id is not None,
        projection.run_id is not None,
        projection.move_id is not None,
    )
    if not (all(lifecycle_present) or not any(lifecycle_present)):
        raise TypeError
    has_lifecycle = all(lifecycle_present)
    if projection.result_state in {"payload_invalid", "unavailable"} and any(
        value is not None
        for value in (
            projection.agent_run_invocation_id,
            projection.job_id,
            projection.run_id,
            projection.move_id,
            projection.child_model_invocation_id,
            projection.trace_event_id,
            projection.trace_event_sequence,
        )
    ):
        raise TypeError
    if projection.result_state in {
        "duplicate_in_progress",
        "duplicate_completed",
        "duplicate_failed",
    } and (
        not _non_empty_text(projection.agent_run_invocation_id)
        or has_lifecycle
        or projection.child_model_invocation_id is not None
    ):
        raise TypeError
    if projection.result_state == "idempotency_conflict" and any(
        value is not None
        for value in (
            projection.agent_run_invocation_id,
            projection.job_id,
            projection.run_id,
            projection.move_id,
            projection.child_model_invocation_id,
            projection.trace_event_id,
            projection.trace_event_sequence,
        )
    ):
        raise TypeError
    if projection.result_state == "duplicate_in_progress" and (
        projection.trace_event_id is not None or projection.trace_event_sequence is not None
    ):
        raise TypeError
    if state is not None and (
        (has_lifecycle and state not in {"succeeded", "failed", "outcome_unknown"})
        or (not has_lifecycle and state not in _CLOSED_PRE_LIFECYCLE_STATES | {"outcome_unknown"})
    ):
        raise TypeError
    if not has_lifecycle and projection.child_model_invocation_id is not None:
        raise TypeError
    if (
        state is not None
        and not has_lifecycle
        and (projection.trace_event_id is not None or projection.trace_event_sequence is not None)
    ):
        raise TypeError
    if (projection.trace_event_id is None) != (projection.trace_event_sequence is None):
        raise TypeError
    if projection.trace_event_sequence is not None and (
        type(projection.trace_event_sequence) is not int or projection.trace_event_sequence < 1
    ):
        raise TypeError
    if result_state == "completed" and state != "succeeded":
        raise TypeError
    if result_state == "outcome_unknown" and state not in {
        "succeeded",
        "failed",
        "unavailable",
        "not_routed",
        "admission_denied",
        "outcome_unknown",
    }:
        raise TypeError
    if result_state == "failed" and state in {None, "succeeded", "outcome_unknown"}:
        raise TypeError
    if result_state in {"completed", "failed"} and (
        projection.result_reason != projection.invocation_reason
    ):
        raise TypeError
    if result_state in {"completed", "failed", "outcome_unknown"} and not _non_empty_text(
        projection.agent_run_invocation_id
    ):
        raise TypeError
    if projection.response_payload is not None and (
        result_state != "completed" or state != "succeeded"
    ):
        raise TypeError
    if result_state == "completed":
        response = AgentRunResponse.from_payload(projection.response_payload)
        if (
            not _non_empty_text(projection.agent_run_invocation_id)
            or not _non_empty_text(projection.job_id)
            or not _non_empty_text(projection.run_id)
            or not _non_empty_text(projection.move_id)
            or not _non_empty_text(projection.child_model_invocation_id)
            or not _non_empty_text(projection.trace_event_id)
            or type(projection.trace_event_sequence) is not int
            or projection.trace_event_sequence < 1
            or response.payload["job_id"] != projection.job_id
            or response.payload["run_id"] != projection.run_id
            or response.payload["move_id"] != projection.move_id
        ):
            raise TypeError
    if (
        result_state == "outcome_unknown"
        and state == "succeeded"
        and (
            not has_lifecycle
            or not _non_empty_text(projection.child_model_invocation_id)
            or not _non_empty_text(projection.trace_event_id)
            or type(projection.trace_event_sequence) is not int
            or projection.trace_event_sequence < 1
        )
    ):
        raise TypeError


def require_memory_metadata_projection(
    projection: MemoryAwareAgentRunCommandProjection,
    *,
    memory_recall: tuple[MemoryAwareAgentRunSelection, ...],
    memory_observe: tuple[MemoryAwareAgentRunSelection, ...],
) -> None:
    scalar_values = (
        projection.execution_profile,
        projection.agent_provider_plugin_id,
        projection.model_provider_plugin_id,
        projection.binding_schema_id,
        projection.binding_digest,
        projection.authority_scope_schema_id,
        projection.authority_scope_digest,
        projection.model_authority_scope_schema_id,
        projection.model_authority_scope_digest,
        projection.runtime_requirement_digest,
    )
    all_absent = all(value is None for value in scalar_values) and (
        projection.memory_recall_lanes is None and projection.memory_observe_lanes is None
    )
    all_present = all(type(value) is str and value for value in scalar_values) and (
        type(projection.memory_recall_lanes) is tuple
        and type(projection.memory_observe_lanes) is tuple
    )
    if not all_absent and not all_present:
        raise TypeError
    if projection.result_state in _NO_INVOCATION_RESULT_STATES:
        if not all_absent:
            raise TypeError
        return
    if all_absent:
        if projection.job_id is not None or projection.result_state == "completed":
            raise TypeError
        return
    if projection.execution_profile != AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE:
        raise TypeError
    if (
        projection.binding_schema_id != AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_ID
        or projection.authority_scope_schema_id != AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID
        or projection.model_authority_scope_schema_id != MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID
    ):
        raise TypeError
    validate_identifier("agent_provider_plugin_id", projection.agent_provider_plugin_id)
    validate_identifier("model_provider_plugin_id", projection.model_provider_plugin_id)
    for digest in (
        projection.binding_digest,
        projection.authority_scope_digest,
        projection.model_authority_scope_digest,
        projection.runtime_requirement_digest,
    ):
        validate_digest(digest)
    require_lanes(
        projection.memory_recall_lanes,
        selections=memory_recall,
        role=AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
        capability_name=MEMORY_RECALL_CAPABILITY_NAME,
        expected_binding_schema_id=MEMORY_RECALL_BINDING_SCHEMA_ID,
        expected_authority_scope_schema_id=MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    require_lanes(
        projection.memory_observe_lanes,
        selections=memory_observe,
        role=AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
        capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
        expected_binding_schema_id=MEMORY_OBSERVE_BINDING_SCHEMA_ID,
        expected_authority_scope_schema_id=MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID,
    )


def require_lanes(
    lanes: tuple[MemoryAwareAgentRunLaneProjection, ...] | None,
    *,
    selections: tuple[MemoryAwareAgentRunSelection, ...],
    role: str,
    capability_name: str,
    expected_binding_schema_id: str,
    expected_authority_scope_schema_id: str,
) -> None:
    if type(lanes) is not tuple or len(lanes) != len(selections):
        raise TypeError
    for ordinal, (lane, selection) in enumerate(zip(lanes, selections, strict=True)):
        if (
            type(lane) is not MemoryAwareAgentRunLaneProjection
            or lane.role != role
            or lane.capability_name != capability_name
            or lane.provider_id != selection.provider_id
            or type(lane.participant_ordinal) is not int
            or lane.participant_ordinal != ordinal
            or lane.participant_required is not selection.required
            or lane.binding_schema_id != expected_binding_schema_id
            or lane.authority_scope_schema_id != expected_authority_scope_schema_id
        ):
            raise TypeError
        validate_identifier("provider_plugin_id", lane.provider_plugin_id)
        validate_digest(lane.memory_scope_digest)
        validate_digest(lane.binding_digest)
        validate_digest(lane.authority_scope_digest)


def sanitized_result_reason(projection: MemoryAwareAgentRunCommandProjection) -> str:
    if projection.result_state in {
        "duplicate_in_progress",
        "duplicate_completed",
        "duplicate_failed",
        "idempotency_conflict",
    }:
        assert projection.idempotency_reason is not None
        return projection.idempotency_reason
    if projection.result_state == "payload_invalid":
        return "agent run request payload is invalid."
    if projection.result_state == "unavailable":
        return "Memory-aware agent run idempotency is unavailable."
    if projection.result_state == "outcome_unknown":
        if projection.result_reason in {
            "agent run durable outcome is unknown.",
            "Memory-aware agent run idempotency outcome is unknown.",
        }:
            return projection.result_reason
        return "Memory-aware agent run idempotency outcome is unknown."
    assert projection.invocation_state is not None
    return (
        sanitized_invocation_reason(
            projection.invocation_state,
            projection.result_reason,
        )
        or _INVOCATION_REASON_FALLBACKS[projection.invocation_state]
    )


def sanitized_invocation_reason(state: str | None, reason: str | None) -> str | None:
    if state is None:
        return None
    if state not in _INVOCATION_STATES:
        raise TypeError
    if reason in _SAFE_INVOCATION_REASONS_BY_STATE[state]:
        return reason
    return _INVOCATION_REASON_FALLBACKS[state]


def status_code_for_projection(projection: MemoryAwareAgentRunCommandProjection) -> int:
    if projection.result_state == "idempotency_conflict":
        return 409
    if projection.result_state == "duplicate_in_progress":
        return 202
    if projection.result_state == "payload_invalid":
        return 422
    if projection.result_state in {"unavailable", "outcome_unknown"}:
        return 503
    return 200


def _non_empty_text(value: object) -> bool:
    return type(value) is str and bool(value) and value == value.strip()


def _is_canonical_uuid(value: object) -> bool:
    if type(value) is not str:
        return False
    try:
        return str(UUID(value)) == value
    except ValueError, AttributeError:
        return False


def raise_http_error(status_code: int, detail: str) -> NoReturn:
    raise HTTPException(
        status_code=status_code,
        detail=detail,
        headers=NO_STORE_HEADERS,
    )
