"""Validate conversation metadata projections against their canonical facts."""

from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_ARCHIVED_EVENT_TYPE,
    AGENT_SESSION_RENAMED_EVENT_TYPE,
    AGENT_SESSION_RESTORED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnValidationError,
    validate_session_title,
)


def require_conversation_metadata(record, *, creation, latest_field_events):
    if creation is None or creation.id != record.source_event_id:
        raise AgentSessionTurnValidationError("Conversation creation fact is unavailable.")
    latest = creation
    title, archived, revision = None, False, 1
    for event in latest_field_events:
        if (
            event is None
            or event.source != AGENT_SESSION_TURN_EVENT_SOURCE
            or event.payload.get("session_id") != record.conversation_id
            or type(event.payload.get("schema_version")) is not int
            or event.payload["schema_version"] != 1
            or event.sequence <= creation.sequence
            or type(event.payload.get("previous_revision")) is not int
            or event.payload["previous_revision"] < 1
        ):
            raise AgentSessionTurnValidationError(
                "Session metadata canonical facts are inconsistent."
            )
        if event.event_type == AGENT_SESSION_RENAMED_EVENT_TYPE:
            title = validate_session_title(event.payload.get("title"))
        elif event.event_type in {
            AGENT_SESSION_ARCHIVED_EVENT_TYPE,
            AGENT_SESSION_RESTORED_EVENT_TYPE,
        }:
            archived = event.event_type == AGENT_SESSION_ARCHIVED_EVENT_TYPE
            if event.payload.get("archived") is not archived:
                raise AgentSessionTurnValidationError("Session archive fact is inconsistent.")
        else:
            raise AgentSessionTurnValidationError("Session metadata event type is inconsistent.")
        if event.sequence > latest.sequence:
            latest, revision = event, event.payload["previous_revision"] + 1
    if (
        record.title_override != title
        or record.archived is not archived
        or record.session_revision != revision
        or record.metadata_event_id != latest.id
        or record.metadata_event_sequence != latest.sequence
    ):
        raise AgentSessionTurnValidationError(
            "Session metadata projection differs from canonical facts."
        )
