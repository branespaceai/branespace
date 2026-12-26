"""Canonical storage history, receipt identity and admission checks for native stores."""

from branespace.kernel.domain.substrate.branes import (
    BRANE_CREATED_EVENT_TYPE,
    BRANE_EVENT_SOURCE,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.storage import (
    CORE_ANCHOR_BRANE_TYPE,
    CORE_ANCHOR_ENROLLED_EVENT,
    CORE_ANCHOR_RELATION,
    CORE_HISTORY_BRANE_TYPE,
    CORE_HISTORY_RELATION,
    CORE_HISTORY_TRANSITION_EVENT,
    CORE_STORE_EVENT_SOURCE,
    CoreAnchorEnrollment,
    CoreHistoryAdmission,
    CoreHistoryTransition,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)


def _parse(event, kind):
    try:
        values = dict(event.payload)
        values["identity"] = CoreStoreIdentity(**values["identity"])
        result = (
            CoreHistoryTransition.from_payload(event.payload)
            if kind is CoreHistoryTransition
            else kind(**values)
        )
        if (
            event.source != CORE_STORE_EVENT_SOURCE
            or event.actor_id != "local.node.operator"
            or result.to_payload() != event.payload
        ):
            raise ValueError
        return result
    except ValueError, TypeError, KeyError:
        raise CoreStorageUnavailable("Core history contradicts canonical provenance.") from None


def _participants(identity, receipt_id):
    return (
        RelationParticipant("store", RelationTargetType.BRANE, identity.store_id, 1),
        RelationParticipant("receipt", RelationTargetType.BRANE, receipt_id, 2),
    )


def _require_history_admission(current, expected_history):
    if expected_history is None:
        if current.anchor_id is not None:
            raise CoreStorageUnavailable("Enrolled storage requires exact history admission.")
    elif type(expected_history) is not CoreHistoryAdmission or current != expected_history:
        raise CoreStorageUnavailable("Core history differs from its admitted history.")


def _inspect_enrolled_history(store, identity, heads, anchors, transitions):
    """Validate a server store's decoded history against the same native heads."""
    anchor = _parse(anchors[0], CoreAnchorEnrollment)
    if anchor.identity != identity:
        raise CoreStorageUnavailable("Core anchor belongs to another initialization.")
    store._projection(
        anchors[0],
        anchor,
        anchor.anchor_id,
        "anchor",
        CORE_ANCHOR_BRANE_TYPE,
        CORE_ANCHOR_RELATION,
    )
    if not transitions:
        if heads["latest_projection"] is not None:
            raise CoreStorageUnavailable("Core history canonical receipt is unavailable.")
        return CoreHistoryAdmission(
            identity,
            identity.history_id,
            anchor_id=anchor.anchor_id,
            anchor_digest=anchor.anchor_digest,
        )
    event = transitions[0]
    value = _parse(event, CoreHistoryTransition)
    if value.identity != identity or (value.anchor_id, value.anchor_digest) != (
        anchor.anchor_id,
        anchor.anchor_digest,
    ):
        raise CoreStorageUnavailable("Core history belongs to another anchor.")
    created_sequence = store._projection(
        event,
        value,
        value.history_id,
        "history",
        CORE_HISTORY_BRANE_TYPE,
        CORE_HISTORY_RELATION,
    )
    indexed_latest = heads["latest_projection"]
    previous_history = (
        identity.history_id
        if len(transitions) == 1
        else _parse(transitions[1], CoreHistoryTransition).history_id
    )
    backup_head = store._events.get_event(value.backup_event_id)
    if (
        indexed_latest is None
        or indexed_latest != event.id
        or value.backup_history_id != previous_history
        or backup_head is None
        or backup_head.sequence != value.backup_event_sequence
        or not anchors[0].sequence <= backup_head.sequence < created_sequence
        or len(transitions) == 2
        and transitions[1].sequence > backup_head.sequence
    ):
        raise CoreStorageUnavailable("Core history backup provenance is inconsistent.")
    return value.admission(event.id, event.sequence)


def _receipt_graph(store, event, receipt_id, brane_type, relation_type):
    brane = store._branes.get_brane(receipt_id)
    created = None if brane is None else store._events.get_event(brane.source_event_id)
    relations = store._relations.list_relations_for_target_by_types(
        target_type="brane", target_id=receipt_id, relation_types=(relation_type,), limit=2
    )
    if (
        brane is None
        or brane.brane_type != brane_type
        or created is None
        or created.event_type != BRANE_CREATED_EVENT_TYPE
        or created.source != BRANE_EVENT_SOURCE
        or created.actor_id != "local.node.operator"
        or created.sequence >= event.sequence
        or created.payload != {"brane_id": receipt_id, "brane_type": brane_type}
        or len(relations) != 1
    ):
        raise CoreStorageUnavailable("Core history canonical graph is unavailable.")
    return created, relations[0]


def _already_enrolled(current, enrollment):
    if current.identity != enrollment.identity:
        raise CoreStorageUnavailable("Core anchor initialization differs.")
    if current.anchor_id is None:
        return False
    if (current.anchor_id, current.anchor_digest) != (
        enrollment.anchor_id,
        enrollment.anchor_digest,
    ):
        raise CoreStorageUnavailable("Core anchor was already enrolled differently.")
    return True


def _publish_anchor(store, enrollment):
    return store._publish(
        enrollment,
        receipt_id=enrollment.anchor_id,
        kind="anchor",
        event_type=CORE_ANCHOR_ENROLLED_EVENT,
        brane_type=CORE_ANCHOR_BRANE_TYPE,
        relation_type=CORE_ANCHOR_RELATION,
    )


def _require_transition_backup(current, transition):
    if (
        current.identity != transition.identity
        or current.history_id != transition.backup_history_id
        or (current.anchor_id, current.anchor_digest)
        != (transition.anchor_id, transition.anchor_digest)
    ):
        raise CoreStorageUnavailable("Restore transition differs from its exact backup history.")


def _publish_transition(store, transition):
    return store._publish(
        transition,
        receipt_id=transition.history_id,
        kind="history",
        event_type=CORE_HISTORY_TRANSITION_EVENT,
        brane_type=CORE_HISTORY_BRANE_TYPE,
        relation_type=CORE_HISTORY_RELATION,
    )


def _append_receipt_events(store, value, receipt_id, event_type, brane_type):
    created = store._events.append(
        event_type=BRANE_CREATED_EVENT_TYPE,
        source=BRANE_EVENT_SOURCE,
        actor_id="local.node.operator",
        payload={"brane_id": receipt_id, "brane_type": brane_type},
    )
    store._branes.create_brane(
        brane_id=receipt_id, brane_type=brane_type, source_event_id=created.id
    )
    return store._events.append(
        event_type=event_type,
        source=CORE_STORE_EVENT_SOURCE,
        actor_id="local.node.operator",
        payload=value.to_payload(),
    )
