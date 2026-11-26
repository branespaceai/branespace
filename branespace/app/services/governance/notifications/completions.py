"""Best-effort notices for exact, already committed owner completion facts.

These adapters neither execute nor reconcile work. A crash or unavailable inbox
can lose delivery after the owner commits; publication never retries the effect.
Re-observing the same owner fact uses the same immutable notification identity.
"""

from __future__ import annotations

from branespace.app.services.governance.notifications.storage import (
    notification_service,
    notification_storage,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AGENT_SESSION_TURN_FAILED_EVENT_TYPE,
    AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
    AgentSessionTurnState,
)
from branespace.kernel.domain.substrate.branes import RelationTargetType
from branespace.kernel.domain.substrate.notifications import NotificationDraft, NotificationEvidence
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead
from branespace.kernel.ports.substrate.transactions import atomic_write_command

_TURN_NOTICES = {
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
    turn_id: str,
    *,
    storage_provider: ConversationStorageProvider,
    expected_history=None,
    conversation_id=None,
    observed_state: str | None = None,
) -> None:
    """Skip quiet states before opening the inbox and verify each notice against durable evidence."""
    if observed_state is not None and observed_state not in _TURN_NOTICES:
        return
    try:
        with notification_storage(
            storage_provider,
            expected_history=expected_history,
            publishing=True,
            private_read=PersonalConversationRead(conversation_id, turn_id)
            if conversation_id is not None
            else None,
        ) as (storage, scope, principal):
            acquire = getattr(type(storage.conversations), "get_private_terminal_notice", None)
            current = (
                acquire(
                    storage.conversations,
                    conversation_id,
                    principal,
                    turn_id,
                    turns=storage.turns,
                    events=storage.events,
                )
                if conversation_id is not None and callable(acquire)
                else NotImplemented
            )
            if current is NotImplemented:
                turn = storage.turns.get(turn_id)
                if turn is None or turn.state not in _TURN_NOTICES:
                    return
                if (
                    storage.conversations.get_private_session(turn.conversation_id, principal)
                    is None
                ):
                    return
                event = storage.events.get_event(turn.latest_event_id)
            else:
                turn, event = current
            if turn is None or turn.state not in _TURN_NOTICES:
                return
            event_type, title, body, severity = _TURN_NOTICES[turn.state]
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
            _publish_completion(
                storage,
                scope,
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


def _publish_completion(storage, scope, **notice):
    with atomic_write_command(storage.transactions, scope):
        return notification_service(storage).publish(
            NotificationDraft(source_kind="kernel", **notice),
            scope=scope,
        )
