"""Storage checks and values shared by native relevance query operations."""

from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationRecord,
    RelevanceQueryOperationState,
    RelevanceQueryOperationValidationError,
)
from branespace.kernel.ports.relevance.relevance_queries import RelevanceQueryOperationConflict


def creation_values(candidate: RelevanceQueryOperationRecord) -> tuple[str | None, ...]:
    return (
        candidate.operation_id,
        candidate.operation_nonce,
        candidate.operation_kind.value,
        candidate.runtime_generation,
        candidate.route_key_digest,
        candidate.operation_route_digest,
        candidate.source_plugin_id,
        candidate.authority_id,
        candidate.caller_plugin_id,
        candidate.purpose_id,
        candidate.focus_digest,
        candidate.created_at,
        candidate.updated_at,
        candidate.focus_session_id,
        candidate.provider_plugin_id,
    )


def terminal_states(
    expected_state: RelevanceQueryOperationState,
    terminal_state: RelevanceQueryOperationState,
    failure_code: str | None,
    availability_proven: bool,
) -> tuple[RelevanceQueryOperationState, RelevanceQueryOperationState]:
    expected = RelevanceQueryOperationState(expected_state)
    terminal = RelevanceQueryOperationState(terminal_state)
    if type(availability_proven) is not bool or (
        availability_proven and terminal is not RelevanceQueryOperationState.SUCCEEDED
    ):
        raise RelevanceQueryOperationValidationError(
            "availability proof requires a successful query operation."
        )
    if terminal is RelevanceQueryOperationState.SUCCEEDED:
        if expected is not RelevanceQueryOperationState.IN_FLIGHT or failure_code is not None:
            raise RelevanceQueryOperationValidationError(
                "successful relevance terminalization is invalid."
            )
    elif terminal is RelevanceQueryOperationState.FAILED:
        if expected is not RelevanceQueryOperationState.PREPARED or failure_code is None:
            raise RelevanceQueryOperationValidationError(
                "failed relevance terminalization is invalid."
            )
    elif terminal in {
        RelevanceQueryOperationState.OUTCOME_UNKNOWN,
        RelevanceQueryOperationState.RESPONSE_REJECTED,
    }:
        if expected is not RelevanceQueryOperationState.IN_FLIGHT or failure_code is None:
            raise RelevanceQueryOperationValidationError(
                "dispatched unsuccessful relevance terminalization is invalid."
            )
    else:
        raise RelevanceQueryOperationValidationError("terminal_state must be terminal.")
    return expected, terminal


def terminal_replay(
    replay: RelevanceQueryOperationRecord | None,
    terminal: RelevanceQueryOperationState,
    failure_code: str | None,
    availability_proven: bool,
) -> RelevanceQueryOperationRecord:
    if replay is not None and (
        replay.state is terminal
        and replay.failure_code == failure_code
        and replay.availability_proven is availability_proven
    ):
        return replay
    raise RelevanceQueryOperationConflict(
        "relevance query terminalization lost its operation fence."
    )
