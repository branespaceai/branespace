from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from branespace.app.services.agents.runs.core import (
    AgentRunInvocationResult,
)
from branespace.app.services.agents.runs.core.commands import (
    _invoke_agent_run_from_local_http_with_id,
    _prepare_agent_run_from_local_http,
)
from branespace.app.services.agents.runs.core.context import (
    AgentRunConversationHistorySourceReader,
)
from branespace.app.services.agents.runs.core.invocation import _PreparedAgentRunInvocation
from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_scope
from branespace.app.services.governance.local_access.command_idempotency import (
    CommandIdempotencyCommandError,
    CommandIdempotencyOutcomeUnknown,
    complete_command_idempotency,
    fail_command_idempotency,
    reserve_command_idempotency,
)
from branespace.kernel.domain.agents.runs.agent_run_artifacts import AgentRunArtifactResponse
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunResponse
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_EXECUTION_PROFILE,
    AGENT_RUN_INVOKE_COMMAND,
    AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
    AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyReservationResult,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.ports.substrate.secrets import SecretVault

from .dtos import LocalHttpAgentRunResult

IDEMPOTENCY_TTL = timedelta(hours=24)
AGENT_RUN_FAILURE_CATEGORY = "agent_run"
IDEMPOTENCY_UNAVAILABLE_REASON = "agent run idempotency is unavailable."
IDEMPOTENCY_OUTCOME_UNKNOWN_REASON = "agent run idempotency outcome is unknown."


def utc_now() -> datetime:
    return datetime.now(UTC)


def _receipt_history(preparation):
    publication = preparation.runtime_loading_result._publication_metadata
    if publication is not None and publication.storage_provider is preparation._storage_provider:
        return publication.history
    return None


def invoke_agent_run_from_local_http(
    *,
    home: Path | None,
    authority_scope: str,
    idempotency_key: str,
    request_payload: Any,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    clock: Callable[[], datetime] = utc_now,
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
    activity_sink: Callable[[str, Mapping[str, Any]], None] | None = None,
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
    conversation_history_source: AgentRunConversationHistorySourceReader | None = None,
    storage_provider=None,
) -> LocalHttpAgentRunResult:
    source_roots = tuple(Path(root) for root in plugin_source_roots)
    host_preparation = _prepare_agent_run_from_local_http(
        home=home,
        request_payload=request_payload,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        plugin_source_roots=source_roots,
        vault=vault,
        runtime_loading_result=runtime_loading_result,
        execution_profile=execution_profile,
        storage_provider=storage_provider,
    )
    if isinstance(host_preparation, AgentRunInvocationResult):
        return result_from_invocation(host_preparation)
    preparation, runtime_generation = host_preparation

    result = None
    with runtime_result_scope(
        runtime_generation,
        owned=runtime_loading_result is None,
        preserve_result=lambda: isinstance(result, LocalHttpAgentRunResult),
    ):
        result = _invoke_prepared_local_http_agent_run(
            preparation=preparation,
            runtime_generation=runtime_generation,
            authority_scope=authority_scope,
            agent_provider_id=agent_provider_id,
            idempotency_key=idempotency_key,
            clock=clock,
            source_roots=source_roots,
            vault=vault,
            activity_sink=activity_sink,
            conversation_history_source=conversation_history_source,
        )
        return result


def _invoke_prepared_local_http_agent_run(
    *,
    preparation,
    runtime_generation,
    authority_scope,
    agent_provider_id,
    idempotency_key,
    clock,
    source_roots,
    vault,
    activity_sink,
    conversation_history_source,
):
    scope = CommandIdempotencyScope(
        command_name=AGENT_RUN_INVOKE_COMMAND,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=authority_scope,
        capability_name=AGENT_RUN_CAPABILITY_NAME,
        requested_provider_id=agent_provider_id,
    )
    request_digest = command_idempotency_request_digest(
        scope=scope,
        payload=idempotency_payload(preparation),
    )
    agent_run_invocation_id = str(uuid.uuid4())
    now, expires_at = idempotency_timestamps(clock)
    try:
        reservation = reserve_command_idempotency(
            scope=scope,
            idempotency_key=idempotency_key,
            request_digest=request_digest,
            selected_provider_id=preparation.selected_agent_provider_id,
            invocation_id=agent_run_invocation_id,
            now=now,
            expires_at=expires_at,
            storage_provider=preparation._storage_provider,
            expected_history=_receipt_history(preparation),
        )
    except CommandIdempotencyOutcomeUnknown:
        return replace(
            result_without_invocation(
                preparation=preparation,
                result_state="outcome_unknown",
                result_reason=IDEMPOTENCY_OUTCOME_UNKNOWN_REASON,
            ),
            invocation_state="outcome_unknown",
            invocation_reason=IDEMPOTENCY_OUTCOME_UNKNOWN_REASON,
            agent_run_invocation_id=agent_run_invocation_id,
        )
    except CommandIdempotencyCommandError:
        return result_without_invocation(
            preparation=preparation,
            result_state="unavailable",
            result_reason=IDEMPOTENCY_UNAVAILABLE_REASON,
        )

    if reservation.state is not CommandIdempotencyReservationState.RESERVED:
        return result_from_duplicate_or_conflict(
            preparation=preparation,
            reservation=reservation,
        )

    try:
        invocation = _invoke_agent_run_from_local_http_with_id(
            home=preparation.app_home,
            request_payload=preparation.request.payload,
            agent_provider_id=preparation.requested_agent_provider_id,
            model_provider_id=preparation.requested_model_provider_id,
            model_id=preparation.selected_model_id,
            plugin_source_roots=source_roots,
            vault=vault,
            agent_run_invocation_id=agent_run_invocation_id,
            runtime_loading_result=runtime_generation,
            activity_sink=activity_sink,
            execution_profile=preparation.execution_profile,
            conversation_history_source=conversation_history_source,
            storage_provider=preparation._storage_provider,
            _preparation=preparation,
        )
    except Exception:
        return close_unexpected_host_failure(
            preparation=preparation,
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
            include_response=False,
        )
    try:
        final_record = finalize_idempotency(
            invocation=invocation,
            preparation=preparation,
            expected_reservation=reservation.record,
            scope=scope,
            idempotency_key=idempotency_key,
            now=timestamp_string(clock()),
        )
    except CommandIdempotencyCommandError:
        return result_from_invocation(
            invocation,
            result_state="outcome_unknown",
            result_reason=IDEMPOTENCY_OUTCOME_UNKNOWN_REASON,
            idempotency_state=reservation.state.value,
            idempotency_reason=reservation.reason,
            include_response=False,
        )

    return result_from_invocation(
        invocation,
        result_state=("completed" if invocation.invocation_state == "succeeded" else "failed"),
        result_reason=invocation.invocation_reason,
        idempotency_state=reservation.state.value,
        idempotency_reason=reservation.reason,
        idempotency_record=final_record,
    )


def idempotency_payload(preparation: _PreparedAgentRunInvocation) -> Mapping[str, Any]:
    return {
        "agent_provider_id": preparation.requested_agent_provider_id,
        "model_provider_id": preparation.requested_model_provider_id,
        "model_id": preparation.selected_model_id,
        "execution_profile": preparation.execution_profile,
        "request": preparation.request.payload,
    }


def idempotency_timestamps(clock: Callable[[], datetime]) -> tuple[str, str]:
    now = clock()
    return timestamp_string(now), timestamp_string(now + IDEMPOTENCY_TTL)


def timestamp_string(value: datetime) -> str:
    normalized = value.astimezone(UTC).replace(microsecond=0)
    return normalized.isoformat().replace("+00:00", "Z")


def finalize_idempotency(
    *,
    invocation: AgentRunInvocationResult,
    preparation: _PreparedAgentRunInvocation,
    expected_reservation: CommandIdempotencyRecord,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
    now: str,
) -> CommandIdempotencyRecord:
    arguments = {
        "storage_provider": preparation._storage_provider,
        "expected_history": _receipt_history(preparation),
        "expected_reservation": expected_reservation,
        "scope": scope,
        "idempotency_key": idempotency_key,
        "selected_provider_id": preparation.selected_agent_provider_id,
        "invocation_id": invocation.agent_run_invocation_id,
        "trace_event_id": invocation.trace_event_id,
        "trace_event_sequence": invocation.trace_event_sequence,
        "now": now,
    }
    if invocation.invocation_state == "succeeded":
        return complete_command_idempotency(**arguments)
    return fail_command_idempotency(
        **arguments,
        failure_category=AGENT_RUN_FAILURE_CATEGORY,
        failure_reason=invocation.invocation_state,
    )


def close_unexpected_host_failure(
    *,
    preparation: _PreparedAgentRunInvocation,
    agent_run_invocation_id: str,
    reservation: CommandIdempotencyReservationResult,
) -> LocalHttpAgentRunResult:
    result = result_without_invocation(
        preparation=preparation,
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
    result_state: str | None = None,
    result_reason: str | None = None,
    idempotency_state: str | None = None,
    idempotency_reason: str | None = None,
    idempotency_record: CommandIdempotencyRecord | None = None,
    include_response: bool = True,
) -> LocalHttpAgentRunResult:
    response = invocation.response_envelope
    response_payload = (
        response.payload
        if include_response and isinstance(response, (AgentRunResponse, AgentRunArtifactResponse))
        else None
    )
    return LocalHttpAgentRunResult(
        command_name=invocation.command_name,
        command_origin=invocation.command_origin,
        initiator_kind=invocation.initiator_kind,
        initiator_id=invocation.initiator_id,
        capability_name=AGENT_RUN_CAPABILITY_NAME,
        requested_agent_provider_id=invocation.requested_agent_provider_id,
        requested_model_provider_id=invocation.requested_model_provider_id,
        selected_model_id=invocation.selected_model_id,
        result_state=result_state or invocation.invocation_state,
        result_reason=result_reason or invocation.invocation_reason,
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
        agent_run_invocation_id=invocation.agent_run_invocation_id,
        job_id=invocation.job_id,
        run_id=invocation.run_id,
        move_id=invocation.move_id,
        child_model_invocation_id=invocation.child_model_invocation_id,
        model_invocation_terminal_event_id=invocation.model_invocation_terminal_event_id,
        model_input_message_ids=invocation.model_input_message_ids,
        response_payload=response_payload,
        trace_event_id=invocation.trace_event_id,
        trace_event_sequence=invocation.trace_event_sequence,
    )


def result_without_invocation(
    *,
    preparation: _PreparedAgentRunInvocation,
    result_state: str,
    result_reason: str,
) -> LocalHttpAgentRunResult:
    return LocalHttpAgentRunResult(
        command_name=AGENT_RUN_INVOKE_COMMAND,
        command_origin=preparation.decision.origin,
        initiator_kind=AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
        initiator_id=AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
        capability_name=AGENT_RUN_CAPABILITY_NAME,
        requested_agent_provider_id=preparation.requested_agent_provider_id,
        requested_model_provider_id=preparation.requested_model_provider_id,
        selected_model_id=preparation.selected_model_id,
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
        model_invocation_terminal_event_id=None,
        model_input_message_ids=(),
        response_payload=None,
        trace_event_id=None,
        trace_event_sequence=None,
    )


def result_from_duplicate_or_conflict(
    *,
    preparation: _PreparedAgentRunInvocation,
    reservation: CommandIdempotencyReservationResult,
) -> LocalHttpAgentRunResult:
    record = reservation.record
    result = result_without_invocation(
        preparation=preparation,
        result_state=(
            "idempotency_conflict"
            if reservation.state is CommandIdempotencyReservationState.CONFLICT
            else reservation.state.value
        ),
        result_reason=reservation.reason,
    )
    return replace(
        result,
        idempotency_state=reservation.state.value,
        idempotency_reason=reservation.reason,
        idempotency_record_state=record.state.value if record is not None else None,
        idempotency_failure_category=(record.failure_category if record is not None else None),
        idempotency_failure_reason=record.failure_reason if record is not None else None,
        agent_run_invocation_id=record.invocation_id if record is not None else None,
        trace_event_id=record.trace_event_id if record is not None else None,
        trace_event_sequence=record.trace_event_sequence if record is not None else None,
    )
