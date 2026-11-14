"""Exact SQLite event inventory predicates, preserving canonical decoding."""

import sqlite3

from branespace.kernel.domain.substrate.events import Event, require_non_empty


def _events_by_type_from_connection(
    connection: sqlite3.Connection,
    *,
    event_types: tuple[str, ...],
    limit: int | None = None,
    move_id: str | None = None,
    invocation_id: str | None = None,
    job_id: str | None = None,
    run_id: str | None = None,
    operation_id: str | None = None,
    parent_operation_id: str | None = None,
    capability_name: str | None = None,
    after_sequence: int | None = None,
) -> tuple[Event, ...]:
    from .store import _decode_event_row

    if limit is not None and (type(limit) is not int or not 1 <= limit <= 10001):
        raise ValueError("event inventory limit is invalid.")
    predicates, arguments = [], list(event_types)
    for field, value in (
        ("move_id", move_id),
        ("invocation_id", invocation_id),
        ("job_id", job_id),
        ("run_id", run_id),
        ("operation_id", operation_id),
        ("parent_operation_id", parent_operation_id),
        ("capability_name", capability_name),
    ):
        if value is not None:
            require_non_empty(field, value)
            predicates.append(
                f" AND json_type(payload_json, '$.{field}') = 'text'"
                f" AND json_extract(payload_json, '$.{field}') = ?"
            )
            arguments.append(value)
    if after_sequence is not None:
        if type(after_sequence) is not int or not 0 <= after_sequence < 2**63:
            raise ValueError("event sequence boundary is invalid.")
        predicates.append(" AND sequence > ?")
        arguments.append(after_sequence)
    if not event_types:
        return ()
    for event_type in event_types:
        require_non_empty("event_type", event_type)

    placeholders = ", ".join("?" for _ in event_types)
    rows = connection.execute(
        f"""
        SELECT sequence, id, event_type, actor_id, source, payload_json, created_at
        FROM events
        WHERE event_type IN ({placeholders})
        """
        + "".join(predicates)
        + " ORDER BY sequence"
        + (" LIMIT ?" if limit is not None else ""),
        arguments if limit is None else (*arguments, limit),
    ).fetchall()
    return tuple(_decode_event_row(row) for row in rows)
