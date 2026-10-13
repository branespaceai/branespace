"""Streaming native inventories; canonical lifecycle checks precede omission."""

from contextlib import closing
from itertools import chain, groupby

from branespace.data_layer.sqlserver.database.event_queries import identity_key, identity_match
from branespace.data_layer.sqlserver.database.statements import iter_rows, rows
from branespace.data_layer.sqlserver.substrate.events import _event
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
        f"SELECT * FROM events WHERE event_type=%(kind)s AND {identity_match('input_id')} ORDER BY sequence",
        {"kind": INPUT_EVENT, "input_id": input_id},
    )


def candidate_inputs(connection, *, session_id=None, active=True):
    query = (
        f"WITH facts AS (SELECT events.*, "
        f"{identity_key('input_id')}"
        f" AS candidate_input_id FROM events WHERE event_type=%(kind)s), candidates AS (SELECT "
        f"candidate_input_id AS input_id FROM facts WHERE (%(session_id)s IS NULL OR "
        f"{identity_match('session_id')}"
        f") UNION SELECT input_id FROM conversation_pending_inputs WHERE %(session_id)s IS NULL "
        f"OR session_id=%(session_id)s) SELECT c.input_id AS candidate_id,p.latest_event_id AS "
        f"projected_event_id, "
        f"""{", ".join(f'p."{field.upper()}" AS projected_{field}' for field in _FIELDS)}"""
        f", e.* FROM candidates c LEFT JOIN facts e ON e.candidate_input_id=c.input_id LEFT "
        f"JOIN conversation_pending_inputs p ON p.input_id=c.input_id ORDER BY "
        f"c.input_id,e.sequence"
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
        f"WITH facts AS (SELECT events.*, "
        f"{identity_key('attempt_id')}"
        f" AS candidate_attempt_id FROM events WHERE event_type=%(kind)s), candidates AS "
        f"(SELECT candidate_attempt_id AS attempt_id FROM facts WHERE "
        f"{identity_match('session_id')}"
        f" UNION SELECT attempt_id FROM conversation_routing_attempts WHERE "
        f"conversation_id=%(session_id)s) SELECT c.attempt_id AS candidate_id,e.*, "
        f"{', '.join('p.' + field + ' AS projected_' + field for field in ROUTE_FIELDS)}"
        f" FROM candidates c LEFT JOIN facts e ON e.candidate_attempt_id=c.attempt_id LEFT JOIN "
        f"conversation_routing_attempts p ON p.attempt_id=c.attempt_id ORDER BY "
        f"c.attempt_id,e.sequence"
    )
    return iter_rows(connection, query, {"kind": ROUTING_ATTEMPT_EVENT, "session_id": session_id})


def latest_route_ids(connection, session_id):
    return rows(
        connection,
        (
            f"WITH canonical AS (SELECT "
            f"{identity_key('attempt_id')}"
            f" AS attempt_id FROM events WHERE event_type=%(kind)s AND "
            f"{identity_match('session_id')}"
            f" ORDER BY sequence DESC OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY), projected AS "
            f"(SELECT r.attempt_id FROM conversation_routing_attempts r LEFT JOIN events e ON "
            f"e.id=r.latest_event_id WHERE r.conversation_id=%(session_id)s ORDER BY "
            f"COALESCE(e.sequence,9223372036854775807) DESC OFFSET 0 ROWS FETCH NEXT 1 ROWS "
            f"ONLY) SELECT attempt_id FROM canonical UNION SELECT attempt_id FROM projected"
        ),
        {"kind": ROUTING_ATTEMPT_EVENT, "session_id": session_id},
    )
