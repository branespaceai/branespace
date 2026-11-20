"""Read-only, content-free context progress from canonical operation/turn facts."""

from dataclasses import asdict

from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.compaction import CompactionProgress
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_EVENT_SOURCE,
    CONTEXT_OPERATION_STARTED,
    CONTEXT_OPERATION_STATUS,
    context_operation_status,
)

from .journal import ContextJournal


def turn_context_progress(session, principal, turn):
    return _context_progress(
        session,
        principal,
        parent_id=turn.turn_id,
        parent_field="turn_id",
        conversation_id=turn.conversation_id,
        state=turn.state.value,
        terminal_at=turn.terminal_at or turn.updated_at,
    )


def routing_context_progress(session, principal, attempt):
    return _context_progress(
        session,
        principal,
        parent_id=attempt.attempt_id,
        parent_field="routing_attempt_id",
        conversation_id=attempt.session_id,
        state=attempt.state,
    )


def _context_progress(
    session, principal, *, parent_id, parent_field, conversation_id, state, terminal_at=None
):
    session.require_coherent_read()
    after, latest = 0, None
    while True:
        page = session.events.list_events_by_type(
            event_types=(CONTEXT_OPERATION_STARTED,),
            parent_operation_id=parent_id,
            after_sequence=after,
            limit=100,
        )
        if not page:
            break
        latest, after = page[-1], page[-1].sequence
        if len(page) < 100:
            break
    if latest is None:
        return None
    payload = latest.payload
    if (
        latest.source != CONTEXT_EVENT_SOURCE
        or payload.get(parent_field) != parent_id
        or payload["conversation_id"] != conversation_id
    ):
        raise ContextBudgetError("context progress turn binding invalid")
    operation_id = payload["operation_id"]
    journal = ContextJournal(
        storage_provider=None,
        principal=principal,
        conversation_id=conversation_id,
        operation_id=operation_id,
        actor_id=None,
    )
    journal._require_owned(session)
    status = session.events.list_events_by_type(
        event_types=(CONTEXT_OPERATION_STATUS,),
        operation_id=operation_id,
    )
    progress = context_operation_status(status, operation_id) or CompactionProgress(operation_id, "measuring")
    timestamp = status[-1].created_at if status else latest.created_at
    if progress.phase.value in {"measuring", "compacting", "selecting"} and state in {
        "completed",
        "submitted",
        "failed",
        "cancelled",
        "outcome_unknown",
    }:
        # Derive interrupted presentation from canonical terminal turn facts.
        # Reading this state never retries or writes a compaction operation.
        phase, reason = (
            ("cancelled", "cancelled")
            if state == "cancelled"
            else ("outcome_unknown", "outcome_unknown")
            if state == "outcome_unknown"
            else ("interrupted", "process_interrupted")
        )
        progress = CompactionProgress(
            operation_id, phase, reason=reason, revision=progress.revision
        )
        timestamp = terminal_at or timestamp
    return {
        "timestamp": timestamp,
        "progress": {key: value for key, value in asdict(progress).items() if value is not None},
    }
