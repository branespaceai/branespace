"""Canonical input histories for scoped and incremental queue inventories."""

from contextlib import closing
from itertools import chain, groupby

from branespace.data_layer.common.transactions.phase import observed_current_history
from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_EVENT,
    INPUT_SOURCE,
    PendingInput,
    PendingInputConflict,
    require_personal_input_facts,
)

_FIELDS = tuple(PendingInput.__dataclass_fields__)
_FACT_HISTORY = SQLiteHistoryReader.fact_history


def _rows(cursor):
    while batch := cursor.fetchmany(100):
        yield from batch


def _candidate_inputs(
    connection,
    history,
    *,
    session_id=None,
    active=True,
    scope=None,
    work_only=False,
    input_ids=None,
):
    # Terminal omission needs the same lifecycle proof as a direct read. Select
    # all canonical session memberships so a moved head cannot hide its origin.
    if input_ids is None:
        query = (
            "WITH candidates AS (SELECT json_extract(payload_json, '$.input_id') AS input_id FROM events "
            "WHERE event_type = ?"
        )
        arguments = [INPUT_EVENT]
        if session_id is not None:
            query += " AND json_extract(payload_json, '$.session_id') = ?"
            arguments.append(session_id)
        query += " UNION SELECT input_id FROM conversation_pending_inputs"
        if session_id is not None:
            query += " WHERE session_id = ?"
            arguments.append(session_id)
    else:
        query = "WITH candidates AS (" + " UNION ALL ".join(
            "SELECT ? AS input_id" for _ in input_ids
        )
        arguments = list(input_ids)
    query += (
        ") SELECT c.input_id AS candidate_id, p.latest_event_id AS projected_event_id, "
        + ", ".join("p." + field + " AS projected_" + field for field in _FIELDS)
        + ", e.* FROM candidates c LEFT JOIN events e ON e.event_type = ? "
        "AND json_extract(e.payload_json, '$.input_id') = c.input_id "
        "LEFT JOIN conversation_pending_inputs p ON p.input_id = c.input_id "
        "ORDER BY c.input_id, e.sequence"
    )
    arguments.append(INPUT_EVENT)
    current = (
        observed_current_history(history, scope=scope)
        if type(history) is SQLiteHistoryReader
        and getattr(history.fact_history, "__func__", None) is _FACT_HISTORY
        else None
    )
    with closing(connection.execute(query, arguments)) as cursor:
        for identity, grouped in groupby(_rows(cursor), key=lambda row: row["candidate_id"]):
            first = next(grouped)
            if (
                active
                and (
                    first["projected_state"] in {"completed", "removed"}
                    or work_only
                    and first["projected_state"] == "held"
                )
                and first["source"] == INPUT_SOURCE
                and first["actor_id"] == "local.node.operator"
            ):
                record = PendingInput(**{field: first["projected_" + field] for field in _FIELDS})

                events = (event_from_row(row) for row in chain((first,), grouped))
                created, latest = require_personal_input_facts(record, events)
                # Both endpoints came from the canonical stream above. The
                # stage already checked the current history and its last
                # transition; only an older interval needs another lookup.
                if current is None or created.sequence < (current.transition_sequence or 0):
                    history.fact_history(
                        created.sequence, last_sequence=latest.sequence, scope=scope
                    )
                if (
                    first["projected_event_id"] != latest.id
                    or record.input_id != identity
                    or (session_id is not None and record.session_id != session_id)
                ):
                    raise PendingInputConflict("Personal input inventory is unavailable.")
                continue
            yield identity
