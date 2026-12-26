"""Complete canonical provenance for one admitted permanent-exclusion inventory."""

from uuid import UUID, uuid5

from branespace.kernel.domain.agents.sessions.deletion import (
    RESTORED_DELETION_BRANE,
    RESTORED_DELETION_EVENT,
    RESTORED_DELETION_RELATION,
    PermanentDeletionExclusion,
    permanent_exclusions_digest,
)
from branespace.kernel.domain.substrate.branes import (
    BRANE_CREATED_EVENT_TYPE,
    BRANE_EVENT_SOURCE,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.storage import (
    CoreStorageUnavailable,
    storage_payload_digest,
)

_SOURCE = "kernel.storage"


def _identities(history_id, conversation_id):
    brane = str(uuid5(UUID(history_id), "permanent-deletion:" + conversation_id))
    return brane, str(uuid5(UUID(brane), "history-exclusion"))


def _participants(history_id, brane_id):
    return (
        RelationParticipant("history", RelationTargetType.BRANE, history_id, 1),
        RelationParticipant("exclusion", RelationTargetType.BRANE, brane_id, 2),
    )


def verify_exclusions(current, receipts, indexed, *, branes, relations, events):
    selected = []
    for event in receipts:
        payload = event.payload
        if (
            set(payload) != {"schema_version", "history_id", "transition_event_id", "exclusion"}
            or type(payload["schema_version"]) is not int
            or payload["schema_version"] != 1
            or payload["transition_event_id"] != current.transition_event_id
            or event.sequence <= current.transition_sequence
            or event.source != _SOURCE
            or event.actor_id != "local.node.operator"
        ):
            raise CoreStorageUnavailable("Permanent exclusion canonical receipt is invalid.")
        value = PermanentDeletionExclusion.from_payload(payload["exclusion"])
        brane_id, relation_id = _identities(current.history_id, value.deletion.conversation_id)
        selected.append((event, value, brane_id, relation_id))
    values = branes.get_branes(tuple(item[2] for item in selected))
    links = relations.get_relations(tuple(item[3] for item in selected))
    brane_sources = (brane.source_event_id for brane in values if brane is not None)
    sources = tuple(dict.fromkeys((current.transition_event_id, *brane_sources)))
    creations = dict(zip(sources, events.get_events(sources), strict=True))
    transition = creations[current.transition_event_id]
    if transition is None or transition.id != current.transition_event_id:
        raise CoreStorageUnavailable("Permanent exclusion transition is unavailable.")
    result = []
    for (event, value, brane_id, relation_id), brane in zip(selected, values, strict=True):
        relation = links.get(relation_id)
        created = None if brane is None else creations[brane.source_event_id]
        if (
            brane is None
            or brane.id != brane_id
            or brane.brane_type != RESTORED_DELETION_BRANE
            or created is None
            or created.id != brane.source_event_id
            or created.source != BRANE_EVENT_SOURCE
            or created.event_type != BRANE_CREATED_EVENT_TYPE
            or created.actor_id != "local.node.operator"
            or not current.transition_sequence < created.sequence < event.sequence
            or created.payload != {"brane_id": brane_id, "brane_type": RESTORED_DELETION_BRANE}
            or relation is None
            or relation.id != relation_id
            or relation.relation_type != RESTORED_DELETION_RELATION
            or relation.source_event_id != event.id
            or relation.weight != 1.0
            or relation.schema_version != 1
            or relation.participants != _participants(current.history_id, brane_id)
            or indexed.get(value.deletion.conversation_id)
            != {
                "history_id": current.history_id,
                "conversation_id": value.deletion.conversation_id,
                "source_event_id": event.id,
                "payload_digest": storage_payload_digest(value.payload()),
            }
        ):
            raise CoreStorageUnavailable("Permanent exclusion contradicts canonical provenance.")
        result.append(value)
    if permanent_exclusions_digest(result) != transition.payload["exclusions_digest"]:
        raise CoreStorageUnavailable("Permanent exclusion inventory is incomplete.")
    return tuple(sorted(result, key=lambda value: value.deletion.conversation_id))


def require_exclusion_custody(session, scope, *, transition, retention):
    """Match the retained review to the transition in the caller's admitted writer."""
    from branespace.kernel.domain.substrate.storage import CoreRestoreRetention

    session.require_participants(scope)
    current = session.history.current(scope=scope)
    if (
        type(retention) is not CoreRestoreRetention
        or transition.identity != retention.history.identity
        or transition.departed_history_id != retention.history.history_id
        or current.history_id != transition.history_id
        or current.transition_digest != transition.digest
        or (
            transition.backup_history_id,
            transition.backup_event_id,
            transition.backup_event_sequence,
        )
        != (retention.backup_history_id, retention.backup_event_id, retention.backup_event_sequence)
        or (transition.tail_digest, transition.review_digest, transition.exclusions_digest)
        != (retention.tail_digest, retention.review_digest, retention.exclusions_digest)
    ):
        raise CoreStorageUnavailable("Permanent exclusions differ from retained restore custody.")
    return current


def append_exclusion_events(session, current, value, brane_id):
    """Create the exclusion brane and its receipt before the relation and native index."""
    created = session.events.append(
        event_type=BRANE_CREATED_EVENT_TYPE,
        source=BRANE_EVENT_SOURCE,
        actor_id="local.node.operator",
        payload={"brane_id": brane_id, "brane_type": RESTORED_DELETION_BRANE},
    )
    session.branes.create_brane(
        brane_id=brane_id, brane_type=RESTORED_DELETION_BRANE, source_event_id=created.id
    )
    return session.events.append(
        event_type=RESTORED_DELETION_EVENT,
        source=_SOURCE,
        actor_id="local.node.operator",
        payload={
            "schema_version": 1,
            "history_id": current.history_id,
            "transition_event_id": current.transition_event_id,
            "exclusion": value.payload(),
        },
    )
