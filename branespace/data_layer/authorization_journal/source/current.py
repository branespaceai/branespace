"""Validate supplied current-source facts without reading or replaying old history.

Adapters load this bounded evidence in one coherent SQL snapshot. The complete
historical reducer remains the authority for explicit audit and reconstruction.
"""

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    parse_connection_created_payload,
)
from branespace.kernel.domain.tools.remote.sources import (
    REMOTE_SOURCE_EVENT_SOURCE,
    REMOTE_SOURCE_EVENTS,
    CustomRemoteSource,
    CustomRemoteSourceContent,
    replay_remote_source_event,
)
from branespace.kernel.ports.tools.remote_sources import RemoteSourcePersistenceError


def _invalid():
    raise RemoteSourcePersistenceError("remote_source_current_evidence_invalid")


def active_source_event(event):
    """Decode an independently published full-state source event."""
    if (
        event is None
        or (event.source, event.actor_id)
        != (
            REMOTE_SOURCE_EVENT_SOURCE,
            "local.node.operator",
        )
        or event.event_type not in REMOTE_SOURCE_EVENTS[:2]
    ):
        _invalid()
    value = event.payload
    previous = None
    if event.event_type == REMOTE_SOURCE_EVENTS[1]:
        previous = CustomRemoteSource(
            value["source_brane_id"],
            value["expected_revision"],
            "active",
            CustomRemoteSourceContent(value["content"]),
            value["connection_id"],
            value["connection_created_event_id"],
        )
    return replay_remote_source_event(previous, event.event_type, value)


def source_head(events):
    """Check a descending four-event tail, including its immediate revision edge.

    Only disabled then deleted may follow the last complete active publication.
    Four rows therefore include the preceding active publication even in the
    terminal case, independently of the number of older source revisions.
    """
    if not events:
        return None
    if len(events) > 4:
        _invalid()
    current = None
    previous_event = None
    for event in reversed(events):
        if (event.source, event.actor_id) != (REMOTE_SOURCE_EVENT_SOURCE, "local.node.operator"):
            _invalid()
        if previous_event is not None and event.sequence <= previous_event.sequence:
            _invalid()
        current = (
            active_source_event(event)
            if current is None
            else replay_remote_source_event(current, event.event_type, event.payload)
        )
        previous_event = event
    return current


def source_projection(source, latest_event_id, relation_event_id):
    return {
        "source_brane_id": source.source_brane_id,
        "revision": source.revision,
        "state": source.state,
        "content_json": canonical_json_bytes(source.content.payload).decode("utf-8"),
        "content_digest": source.content.digest,
        "connection_id": source.connection_id,
        "connection_created_event_id": source.connection_created_event_id,
        "source_binding_digest": source.binding.digest,
        "source_event_id": latest_event_id,
        "relation_event_id": relation_event_id,
    }


def validate_source_current(
    source_id, projection, head_events, creation, relation_event, connection
):
    """Validate exact current coordinates; all arguments are loaded evidence."""
    current = source_head(head_events)
    if current is None or current.source_brane_id != source_id:
        _invalid()
    initial = active_source_event(creation)
    relation_source = active_source_event(relation_event)
    if (
        creation.event_type != REMOTE_SOURCE_EVENTS[0]
        or initial.source_brane_id != source_id
        or creation.sequence > head_events[-1].sequence
        or (initial.revision == current.revision and creation.id != head_events[0].id)
        or relation_source.source_brane_id != source_id
        or relation_source.relation_digest != current.relation_digest
        or not creation.sequence <= relation_event.sequence <= head_events[0].sequence
        or relation_source.revision > current.revision
        or projection != source_projection(current, head_events[0].id, relation_event.id)
        or connection is None
        or (connection.event_type, connection.source)
        != (
            CONNECTION_CREATED_EVENT_TYPE,
            CONNECTION_EVENT_SOURCE,
        )
        or connection.id != current.connection_created_event_id
        or connection.sequence >= relation_event.sequence
        or parse_connection_created_payload(connection.payload)["connection_id"]
        != current.connection_id
    ):
        _invalid()
    return current
