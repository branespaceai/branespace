"""Private conversation admission and terminal evidence on the supplied Core store."""

from dataclasses import dataclass

from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    parse_model_invocation_terminal_payload,
)
from branespace.kernel.ports.substrate.events import EventReadError

from ..messages.commands import ConversationCommandError
from ..messages.queries import QUERY_ERRORS
from ..messages.storage import require_owned_conversation


@dataclass(frozen=True)
class TerminalModelFact:
    event_id: str
    event_type: str


def conversation_history(provider, conversation_id):
    try:
        with provider.session(readonly=True) as session, session.read_snapshot():
            require_owned_conversation(session, conversation_id)
            return session.history.current()
    except (EventReadError, *QUERY_ERRORS):
        raise ConversationCommandError("Private conversation is unavailable.") from None


def event_head(provider, conversation_id, history):
    try:
        with provider.session(readonly=True) as session, session.read_snapshot():
            session.history.require_current(history)
            require_owned_conversation(session, conversation_id)
            return session.events.head_sequence()
    except (EventReadError, *QUERY_ERRORS):
        raise ConversationCommandError("Conversation storage is unavailable.") from None


def terminal_model_fact(provider, history, *, invocation_id, after_sequence):
    try:
        with provider.session(readonly=True) as session, session.read_snapshot():
            session.history.require_current(history)
            events = session.events.list_events_by_type(
                event_types=(
                    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                    MODEL_INVOCATION_FAILED_EVENT_TYPE,
                ),
                invocation_id=invocation_id,
                after_sequence=after_sequence,
                limit=2,
            )
            if len(events) != 1:
                return None
            event = events[0]
            payload = parse_model_invocation_terminal_payload(event.payload)
            expected = (
                "completed"
                if event.event_type == MODEL_INVOCATION_COMPLETED_EVENT_TYPE
                else "failed"
            )
            if (
                event.source != MODEL_INVOCATION_EVENT_SOURCE
                or payload["invocation_id"] != invocation_id
                or payload["terminal_state"] != expected
            ):
                return None
            return TerminalModelFact(event.id, event.event_type)
    except (ValueError, EventReadError, *QUERY_ERRORS):
        return None
