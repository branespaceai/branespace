"""Native historical input inspection for current-history intake selection."""

from contextlib import closing

from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import CAPTURE_EVENT
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_EVENT,
    PendingInput,
    PendingInputConflict,
    require_personal_input_facts,
)
from branespace.kernel.domain.substrate.storage import CORE_HISTORY_TRANSITION_EVENT


def current_personal_inputs(connection, transactions, events, rows):
    """Validate retained personal facts before omitting their old intake ownership.

    Managed captures retain their existing owner validation. Unknown/orphan rows
    remain visible to the ordinary intake validator; SQL never drops them merely
    because a projection claims an older state or points at an older event.
    """
    if (
        connection.execute(
            "SELECT 1 FROM events WHERE event_type = ? LIMIT 1", (CORE_HISTORY_TRANSITION_EVENT,)
        ).fetchone()
        is None
    ):
        return events, rows
    history = SQLiteHistoryReader(connection, transactions)
    current = history.current()
    projections = {row["input_id"]: row for row in rows[1]}
    historical = set()
    for latest in events:
        if latest.event_type != INPUT_EVENT:
            continue
        identity = latest.payload.get("input_id")
        capture = connection.execute(
            "SELECT input_id FROM managed_pending_input_origins WHERE input_id = ? UNION "
            "SELECT json_extract(payload_json, '$.input_id') FROM events "
            "WHERE event_type = ? AND json_extract(payload_json, '$.input_id') = ? LIMIT 1",
            (identity, CAPTURE_EVENT, identity),
        ).fetchone()
        if capture is not None:
            continue
        try:
            record = PendingInput(**dict(latest.payload))
        except TypeError, ValueError:
            raise PendingInputConflict("Personal intake facts are invalid.") from None
        if projections.get(identity) != {**record.payload(), "latest_event_id": latest.id}:
            raise PendingInputConflict("Personal intake projection contradicts canonical facts.")
        with closing(
            connection.execute(
                "SELECT * FROM events WHERE event_type = ? "
                "AND json_extract(payload_json, '$.input_id') = ? ORDER BY sequence",
                (INPUT_EVENT, identity),
            )
        ) as cursor:
            first, last = require_personal_input_facts(
                record, (event_from_row(row) for row in cursor)
            )
        retained = history.fact_history(first.sequence, last_sequence=last.sequence)
        if last.id != latest.id:
            raise PendingInputConflict("Personal intake has conflicting conversation membership.")
        if retained.history_id != current.history_id:
            historical.add(identity)
    return (
        [
            event
            for event in events
            if not (event.event_type == INPUT_EVENT and event.payload.get("input_id") in historical)
        ],
        [rows[0], [row for row in rows[1] if row["input_id"] not in historical], rows[2]],
    )
