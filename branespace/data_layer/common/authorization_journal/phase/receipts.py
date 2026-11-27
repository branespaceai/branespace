"""Exact committed refresh event readback, independent of current permission."""

from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)

_EVENT = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")


def query_parts(expected, *, bind, dialect):
    if type(expected) is not Event:
        raise AuthorizationCeremonyUnavailable
    key = (
        "SELECT 'receipt_event' AS record_role,"
        + bind("receipt_event_id")
        + " AS record_key,NULL AS record_position"
    )
    if dialect == "oracle":
        key += " FROM dual"
    return (
        (),
        (key,),
        tuple("receipt_event." + name + " AS receipt_event_" + name for name in _EVENT),
        (
            "LEFT JOIN events receipt_event ON k.record_role='receipt_event' "
            "AND receipt_event.id=k.record_key",
        ),
        {"receipt_event_id": expected.id},
    )


def decode(records, expected, *, event):
    if type(expected) is not Event or len(records) != 1:
        raise AuthorizationCeremonyUnavailable
    (row,) = records
    try:
        actual = event({name: row["receipt_event_" + name] for name in _EVENT})
    except KeyError, TypeError, ValueError:
        raise AuthorizationCeremonyUnavailable from None
    if (row["record_role"], row["record_key"], row["record_position"]) != (
        "receipt_event",
        expected.id,
        None,
    ) or actual != expected:
        raise AuthorizationCeremonyUnavailable
    return actual


def final_event(store, before):
    """Use the existing reducer's actual native event; never invent a receipt."""
    entry = store._projection._entries.get(before.authorization_id)
    if entry is None:
        raise AuthorizationCeremonyUnavailable
    event = entry.reducer.state().previous_event
    if type(event) is not Event:
        raise AuthorizationCeremonyUnavailable
    if (event.id, event.sequence) == (before.last_event_id, before.last_event_sequence):
        return None
    if event.sequence <= before.last_event_sequence:
        raise AuthorizationCeremonyUnavailable
    return event
