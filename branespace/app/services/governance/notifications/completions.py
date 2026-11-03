"""Best-effort notices for exact, already committed owner completion facts.

These adapters neither execute nor reconcile work. A crash or unavailable inbox
can lose delivery after the owner commits; publication never retries the effect.
Re-observing the same owner fact uses the same immutable notification identity.
"""

from __future__ import annotations

from contextlib import contextmanager

from branespace.app.services.governance.notifications.publication import publish_core_notification
from branespace.app.services.governance.notifications.storage import (
    require_local_notification_scope,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE,
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AGENT_SESSION_TURN_FAILED_EVENT_TYPE,
    AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
    AgentSessionTurnState,
)
from branespace.kernel.domain.extensions.runtime import (
    JOB_STATE_CHANGED_EVENT_TYPE,
    RUNTIME_EVENT_SOURCE,
    JobState,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
)
from branespace.kernel.domain.substrate.branes import RelationTargetType
from branespace.kernel.domain.substrate.notifications import NotificationEvidence
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider

_TURN_NOTICES = {
    AgentSessionTurnState.COMPLETED: (
        AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
        "Agent turn completed",
        "The Agent response is available in its conversation.",
        "success",
    ),
    AgentSessionTurnState.FAILED: (
        AGENT_SESSION_TURN_FAILED_EVENT_TYPE,
        "Agent turn failed",
        "The Agent turn ended without a conversation response. Inspect the turn for details.",
        "error",
    ),
    AgentSessionTurnState.CANCELLED: (
        AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE,
        "Agent turn cancelled",
        "The conversation turn is cancelled. This does not undo earlier effects.",
        "info",
    ),
    AgentSessionTurnState.OUTCOME_UNKNOWN: (
        AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
        "Agent turn outcome is unknown",
        "The turn's outcome could not be confirmed. Inspect its existing work before retrying.",
        "warning",
    ),
}


def publish_agent_turn_completion(
    turn_id: str, *, storage_provider: ConversationStorageProvider, expected_history=None
) -> None:
    """Observe one terminal turn; never copy request, response, or error text."""
    try:
        provider = storage_provider
        with provider.session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.require_current(
                storage.admitted_history if expected_history is None else expected_history
            )
            principal = require_local_notification_scope(storage)
            turn = storage.turns.get(turn_id)
            if turn is None or turn.state not in _TURN_NOTICES:
                return
            if storage.conversations.get_private_session(turn.conversation_id, principal) is None:
                return
            event_type, title, body, severity = _TURN_NOTICES[turn.state]
            event = storage.events.get_event(turn.latest_event_id)
            if (
                event is None
                or event.source != AGENT_SESSION_TURN_EVENT_SOURCE
                or event.event_type != event_type
                or event.sequence != turn.latest_event_sequence
                or event.payload.get("turn_id") != turn.turn_id
                or event.payload.get("conversation_id") != turn.conversation_id
                or event.payload.get("previous_revision") != turn.revision - 1
            ):
                return
            storage.history.require_current(history)
        publish_core_notification(
            source_id="agent.conversation.turn",
            source_key=f"{turn.turn_id}:{event.id}",
            title=title,
            body=body,
            severity=severity,
            evidence=(
                NotificationEvidence(RelationTargetType.BRANE, turn.conversation_id),
                NotificationEvidence(RelationTargetType.BRANE, turn.turn_id),
                NotificationEvidence(RelationTargetType.EVENT, event.id),
            ),
            storage_provider=provider,
            expected_history=history,
        )
    except Exception:
        # The owner outcome is already committed. Notice failure must not turn
        # it into a failure or make a worker repeat its model/tool effects.
        return


@contextmanager
def _index_completion_storage(storage_provider, expected_history):
    with storage_provider.session(readonly=True) as session, session.read_snapshot():
        history = session.history.require_current(expected_history)
        require_local_notification_scope(session)
        yield session.relevance_projections, session.runtime, session.events, history
        session.history.require_current(history)


def publish_index_completion(
    job_id: str, *, storage_provider: ConversationStorageProvider, expected_history=None
) -> None:
    """Publish only a completed host-local Job with an exact promoted generation."""
    from branespace.app.services.relevance.sources.storage import require_relevance_storage_provider

    try:
        storage_provider = require_relevance_storage_provider(storage_provider)
        with _index_completion_storage(storage_provider, expected_history) as owners:
            projections, runtime, events, history = owners
            record = projections.get(job_id)
            job = runtime.get_job(job_id)
            if (
                record is None
                or record.promotion is None
                or record.promotion.promoted_at is None
                or job is None
                or job.job_type != RELEVANCE_HOST_PROJECTION_JOB_TYPE
                or job.state is not JobState.COMPLETED
            ):
                return
            # A valid Job has at most QUEUED -> RUNNING -> terminal. Observe
            # one extra transition to reject ambiguous/corrupt history without
            # materializing every Run, Move and indexing-progress event.
            transitions = events.list_events_by_type(
                event_types=(JOB_STATE_CHANGED_EVENT_TYPE,), job_id=job_id, limit=3
            )
            if len(transitions) > 2:
                return
            terminal_events = tuple(
                event
                for event in transitions
                if event.source == RUNTIME_EVENT_SOURCE
                and event.event_type == JOB_STATE_CHANGED_EVENT_TYPE
                and event.payload.get("job_id") == job_id
                and event.payload.get("from_state") == JobState.RUNNING.value
                and event.payload.get("to_state") == JobState.COMPLETED.value
            )
            if len(terminal_events) != 1:
                return
            event = terminal_events[0]
        publish_core_notification(
            source_id="relevance.host_local.index",
            source_key=f"{job_id}:{event.id}",
            title="Local index updated",
            body="Local indexing completed for the recorded source revision.",
            severity="success",
            storage_provider=storage_provider,
            expected_history=history,
            evidence=(
                NotificationEvidence(RelationTargetType.JOB, job_id),
                NotificationEvidence(RelationTargetType.EVENT, event.id),
            ),
        )
    except Exception:
        # A missing notice never changes promotion, Job state, or maintenance
        # scheduling, and cannot authorize a second embedding operation.
        return
