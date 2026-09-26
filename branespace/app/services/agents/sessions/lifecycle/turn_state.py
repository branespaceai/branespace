"""Turn cancellation, failure, and conservative process-loss reconciliation."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import closing
from datetime import datetime
from pathlib import Path

from branespace.app.services.agents.sessions.context.model_lineage import (
    _record_model_input_lineage,
    _validated_model_input_lineage,
)
from branespace.app.services.agents.sessions.contracts.dtos import (
    AgentSessionRecoveryResult,
    AgentSessionTurnCancellationResult,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionConflict,
    AgentSessionError,
    AgentSessionNotFound,
    AgentSessionOutcomeUnknown,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    _SESSION_OPERATION_ERRORS,
    AGENT_SESSION_ACTOR_ID,
    AGENT_SESSION_CANCELLATION_PROFILE_NAMESPACE,
    AGENT_SESSION_TURN_CANCEL_COMMAND,
    _brane_registry,
    _duplicate_invocation_id,
    _idempotency_timestamps,
    _require_claimed_record,
    _require_current_claim,
    _require_current_generation,
    _timestamp_milliseconds,
)
from branespace.app.services.agents.sessions.lifecycle.completion_graph import (
    _record_turn_execution_relation,
)
from branespace.app.services.agents.sessions.projections.queries import _turn_view
from branespace.data_layer.sqlite.agents.conversation_turns.store import (
    SQLiteAgentSessionTurnStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.command_idempotency.store import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import (
    SQLiteUnitOfWork,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_CANCELLATION_REQUESTED_EVENT_TYPE,
    AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AGENT_SESSION_TURN_FAILED_EVENT_TYPE,
    AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
    AgentSessionTurnRecord,
    AgentSessionTurnState,
    turn_event_payload,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
)
from branespace.kernel.services.branes.service import BraneRegistryService


def _cancel_current_turn(
    *,
    registry: BraneRegistryService,
    scope,
    events: SQLiteEventStore,
    turns: SQLiteAgentSessionTurnStore,
    current: AgentSessionTurnRecord,
    timestamp: str,
    agent_run_invocation_id: str | None,
    job_id: str | None,
    run_id: str | None,
    move_id: str | None,
    actor_id: str | None,
) -> AgentSessionTurnRecord:
    if current.state is not AgentSessionTurnState.CANCELLATION_REQUESTED:
        raise AgentSessionConflict("turn cancellation has not been requested.")
    if all(value is not None for value in (job_id, run_id, move_id)):
        _record_turn_execution_relation(
            registry=registry,
            scope=scope,
            turn_id=current.turn_id,
            job_id=job_id,
            run_id=run_id,
            move_id=move_id,
            actor_id=actor_id,
        )
    event = events.append(
        event_type=AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE,
        actor_id=actor_id,
        source=AGENT_SESSION_TURN_EVENT_SOURCE,
        payload=turn_event_payload(
            {
                "turn_id": current.turn_id,
                "conversation_id": current.conversation_id,
                "reason_code": "operator_cancelled",
                "previous_revision": current.revision,
                "dispatched": True,
                "agent_run_invocation_id": agent_run_invocation_id,
                "job_id": job_id,
                "run_id": run_id,
                "move_id": move_id,
            }
        ),
    )
    return turns.mark_cancelled(
        turn_id=current.turn_id,
        expected_revision=current.revision,
        expected_state=AgentSessionTurnState.CANCELLATION_REQUESTED,
        event_id=event.id,
        event_sequence=event.sequence,
        timestamp=timestamp,
        agent_run_invocation_id=agent_run_invocation_id,
        job_id=job_id,
        run_id=run_id,
        move_id=move_id,
    )


def cancel_turn(
    *,
    app_home: Path,
    clock: Callable[[], datetime],
    session_id: str,
    turn_id: str,
    authority_scope: str,
    idempotency_key: str,
    actor_id: str | None,
    origin: str,
    _remote_control=None,
) -> AgentSessionTurnCancellationResult:
    if _remote_control is not None or origin == "remote.channel":
        from branespace.app.services.governance.remote_channels.control import (
            _ChannelControlAdmission,
        )

        if type(_remote_control) is not _ChannelControlAdmission:
            raise AgentSessionUnavailable("remote cancellation authority is unavailable.")
        _remote_control.require_cancel(
            home=app_home,
            session_id=session_id,
            origin=origin,
            actor_id=actor_id,
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
        )
    now_value = clock()
    timestamp = _timestamp_milliseconds(now_value)
    idempotency_now, expires_at = _idempotency_timestamps(now_value)
    scope = CommandIdempotencyScope(
        command_name=AGENT_SESSION_TURN_CANCEL_COMMAND,
        command_origin=origin,
        authority_scope=authority_scope,
        profile_namespace=AGENT_SESSION_CANCELLATION_PROFILE_NAMESPACE,
    )
    digest = command_idempotency_request_digest(
        scope=scope,
        payload={"session_id": session_id, "turn_id": turn_id},
    )
    try:
        with closing(connect_database(database_path(app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            events = SQLiteEventStore(connection)
            idempotency = SQLiteCommandIdempotencyRegistry(connection)
            turns = SQLiteAgentSessionTurnStore(connection)
            with transactions.transaction() as transaction_scope:
                if _remote_control is not None:
                    _remote_control.record(connection, transactions, transaction_scope)
                reservation = idempotency.reserve(
                    scope=scope,
                    idempotency_key=idempotency_key,
                    request_digest=digest,
                    selected_provider_id=None,
                    invocation_id=None,
                    now=idempotency_now,
                    expires_at=expires_at,
                )
                duplicate_id = _duplicate_invocation_id(reservation)
                if duplicate_id is not None:
                    duplicate = turns.get(duplicate_id)
                    if duplicate is None or duplicate.conversation_id != session_id:
                        raise AgentSessionUnavailable(
                            "turn cancellation idempotency record is inconsistent."
                        )
                    return AgentSessionTurnCancellationResult(
                        turn=_turn_view(app_home, duplicate),
                        duplicate=True,
                    )
                if reservation.state is CommandIdempotencyReservationState.CONFLICT:
                    raise AgentSessionConflict(
                        "idempotency key was already used for another turn cancellation."
                    )
                if reservation.state is not CommandIdempotencyReservationState.RESERVED:
                    raise AgentSessionUnavailable("turn cancellation idempotency is unavailable.")
                current = turns.get(turn_id)
                if current is None or current.conversation_id != session_id:
                    raise AgentSessionNotFound("agent session turn was not found.")
                if _remote_control is not None and (
                    current.command_origin != "remote.channel"
                    or current.selection.preset_id != _remote_control.binding.profile_id
                    or current.selection.preset_revision != _remote_control.binding.profile_revision
                ):
                    raise AgentSessionUnavailable("remote cancellation target is unavailable.")
                if current.state in {
                    AgentSessionTurnState.CANCELLATION_REQUESTED,
                    AgentSessionTurnState.CANCELLED,
                }:
                    updated = current
                    trace_event_id = current.latest_event_id
                    trace_event_sequence = current.latest_event_sequence
                elif current.state is AgentSessionTurnState.QUEUED:
                    event = events.append(
                        event_type=AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE,
                        actor_id=actor_id,
                        source=AGENT_SESSION_TURN_EVENT_SOURCE,
                        payload=turn_event_payload(
                            {
                                "turn_id": turn_id,
                                "conversation_id": session_id,
                                "reason_code": "operator_cancelled",
                                "previous_revision": current.revision,
                                "dispatched": False,
                            }
                        ),
                    )
                    updated = turns.mark_cancelled(
                        turn_id=turn_id,
                        expected_revision=current.revision,
                        expected_state=AgentSessionTurnState.QUEUED,
                        event_id=event.id,
                        event_sequence=event.sequence,
                        timestamp=timestamp,
                    )
                    trace_event_id = event.id
                    trace_event_sequence = event.sequence
                elif current.state is AgentSessionTurnState.RUNNING:
                    event = events.append(
                        event_type=AGENT_SESSION_TURN_CANCELLATION_REQUESTED_EVENT_TYPE,
                        actor_id=actor_id,
                        source=AGENT_SESSION_TURN_EVENT_SOURCE,
                        payload=turn_event_payload(
                            {
                                "turn_id": turn_id,
                                "conversation_id": session_id,
                                "reason_code": "operator_cancelled",
                                "previous_revision": current.revision,
                                "generation_id": current.claimed_generation_id,
                            }
                        ),
                    )
                    updated = turns.mark_cancellation_requested(
                        turn_id=turn_id,
                        expected_revision=current.revision,
                        event_id=event.id,
                        event_sequence=event.sequence,
                        timestamp=timestamp,
                    )
                    trace_event_id = event.id
                    trace_event_sequence = event.sequence
                else:
                    raise AgentSessionConflict("only a queued or running turn can be cancelled.")
                idempotency.complete(
                    expected_reservation=reservation.record,
                    scope=scope,
                    idempotency_key=idempotency_key,
                    selected_provider_id=None,
                    invocation_id=turn_id,
                    trace_event_id=trace_event_id,
                    trace_event_sequence=trace_event_sequence,
                    now=idempotency_now,
                )
    except AgentSessionError:
        raise
    except TransactionCommitOutcomeUnknownError as exc:
        raise AgentSessionOutcomeUnknown(
            "turn cancellation outcome is unknown; inspect the turn before retrying."
        ) from exc
    except _SESSION_OPERATION_ERRORS as exc:
        raise AgentSessionUnavailable("durable turn could not be cancelled.") from exc
    return AgentSessionTurnCancellationResult(turn=_turn_view(app_home, updated), duplicate=False)


def settle_requested_cancellation(
    *,
    app_home: Path,
    clock: Callable[[], datetime],
    claimed: AgentSessionTurnRecord,
    generation_id: str,
    agent_run_invocation_id: str | None,
    job_id: str | None,
    run_id: str | None,
    move_id: str | None,
    actor_id: str | None,
) -> AgentSessionTurnRecord | None:
    """Close a requested cancellation after known provider custody settles.

    ``None`` means the exact claim is still running and has not been
    cancelled. A returned record is the current durable terminal or
    cancellation state. This operation never interrupts or rolls back a
    dispatched provider effect.
    """

    _require_claimed_record(claimed, generation_id=generation_id)
    timestamp = _timestamp_milliseconds(clock())
    try:
        with closing(connect_database(database_path(app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            events = SQLiteEventStore(connection)
            registry = _brane_registry(connection, transactions=transactions, events=events)
            turns = SQLiteAgentSessionTurnStore(connection)
            with transactions.transaction() as scope:
                current = turns.get(claimed.turn_id)
                if current is None:
                    raise AgentSessionNotFound("agent session turn was not found.")
                if current.state is AgentSessionTurnState.RUNNING:
                    _require_current_claim(
                        current,
                        claimed=claimed,
                        generation_id=generation_id,
                    )
                    return None
                if current.state is not AgentSessionTurnState.CANCELLATION_REQUESTED:
                    return current
                _require_current_generation(
                    current,
                    claimed=claimed,
                    generation_id=generation_id,
                )
                return _cancel_current_turn(
                    registry=registry,
                    scope=scope,
                    events=events,
                    turns=turns,
                    current=current,
                    timestamp=timestamp,
                    agent_run_invocation_id=agent_run_invocation_id,
                    job_id=job_id,
                    run_id=run_id,
                    move_id=move_id,
                    actor_id=actor_id,
                )
    except AgentSessionError:
        raise
    except TransactionCommitOutcomeUnknownError as exc:
        raise AgentSessionOutcomeUnknown("turn cancellation settlement is unknown.") from exc
    except _SESSION_OPERATION_ERRORS as exc:
        raise AgentSessionUnavailable("turn cancellation could not be settled.") from exc


def fail_turn(
    *,
    app_home: Path,
    clock: Callable[[], datetime],
    claimed: AgentSessionTurnRecord,
    generation_id: str,
    reason_code: str,
    reason: str,
    outcome_unknown: bool,
    agent_run_completed: bool = False,
    agent_run_invocation_id: str | None,
    job_id: str | None,
    run_id: str | None,
    move_id: str | None,
    model_invocation_terminal_event_id: str | None,
    model_input_message_ids: Sequence[str],
    agent_run_authority_scope: str | None,
    actor_id: str | None,
) -> AgentSessionTurnRecord:
    _require_claimed_record(claimed, generation_id=generation_id)
    # Failure to publish a successful Run is a turn failure, not a Run failure.
    expected_run_state = (
        "completed" if agent_run_completed else (None if outcome_unknown else "failed")
    )
    terminal_event_id, lineage_message_ids = _validated_model_input_lineage(
        submitted_message_id=claimed.submitted_message_id,
        terminal_event_id=model_invocation_terminal_event_id,
        history_message_ids=model_input_message_ids,
        terminal_required=False,
    )
    state = (
        AgentSessionTurnState.OUTCOME_UNKNOWN if outcome_unknown else AgentSessionTurnState.FAILED
    )
    event_type = (
        AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE
        if outcome_unknown
        else AGENT_SESSION_TURN_FAILED_EVENT_TYPE
    )
    timestamp = _timestamp_milliseconds(clock())
    try:
        with closing(connect_database(database_path(app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            events = SQLiteEventStore(connection)
            registry = _brane_registry(connection, transactions=transactions, events=events)
            turns = SQLiteAgentSessionTurnStore(connection)
            with transactions.transaction() as scope:
                current = turns.get(claimed.turn_id)
                if current is None:
                    raise AgentSessionNotFound("agent session turn was not found.")
                if current.state not in {
                    AgentSessionTurnState.RUNNING,
                    AgentSessionTurnState.CANCELLATION_REQUESTED,
                }:
                    return current
                _require_current_generation(
                    current,
                    claimed=claimed,
                    generation_id=generation_id,
                )
                if (
                    current.state is AgentSessionTurnState.CANCELLATION_REQUESTED
                    and not outcome_unknown
                ):
                    _record_model_input_lineage(
                        connection=connection,
                        events=events,
                        turns=turns,
                        registry=registry,
                        scope=scope,
                        current=current,
                        claimed=claimed,
                        terminal_event_id=terminal_event_id,
                        message_ids=lineage_message_ids,
                        agent_run_invocation_id=agent_run_invocation_id,
                        job_id=job_id,
                        run_id=run_id,
                        move_id=move_id,
                        agent_run_authority_scope=agent_run_authority_scope,
                        expected_agent_run_state=expected_run_state,
                        actor_id=current.selection.agent_provider_plugin_id,
                    )
                    return _cancel_current_turn(
                        registry=registry,
                        scope=scope,
                        events=events,
                        turns=turns,
                        current=current,
                        timestamp=timestamp,
                        agent_run_invocation_id=agent_run_invocation_id,
                        job_id=job_id,
                        run_id=run_id,
                        move_id=move_id,
                        actor_id=actor_id,
                    )
                _record_model_input_lineage(
                    connection=connection,
                    events=events,
                    turns=turns,
                    registry=registry,
                    scope=scope,
                    current=current,
                    claimed=claimed,
                    terminal_event_id=terminal_event_id,
                    message_ids=lineage_message_ids,
                    agent_run_invocation_id=agent_run_invocation_id,
                    job_id=job_id,
                    run_id=run_id,
                    move_id=move_id,
                    agent_run_authority_scope=agent_run_authority_scope,
                    expected_agent_run_state=expected_run_state,
                    actor_id=current.selection.agent_provider_plugin_id,
                )
                if all(value is not None for value in (job_id, run_id, move_id)):
                    _record_turn_execution_relation(
                        registry=registry,
                        scope=scope,
                        turn_id=current.turn_id,
                        job_id=job_id,
                        run_id=run_id,
                        move_id=move_id,
                        actor_id=actor_id,
                    )
                event = events.append(
                    event_type=event_type,
                    actor_id=actor_id,
                    source=AGENT_SESSION_TURN_EVENT_SOURCE,
                    payload=turn_event_payload(
                        {
                            "turn_id": current.turn_id,
                            "conversation_id": current.conversation_id,
                            "reason_code": reason_code,
                            "agent_run_invocation_id": agent_run_invocation_id,
                            "job_id": job_id,
                            "run_id": run_id,
                            "move_id": move_id,
                            "model_invocation_terminal_event_id": terminal_event_id,
                            "model_input_message_ids": list(lineage_message_ids),
                            "previous_revision": current.revision,
                        }
                    ),
                )
                return turns.mark_terminal(
                    turn_id=current.turn_id,
                    expected_revision=current.revision,
                    state=state,
                    expected_state=current.state,
                    event_id=event.id,
                    event_sequence=event.sequence,
                    reason_code=reason_code,
                    reason=reason,
                    timestamp=timestamp,
                    agent_run_invocation_id=agent_run_invocation_id,
                    job_id=job_id,
                    run_id=run_id,
                    move_id=move_id,
                )
    except AgentSessionError:
        raise
    except TransactionCommitOutcomeUnknownError as exc:
        raise AgentSessionOutcomeUnknown("turn terminal outcome is unknown.") from exc
    except _SESSION_OPERATION_ERRORS as exc:
        raise AgentSessionUnavailable("durable turn could not be terminalized.") from exc


def reconcile_interrupted_turns(
    *, app_home: Path, clock: Callable[[], datetime]
) -> AgentSessionRecoveryResult:
    recovered: list[str] = []
    while True:
        try:
            with closing(connect_database(database_path(app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                events = SQLiteEventStore(connection)
                turns = SQLiteAgentSessionTurnStore(connection)
                with transactions.transaction():
                    running = turns.list_running(limit=100)
                    if not running:
                        break
                    timestamp = _timestamp_milliseconds(clock())
                    for record in running:
                        event = events.append(
                            event_type=AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
                            actor_id=AGENT_SESSION_ACTOR_ID,
                            source=AGENT_SESSION_TURN_EVENT_SOURCE,
                            payload=turn_event_payload(
                                {
                                    "turn_id": record.turn_id,
                                    "conversation_id": record.conversation_id,
                                    "reason_code": "process_generation_lost",
                                    "previous_generation_id": record.claimed_generation_id,
                                    "previous_revision": record.revision,
                                }
                            ),
                        )
                        turns.mark_terminal(
                            turn_id=record.turn_id,
                            expected_revision=record.revision,
                            state=AgentSessionTurnState.OUTCOME_UNKNOWN,
                            expected_state=record.state,
                            event_id=event.id,
                            event_sequence=event.sequence,
                            reason_code="process_generation_lost",
                            reason=(
                                "Core restarted after dispatch; execution outcome cannot be proven."
                            ),
                            timestamp=timestamp,
                            agent_run_invocation_id=record.agent_run_invocation_id,
                            job_id=record.job_id,
                            run_id=record.run_id,
                            move_id=record.move_id,
                        )
                        recovered.append(record.turn_id)
        except TransactionCommitOutcomeUnknownError as exc:
            raise AgentSessionOutcomeUnknown(
                "startup turn reconciliation outcome is unknown."
            ) from exc
        except _SESSION_OPERATION_ERRORS as exc:
            raise AgentSessionUnavailable(
                "interrupted durable turns could not be reconciled."
            ) from exc
    return AgentSessionRecoveryResult(outcome_unknown_turn_ids=tuple(recovered))
