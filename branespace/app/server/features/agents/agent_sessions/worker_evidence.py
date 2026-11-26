"""Validate worker result identities and bounded Core-owned failure evidence."""

from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from typing import Any
from uuid import UUID

from branespace.app.services.agents.runs.core.invocation import (
    HANDLER_MISSING_REASON,
    INITIALIZATION_UNAVAILABLE_REASON,
    NOT_ROUTED_REASON,
)
from branespace.app.services.agents.runs.core.model_authority import (
    AUTHORITY_SERVICE_UNAVAILABLE_REASON,
)
from branespace.app.services.agents.sessions import AgentSessionActivityHub, AgentSessionConflict
from branespace.app.services.governance.local_access.http_agent_runs.commands import (
    IDEMPOTENCY_UNAVAILABLE_REASON,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    agent_run_execution_profile_is_contextual,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnRecord
from branespace.surfaces.http.features.agents.agent_runs.model_profiles.contracts import (
    AgentRunCommandProjection,
)

_SAFE_AGENT_RUN_FAILURE_REASONS: Mapping[str, str] = {
    "bound_model_cardinality_violated": (
        "The Agent attempted an unsupported number of model requests for this profile."
    ),
    "bound_model_not_attempted": ("The Agent could not start the selected model request."),
    "bound_model_authority_denied": ("Authorization for the selected model is not active."),
    "bound_model_request_invalid": (
        "The selected model request did not satisfy the provider contract."
    ),
    "bound_model_unavailable": (
        "The selected model provider was unavailable before the request could complete."
    ),
    "bound_model_provenance_invalid": (
        "Core could not validate the selected model invocation provenance."
    ),
    "bound_model_response_invalid": (
        "The selected model returned a response that Core could not validate."
    ),
    "bound_model_failed": ("The selected model provider failed while processing this request."),
    "agent_authority_denied": ("Authorization for the selected Agent provider is not active."),
    "agent_provider_failed": ("The selected Agent provider failed before completing this turn."),
    "agent_provider_result_invalid": (
        "The selected Agent provider returned a result that Core could not validate."
    ),
    "agent_terminal_provenance_failed": (
        "Core could not validate the Agent run's terminal provenance."
    ),
    "agent_terminalization_failed": (
        "Core could not close the Agent run with a validated terminal result."
    ),
}

_RUN_SETUP_FAILURES = {
    ("not_routed", NOT_ROUTED_REASON): (
        "agent_run_binding_unavailable",
        "Core couldn’t use this profile’s agent or model provider. "
        "Check that both are enabled in Settings → Plugins.",
    ),
    ("handler_missing", HANDLER_MISSING_REASON): (
        "agent_run_handler_unavailable",
        "A plugin selected for this profile can’t handle this request. "
        "Check the agent and model provider in Settings → Profiles.",
    ),
    ("unavailable", AUTHORITY_SERVICE_UNAVAILABLE_REASON): (
        "agent_run_authority_unavailable",
        "Core couldn’t check this profile’s permissions. Check the node in Settings → Health.",
    ),
    ("unavailable", INITIALIZATION_UNAVAILABLE_REASON): (
        "agent_run_initialization_unavailable",
        "Core couldn’t initialize or verify the run in its database. Check storage in Settings → Health.",
    ),
}


def _projection_matches_claim(
    projection: AgentRunCommandProjection,
    claimed: AgentSessionTurnRecord,
) -> bool:
    return (
        isinstance(projection, AgentRunCommandProjection)
        and projection.requested_agent_provider_id == claimed.selection.agent_provider_id
        and projection.requested_model_provider_id == claimed.selection.model_provider_id
        and projection.selected_model_id == claimed.selection.model_id
    )


def _safe_agent_run_failure(
    projection: AgentRunCommandProjection,
) -> tuple[str, str]:
    # Projection reasons cross a plugin/provider boundary. Only Core-owned,
    # bounded reason codes are safe to persist in a user-visible conversation;
    # arbitrary provider text may contain credentials or response content.
    has_execution_evidence = any(
        (
            projection.job_id,
            projection.run_id,
            projection.move_id,
            projection.child_model_invocation_id,
            projection.model_invocation_terminal_event_id,
        )
    )
    if (
        projection.invocation_state == "admission_denied"
        and projection.invocation_reason == "exact agent run authority is required."
        and projection.result_state not in {"completed", "outcome_unknown"}
        and not has_execution_evidence
    ):
        return (
            "agent_run_authority_denied",
            "Profile access is not active. In System → Settings → Profiles, "
            "review conversation permissions: Text for messages "
            "without files, or Text and selected files for messages with files. "
            "Submit a new turn. No Agent Run started.",
        )
    if projection.result_reason == projection.invocation_reason and projection.result_state in {
        projection.invocation_state,
        "failed",
    }:
        setup = _RUN_SETUP_FAILURES.get((projection.invocation_state, projection.invocation_reason))
        if setup is not None:
            return setup
    if (
        projection.result_state == "unavailable"
        and projection.result_reason == IDEMPOTENCY_UNAVAILABLE_REASON
        and projection.invocation_state is None
        and projection.invocation_reason is None
        and projection.idempotency_state is None
        and projection.agent_run_invocation_id is None
        and not has_execution_evidence
    ):
        return (
            "agent_run_request_storage_unavailable",
            "Core couldn’t record the run request in its database. Check storage in Settings → Health.",
        )
    for candidate in (projection.invocation_reason, projection.result_reason):
        if candidate is not None and candidate in _SAFE_AGENT_RUN_FAILURE_REASONS:
            return candidate, _SAFE_AGENT_RUN_FAILURE_REASONS[candidate]
    return "agent_run_failed", "The Agent Run did not complete successfully."


def _projection_has_complete_identity(projection: AgentRunCommandProjection) -> bool:
    return all(
        _is_canonical_uuid(value)
        for value in (
            projection.agent_run_invocation_id,
            projection.job_id,
            projection.run_id,
            projection.move_id,
        )
    )


def _projection_identities(
    projection: AgentRunCommandProjection | None,
) -> dict[str, object]:
    if projection is None:
        return {
            "agent_run_invocation_id": None,
            "job_id": None,
            "run_id": None,
            "move_id": None,
            "model_invocation_terminal_event_id": None,
            "model_input_message_ids": (),
        }
    invocation_id = (
        projection.agent_run_invocation_id
        if _is_canonical_uuid(projection.agent_run_invocation_id)
        else None
    )
    run_identity = (projection.job_id, projection.run_id, projection.move_id)
    if not all(_is_canonical_uuid(value) for value in run_identity):
        run_identity = (None, None, None)
    return {
        "agent_run_invocation_id": invocation_id,
        "job_id": run_identity[0],
        "run_id": run_identity[1],
        "move_id": run_identity[2],
        "model_invocation_terminal_event_id": (
            projection.model_invocation_terminal_event_id
            if _is_canonical_uuid(projection.model_invocation_terminal_event_id)
            else None
        ),
        "model_input_message_ids": projection.model_input_message_ids,
    }


def _projection_response_identity_matches(projection: AgentRunCommandProjection) -> bool:
    payload = projection.response_payload
    return isinstance(payload, Mapping) and (
        payload.get("job_id"),
        payload.get("run_id"),
        payload.get("move_id"),
    ) == (projection.job_id, projection.run_id, projection.move_id)


def _is_canonical_uuid(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return str(UUID(value)) == value
    except AttributeError, ValueError:
        return False


def _best_effort_activity_sink(
    hub: AgentSessionActivityHub,
    *,
    session_id: str,
    turn_id: str,
    default_source_class: str,
) -> Callable[[str, Mapping[str, Any]], None]:
    try:
        sink = hub.sink_for(
            session_id=session_id,
            turn_id=turn_id,
            default_source_class=default_source_class,
        )
    except BaseException:
        sink = None

    def emit(kind: str, payload: Mapping[str, Any]) -> None:
        if not callable(sink):
            return
        with suppress(BaseException):
            sink(kind, payload)

    return emit


def _agent_run_request_payload(
    *,
    execution_profile: str,
    request_blocks: Sequence[Mapping[str, Any]],
) -> Mapping[str, Any]:
    goal: list[Mapping[str, Any]] = []
    attachments: list[Mapping[str, Any]] = []
    for block in request_blocks:
        block_type = block.get("type")
        if block_type == "text":
            goal.append(block)
        elif block_type == "artifact":
            attachments.append(block)
        else:
            raise AgentSessionConflict("submitted request block type is invalid.")

    contextual = agent_run_execution_profile_is_contextual(execution_profile)
    if contextual != bool(attachments):
        raise AgentSessionConflict(
            "submitted request blocks do not match the accepted execution profile."
        )
    payload: dict[str, Any] = {
        "schema_version": 1,
        "goal": goal,
        "metadata": {},
    }
    if contextual:
        payload["attachments"] = attachments
    return payload


def _agent_run_idempotency_key(turn_id: str) -> str:
    return f"agent-session-turn-{turn_id}"
