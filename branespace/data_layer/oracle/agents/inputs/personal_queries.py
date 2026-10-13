"""Streaming native inventories; canonical lifecycle checks precede omission."""

from contextlib import closing
from itertools import chain, groupby

from branespace.data_layer.oracle.database.event_queries import identity_key, identity_match
from branespace.data_layer.oracle.database.statements import iter_rows, rows
from branespace.data_layer.oracle.substrate.events import _event
from branespace.kernel.domain.agents.routing.attempts import ROUTING_ATTEMPT_EVENT
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_EVENT,
    INPUT_SOURCE,
    PendingInput,
    PendingInputConflict,
    require_personal_input_facts,
)

_FIELDS = tuple(PendingInput.__dataclass_fields__)
ROUTE_FIELDS = (
    "attempt_id",
    "conversation_id",
    "request_key_digest",
    "state",
    "revision",
    "turn_id",
    "latest_event_id",
    "payload_json",
)


def input_events(connection, input_id):
    return iter_rows(
        connection,
        "SELECT * FROM events WHERE event_type=:kind AND "
        + identity_match("input_id")
        + " ORDER BY sequence",
        {"kind": INPUT_EVENT, "input_id": input_id},
    )


def candidate_inputs(connection, *, session_id=None, active=True):
    query = (
        "WITH facts AS (SELECT events.*, "
        + identity_key("input_id")
        + " AS candidate_input_id FROM events WHERE event_type=:kind), candidates AS ("
        "SELECT candidate_input_id AS input_id FROM facts WHERE (:session_id IS NULL OR "
        + identity_match("session_id")
        + ") UNION SELECT input_id FROM conversation_pending_inputs "
        "WHERE :session_id IS NULL OR session_id=:session_id) "
        "SELECT c.input_id AS candidate_id,p.latest_event_id AS projected_event_id, "
        + ", ".join(f'p."{field.upper()}" AS projected_{field}' for field in _FIELDS)
        + ", e.* FROM candidates c LEFT JOIN facts e ON e.candidate_input_id=c.input_id "
        "LEFT JOIN conversation_pending_inputs p ON p.input_id=c.input_id "
        "ORDER BY c.input_id NULLS FIRST,e.sequence"
    )
    with closing(
        iter_rows(connection, query, {"kind": INPUT_EVENT, "session_id": session_id})
    ) as stream:
        for identity, grouped in groupby(stream, key=lambda record: record["candidate_id"]):
            first = next(grouped)
            if (
                active
                and first["projected_state"] in {"completed", "removed"}
                and first["source"] == INPUT_SOURCE
                and first["actor_id"] == "local.node.operator"
            ):
                record = PendingInput(**{field: first["projected_" + field] for field in _FIELDS})
                facts = (_event(item) for item in chain((first,), grouped))
                _, latest = require_personal_input_facts(record, facts)
                if (
                    first["projected_event_id"] != latest.id
                    or record.input_id != identity
                    or (session_id is not None and record.session_id != session_id)
                ):
                    raise PendingInputConflict("Personal input inventory is unavailable.")
                continue
            yield identity


def route_rows(connection, session_id):
    query = (
        "WITH facts AS (SELECT events.*, "
        + identity_key("attempt_id")
        + " AS candidate_attempt_id FROM events WHERE event_type=:kind), candidates AS ("
        "SELECT candidate_attempt_id AS attempt_id FROM facts WHERE "
        + identity_match("session_id")
        + " UNION SELECT attempt_id FROM conversation_routing_attempts WHERE conversation_id=:session_id) "
        "SELECT c.attempt_id AS candidate_id,e.*, "
        + ", ".join("p." + field + " AS projected_" + field for field in ROUTE_FIELDS)
        + " FROM candidates c LEFT JOIN facts e ON e.candidate_attempt_id=c.attempt_id "
        "LEFT JOIN conversation_routing_attempts p ON p.attempt_id=c.attempt_id "
        "ORDER BY c.attempt_id NULLS FIRST,e.sequence"
    )
    return iter_rows(connection, query, {"kind": ROUTING_ATTEMPT_EVENT, "session_id": session_id})


def latest_route_ids(connection, session_id):
    return rows(
        connection,
        "WITH canonical AS (SELECT "
        + identity_key("attempt_id")
        + " AS attempt_id FROM events WHERE event_type=:kind AND "
        + identity_match("session_id")
        + " ORDER BY sequence DESC FETCH FIRST 1 ROW ONLY), projected AS ("
        "SELECT r.attempt_id FROM conversation_routing_attempts r LEFT JOIN events e ON e.id=r.latest_event_id "
        "WHERE r.conversation_id=:session_id ORDER BY COALESCE(e.sequence,9223372036854775807) DESC "
        "FETCH FIRST 1 ROW ONLY) SELECT attempt_id FROM canonical UNION SELECT attempt_id FROM projected",
        {"kind": ROUTING_ATTEMPT_EVENT, "session_id": session_id},
    )
