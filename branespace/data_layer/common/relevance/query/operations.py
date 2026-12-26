"""Storage checks and values shared by native relevance query operations."""

from branespace.kernel.domain.relevance.query_history import invalid_query_history
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationRecord,
    RelevanceQueryOperationState,
    RelevanceQueryOperationValidationError,
)
from branespace.kernel.ports.relevance.relevance_queries import (
    RelevanceQueryOperationConflict,
    RelevanceQueryOperationStore,
)

COLUMNS = """
operation_id, operation_nonce, operation_kind, runtime_generation, route_key_digest,
operation_route_digest, source_plugin_id, authority_id, caller_plugin_id,
purpose_id, focus_digest, authority_scope_digest, state, failure_code,
created_at, updated_at, nonce_consumed_at, terminal_at, focus_session_id, availability_proven,
provider_plugin_id
"""
COMPACT_COLUMNS = COLUMNS.strip().replace("\n", " ")
SELECT_OPERATION = f"SELECT {COMPACT_COLUMNS} FROM relevance_query_operations"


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


def recover_pending_operations(
    store: RelevanceQueryOperationStore, *, runtime_generation: str, now: str
) -> tuple[int, int]:
    """Record the previous runtime's absence inside the caller's mutation, without redispatch."""
    prepared, unknown = 0, 0
    while records := store.list_prior_runtime_pending(runtime_generation=runtime_generation):
        for record in records:
            before_dispatch = record.state is RelevanceQueryOperationState.PREPARED
            store.terminalize(
                operation_id=record.operation_id,
                expected_state=record.state,
                terminal_state=RelevanceQueryOperationState.FAILED
                if before_dispatch
                else RelevanceQueryOperationState.OUTCOME_UNKNOWN,
                failure_code="relevance.runtime_restarted",
                now=now,
            )
            prepared += int(before_dispatch)
            unknown += int(not before_dispatch)
    return prepared, unknown


def pending_records(
    store: RelevanceQueryOperationStore, identities: tuple[str, ...]
) -> tuple[RelevanceQueryOperationRecord, ...]:
    if any(type(identity) is not str for identity in identities):
        invalid_query_history()
    records = tuple(store.get(identity) for identity in identities)
    if any(record is None for record in records):
        invalid_query_history()
    return records
