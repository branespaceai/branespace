"""Streaming queue inventory; canonical lifecycle checks precede omission."""

from itertools import chain, groupby
from uuid import uuid4

from branespace.data_layer.postgresql.substrate.events import _event as event_from_row
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_EVENT,
    INPUT_SOURCE,
    PendingInput,
    PendingInputConflict,
    require_personal_input_facts,
)

_FIELDS = tuple(PendingInput.__dataclass_fields__)


def _rows(cursor):
    while batch := cursor.fetchmany(100):
        yield from batch


def _candidate_inputs(connection, *, session_id=None, active=True):
    # Terminal omission needs the same lifecycle proof as a direct read. Select
    # all canonical session memberships so a moved head cannot hide its origin.
    query = (
        "WITH facts AS MATERIALIZED (SELECT events.*, payload_json::jsonb->>'input_id' "
        'COLLATE "C" AS candidate_input_id '
        "FROM events WHERE event_type = %s), candidates AS ("
        "SELECT candidate_input_id AS input_id FROM facts WHERE 1 = 1"
    )
    arguments = [INPUT_EVENT]
    if session_id is not None:
        query += " AND payload_json::jsonb->>'session_id' COLLATE \"C\" = %s"
        arguments.append(session_id)
    query += " UNION SELECT input_id FROM conversation_pending_inputs"
    if session_id is not None:
        query += " WHERE session_id = %s"
        arguments.append(session_id)
    query += (
        ") SELECT c.input_id AS candidate_id, p.latest_event_id AS projected_event_id, "
        + ", ".join("p." + field + " AS projected_" + field for field in _FIELDS)
        + ", e.* FROM candidates c LEFT JOIN facts e ON e.candidate_input_id = c.input_id "
        "LEFT JOIN conversation_pending_inputs p ON p.input_id = c.input_id "
        "ORDER BY c.input_id NULLS FIRST, e.sequence"
    )
    with connection.cursor(name="personal_inputs_" + uuid4().hex) as cursor:
        cursor.execute(query, arguments)
        for identity, grouped in groupby(_rows(cursor), key=lambda row: row["candidate_id"]):
            first = next(grouped)
            if (
                active
                and first["projected_state"] in {"completed", "removed"}
                and first["source"] == INPUT_SOURCE
                and first["actor_id"] == "local.node.operator"
            ):
                record = PendingInput(**{field: first["projected_" + field] for field in _FIELDS})

                events = (event_from_row(row) for row in chain((first,), grouped))
                _, latest = require_personal_input_facts(record, events)
                if (
                    first["projected_event_id"] != latest.id
                    or record.input_id != identity
                    or (session_id is not None and record.session_id != session_id)
                ):
                    raise PendingInputConflict("Personal input inventory is unavailable.")
                continue
            yield identity
