"""One fresh canonical head and projection cut for an OAuth registration slot.

Historical provenance is acquired separately. This query never memoizes the
current choice, and retains the same bounded predecessor evidence as the native
readers. Scalar head keys precede event payload joins on all five engines.
"""

from contextlib import closing
from functools import lru_cache
from itertools import islice

from branespace.kernel.ports.external_authorizations.registrations import (
    RegistrationPersistenceUnavailable,
)
from branespace.kernel.ports.external_authorizations.selections import (
    RegistrationSelectionUnavailable,
)
from branespace.kernel.services.connections.oauth._journals.registration_events import (
    REGISTRATION_EVENTS,
)
from branespace.kernel.services.connections.oauth._journals.selection_events import (
    SELECTION_EVENTS,
)

from .input_query import _bounded, _constant
from .selection_history import _bind, _rows

_EVENT = ("id", "sequence", "event_type", "actor_id", "source", "payload_json", "created_at")


def slot_pointer(slot, event_id):
    return (
        slot.slot_digest,
        slot.revision,
        None if slot.current is None else slot.current.registration_id,
        None if slot.current is None else slot.current.record_digest,
        event_id,
    )


def _definition(kind):
    if kind == "registration":
        table, identity = "external_authorization_registration_slots", "registration_id"
        events, maximum, unavailable = REGISTRATION_EVENTS, 3, RegistrationPersistenceUnavailable
    elif kind == "selection":
        table, identity = "external_authorization_registration_selection_slots", "selection_id"
        events, maximum, unavailable = SELECTION_EVENTS, 2, RegistrationSelectionUnavailable
    else:
        raise ValueError("Unknown OAuth slot kind")
    columns = ("slot_digest", "revision", identity, "record_digest", "last_event_id")
    return table, columns, events, maximum, unavailable


@lru_cache(maxsize=10)
def _query(kind, dialect):
    """Compile only fixed SQL, never user data or an authority result."""
    table, columns, events, maximum, unavailable = _definition(kind)

    def bind(name):
        return _bind(dialect, name)

    parameters = {}
    choices = []
    for index, value in enumerate(events):
        name = f"current_slot_kind_{index}"
        parameters[name] = value
        choices.append(bind(name))
    heads = _bounded(
        "SELECT id FROM events WHERE oauth_slot_digest="
        + bind("current_slot")
        + " AND event_type IN ("
        + ",".join(choices)
        + ") ORDER BY sequence DESC",
        maximum,
        dialect,
    )
    sql = (
        "WITH current_slot_key AS ("
        + _constant("SELECT " + bind("current_slot") + " AS slot_digest", dialect)
        + "),current_slot_head_keys AS ("
        + heads
        + ") SELECT "
        + ",".join("p." + name + " AS slot_" + name for name in columns)
        + ","
        + ",".join("e." + name + " AS event_" + name for name in _EVENT)
        + " FROM current_slot_key k LEFT JOIN "
        + table
        + " p ON p.slot_digest=k.slot_digest "
        "LEFT JOIN current_slot_head_keys h ON 1=1 LEFT JOIN events e ON e.id=h.id "
        "ORDER BY e.sequence DESC"
    )
    return sql, tuple(parameters.items()), columns, maximum, unavailable


def read_current_slot(store, slot_digest, *, kind, dialect, event):
    """Read exact current facts, including an empty slot and its projection hole."""
    sql, constants, columns, maximum, unavailable = _query(kind, dialect)
    parameters = dict(constants) | {"current_slot": slot_digest}
    with closing(_rows(store._connection, sql, parameters, dialect)) as records:
        result = tuple(islice(records, maximum + 1))
    return _decode(result, columns, maximum, unavailable, event)


@lru_cache(maxsize=5)
def _pair_query(dialect):
    """Bound both current slots before joining any canonical event payload."""
    parameters, selectors, heads = {}, [], []
    for kind in ("registration", "selection"):
        _, _, events, maximum, _ = _definition(kind)
        slot = _bind(dialect, "current_pair_" + kind)
        selectors.append(_constant(f"SELECT '{kind}' AS slot_kind,{slot} AS slot_digest", dialect))
        choices = []
        for index, event_type in enumerate(events):
            name = f"current_pair_{kind}_{index}"
            parameters[name] = event_type
            choices.append(_bind(dialect, name))
        heads.append(
            f"{kind}_head_keys AS ("
            + _bounded(
                "SELECT id FROM events WHERE oauth_slot_digest="
                + slot
                + " AND event_type IN ("
                + ",".join(choices)
                + ") ORDER BY sequence DESC",
                maximum,
                dialect,
            )
            + ")"
        )
    common = ("slot_digest", "revision", "record_digest", "last_event_id")
    statement = (
        "WITH current_pair_slots AS ("
        + " UNION ALL ".join(selectors)
        + "),"
        + ",".join(heads)
        + ",current_pair_heads AS ("
        "SELECT 'registration' AS slot_kind,id FROM registration_head_keys UNION ALL "
        "SELECT 'selection' AS slot_kind,id FROM selection_head_keys) SELECT k.slot_kind,"
        + ",".join(
            "CASE WHEN k.slot_kind='registration' THEN r."
            + name
            + " ELSE s."
            + name
            + " END AS slot_"
            + name
            for name in common
        )
        + ",r.registration_id AS slot_registration_id,s.selection_id AS slot_selection_id,"
        + ",".join("e." + name + " AS event_" + name for name in _EVENT)
        + " FROM current_pair_slots k LEFT JOIN external_authorization_registration_slots r"
        " ON k.slot_kind='registration' AND r.slot_digest=k.slot_digest"
        " LEFT JOIN external_authorization_registration_selection_slots s"
        " ON k.slot_kind='selection' AND s.slot_digest=k.slot_digest"
        " LEFT JOIN current_pair_heads h ON h.slot_kind=k.slot_kind LEFT JOIN events e ON e.id=h.id"
        " ORDER BY k.slot_kind,e.sequence DESC"
    )
    return statement, tuple(parameters.items())


def read_current_slot_pair(
    store, registration_slot_digest, selection_slot_digest, *, dialect, event
):
    """Acquire the two exact requested slots, without substituting either validator."""
    sql, constants = _pair_query(dialect)
    parameters = dict(constants) | {
        "current_pair_registration": registration_slot_digest,
        "current_pair_selection": selection_slot_digest,
    }
    with closing(_rows(store._connection, sql, parameters, dialect)) as records:
        rows = tuple(islice(records, 6))
    if not 2 <= len(rows) <= 5 or any(
        row["slot_kind"] not in ("registration", "selection") for row in rows
    ):
        raise RegistrationSelectionUnavailable
    result = []
    for kind in ("registration", "selection"):
        _, columns, _, maximum, unavailable = _definition(kind)
        result.append(
            _decode(
                tuple(row for row in rows if row["slot_kind"] == kind),
                columns,
                maximum,
                unavailable,
                event,
            )
        )
    return tuple(result)


def _decode(result, columns, maximum, unavailable, event):
    if not result or len(result) > maximum:
        raise unavailable
    pointer_values, observed, seen = None, [], set()
    for row in result:
        pointer = tuple(row["slot_" + name] for name in columns)
        # Distinguish exact native scalar types; bool/int aliases cannot hide
        # an inconsistent repeated projection row from the existing decoder.
        signature = tuple((type(value), value) for value in pointer)
        if pointer_values is None:
            pointer_values = signature
        elif signature != pointer_values:
            raise unavailable
        values = {name: row["event_" + name] for name in _EVENT}
        if values["id"] is None:
            if len(result) != 1 or any(value is not None for value in values.values()):
                raise unavailable
            continue
        fact = event(values)
        if fact.id in seen:
            raise unavailable
        seen.add(fact.id)
        observed.append(fact)
    pointer = dict(zip(columns, (value for _, value in pointer_values), strict=True))
    if pointer["slot_digest"] is None:
        if any(value is not None for value in pointer.values()):
            raise unavailable
        pointer = None
    return tuple(observed), pointer
