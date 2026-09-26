"""Best-effort notices for exact, already committed owner completion facts.

These adapters neither execute nor reconcile work. A crash or unavailable inbox
can lose delivery after the owner commits; publication never retries the effect.
Re-observing the same owner fact uses the same immutable notification identity.
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

from branespace.app.services.governance.notifications.publication import publish_core_notification
from branespace.data_layer.sqlite.agents.conversation_turns.store import (
    SQLiteAgentSessionTurnStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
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


def publish_agent_turn_completion(app_home: Path, turn_id: str) -> None:
    """Observe one terminal turn; never copy request, response, or error text."""
    try:
        with closing(connect_readonly_database(database_path(app_home))) as connection:
            turn = SQLiteAgentSessionTurnStore(connection).get(turn_id)
            if turn is None or turn.state not in _TURN_NOTICES:
                return
            event_type, title, body, severity = _TURN_NOTICES[turn.state]
            event = SQLiteEventStore(connection).get_event(turn.latest_event_id)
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
        publish_core_notification(
            app_home,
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
        )
    except Exception:
        # The owner outcome is already committed. Notice failure must not turn
        # it into a failure or make a worker repeat its model/tool effects.
        return


def publish_index_completion(app_home: Path, job_id: str) -> None:
    """Publish only a completed host-local Job with an exact promoted generation."""
    try:
        with closing(connect_readonly_database(database_path(app_home))) as connection:
            record = SQLiteRelevanceHostProjectionCoordinationStore(connection).get(job_id)
            job = SQLiteRuntimeStore(connection).get_job(job_id)
            if (
                record is None
                or record.promotion is None
                or record.promotion.promoted_at is None
                or job is None
                or job.job_type != RELEVANCE_HOST_PROJECTION_JOB_TYPE
                or job.state is not JobState.COMPLETED
            ):
                return
            terminal_events = tuple(
                event
                for event in SQLiteEventStore(connection).list_events_for_job_or_run(
                    job_id=job_id, run_id=job_id
                )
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
            app_home,
            source_id="relevance.host_local.index",
            source_key=f"{job_id}:{event.id}",
            title="Local index updated",
            body="Local indexing completed for the recorded source revision.",
            severity="success",
            evidence=(
                NotificationEvidence(RelationTargetType.JOB, job_id),
                NotificationEvidence(RelationTargetType.EVENT, event.id),
            ),
        )
    except Exception:
        # A missing notice never changes promotion, Job state, or maintenance
        # scheduling, and cannot authorize a second embedding operation.
        return
