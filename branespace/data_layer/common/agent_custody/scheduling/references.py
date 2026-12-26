"""Canonical proof for live and retired scheduling references on the caller's session."""

from branespace.kernel.domain.agents.scheduling.records import Schedule, ScheduleConflict
from branespace.kernel.domain.agents.scheduling.references import (
    require_conversation_reference,
    require_turn_reference,
)


def verified_conversation(refs, session_id, record):
    if record is None:
        raise ScheduleConflict("Scheduled conversation reference is missing.")
    tombstone = refs._deletion(session_id) if record["deletion_event_id"] else None
    require_conversation_reference(
        record,
        creation=refs.events.get_event(record["creation_event_id"]),
        tombstone=tombstone,
        ownership=None
        if tombstone is None
        else refs.events.get_event(tombstone["ownership_event_id"]),
        deletion=None
        if tombstone is None
        else refs.events.get_event(tombstone["deletion_event_id"]),
    )
    return record


def require_reference(refs, value, *, turn_query):
    session_id = value.conversation_id if type(value) is Schedule else value.session_id
    if session_id is None:
        return False
    conversation = refs.conversation(session_id)
    deleted = conversation["deletion_event_id"] is not None
    if type(value) is not Schedule:
        if deleted and value.state in {"claimed", "running"}:
            raise ScheduleConflict("An active occurrence cannot reference a deleted conversation.")
        if value.turn_id is not None:
            record = refs._row(turn_query, (value.turn_id,))
            if record is None:
                raise ScheduleConflict("Scheduled turn reference is missing.")
            require_turn_reference(
                record,
                conversation,
                accepted=refs.events.get_event(record["accepted_event_id"]),
                deletion=refs.events.get_event(record["deletion_event_id"]) if deleted else None,
            )
    return deleted
