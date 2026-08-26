from __future__ import annotations

from pathlib import Path

from branespace.app.services.agent_runs.core.terminalization import (
    read_agent_run_facts,
)
from branespace.kernel.domain.capabilities.provider_failures import (
    provider_failure_code_or_none,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_PROVIDER_ERROR_TYPE,
    MODEL_PROVIDER_FAILED_REASON,
    ModelInvocationValidationError,
    parse_model_invocation_terminal_payload,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.agent_runs import AgentRunFactValidationResult

from .dtos import AgentSessionTurnView

_BOUND_MODEL_FAILED_REASON = "bound_model_failed"


def read_agent_session_turn_provider_failure_code(
    *,
    app_home: Path,
    turn: AgentSessionTurnView,
) -> str | None:
    """Read one optional safe failure code from validated durable Agent Run facts."""

    if not _turn_has_complete_failed_run_provenance(turn):
        return None
    assert turn.job_id is not None
    try:
        facts = read_agent_run_facts(app_home=app_home, job_id=turn.job_id)
    except Exception:
        # This diagnostic is optional. A failed or unavailable read must not make
        # the durable session projection unavailable or invent a classification.
        return None
    return provider_failure_code_from_validated_agent_run_facts(
        turn=turn,
        facts=facts,
    )


def provider_failure_code_from_validated_agent_run_facts(
    *,
    turn: AgentSessionTurnView,
    facts: AgentRunFactValidationResult,
) -> str | None:
    """Project only an exact, linked, strictly validated model-terminal code."""

    if (
        type(turn) is not AgentSessionTurnView
        or type(facts) is not AgentRunFactValidationResult
        or not _turn_has_complete_failed_run_provenance(turn)
        or facts.validation_state != "failed"
        or facts.reason_code != _BOUND_MODEL_FAILED_REASON
        or facts.errors
        or facts.job is None
        or facts.run is None
        or facts.move is None
        or facts.job.id != turn.job_id
        or facts.run.id != turn.run_id
        or facts.move.id != turn.move_id
        or facts.agent_run_invocation_id != turn.agent_run_invocation_id
        or facts.child_model_invocation_id is None
    ):
        return None

    terminal = facts.terminal_event
    if (
        type(terminal) is not Event
        or terminal.event_type != MODEL_INVOCATION_FAILED_EVENT_TYPE
        or terminal.source != MODEL_INVOCATION_EVENT_SOURCE
    ):
        return None
    try:
        payload = parse_model_invocation_terminal_payload(terminal.payload)
    except ModelInvocationValidationError, TypeError, ValueError:
        return None
    if (
        payload["terminal_state"] != "failed"
        or payload["terminal_reason"] != MODEL_PROVIDER_FAILED_REASON
        or payload["provider_error_type"] != MODEL_PROVIDER_ERROR_TYPE
        or payload["response_error"] is not None
        or payload["invocation_id"] != facts.child_model_invocation_id
        or payload["selected_provider_id"] != turn.selection.model_provider_id
        or payload["selected_provider_plugin_id"] != turn.selection.model_provider_plugin_id
        or payload["selected_model_id"] != turn.selection.model_id
    ):
        return None
    return provider_failure_code_or_none(payload["provider_error_reason"])


def _turn_has_complete_failed_run_provenance(turn: AgentSessionTurnView) -> bool:
    return (
        type(turn) is AgentSessionTurnView
        and turn.state == "failed"
        and turn.reason_code == _BOUND_MODEL_FAILED_REASON
        and all(
            type(value) is str and bool(value)
            for value in (
                turn.agent_run_invocation_id,
                turn.job_id,
                turn.run_id,
                turn.move_id,
            )
        )
    )


__all__ = (
    "provider_failure_code_from_validated_agent_run_facts",
    "read_agent_session_turn_provider_failure_code",
)
