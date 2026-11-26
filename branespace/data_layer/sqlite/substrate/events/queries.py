"""Exact SQLite event inventory predicates, preserving canonical decoding."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.kernel.domain.substrate.events import Event, require_non_empty
from branespace.kernel.ports.substrate.events import EVENT_READ_FAILED_REASON, EventReadError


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


def read_latest_event_sequence(path: Path) -> int:
    try:
        connection = connect_readonly_database(path)
        try:
            row = connection.execute(
                """
                SELECT COALESCE(MAX(sequence), 0) AS latest_sequence
                FROM events
                """
            ).fetchone()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise EventReadError(EVENT_READ_FAILED_REASON) from exc
    return int(row["latest_sequence"])


def read_latest_event_sequence_by_types(
    path: Path,
    *,
    event_types: tuple[str, ...],
) -> int:
    """Read only the latest cursor for a closed event-type vocabulary."""

    if not event_types:
        return 0
    normalized_event_types = tuple(
        require_non_empty("event_type", event_type) for event_type in event_types
    )
    placeholders = ", ".join("?" for _ in normalized_event_types)
    try:
        connection = connect_readonly_database(path)
        try:
            row = connection.execute(
                f"""
                SELECT COALESCE(MAX(sequence), 0) AS latest_sequence
                FROM events
                WHERE event_type IN ({placeholders})
                """,
                normalized_event_types,
            ).fetchone()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise EventReadError(EVENT_READ_FAILED_REASON) from exc
    return int(row["latest_sequence"])


def read_latest_plugin_event_sequence_by_types(
    path: Path,
    *,
    event_types: tuple[str, ...],
    plugin_id: str,
) -> int:
    """Read only the latest cursor for one plugin's closed event vocabulary."""

    if not event_types:
        return 0
    normalized_event_types = tuple(
        require_non_empty("event_type", event_type) for event_type in event_types
    )
    normalized_plugin_id = require_non_empty("plugin_id", plugin_id)
    placeholders = ", ".join("?" for _ in normalized_event_types)
    try:
        connection = connect_readonly_database(path)
        try:
            row = connection.execute(
                f"""
                SELECT COALESCE(MAX(sequence), 0) AS latest_sequence
                FROM events
                WHERE event_type IN ({placeholders})
                  AND json_extract(payload_json, '$.plugin_id') = ?
                """,
                (*normalized_event_types, normalized_plugin_id),
            ).fetchone()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise EventReadError(EVENT_READ_FAILED_REASON) from exc
    return int(row["latest_sequence"])


def read_latest_job_event_sequence_by_type(path: Path, *, job_type: str) -> int:
    """Metadata-only invalidation for a concrete job family."""
    try:
        connection = connect_readonly_database(path)
        try:
            row = connection.execute(
                """SELECT COALESCE(MAX(e.sequence), 0) AS latest_sequence
                   FROM events e JOIN jobs j ON j.id = json_extract(e.payload_json, '$.job_id')
                   WHERE e.source = 'kernel.runtime'
                     AND e.event_type IN ('kernel.job.created', 'kernel.job.state_changed')
                     AND j.job_type = ?""",
                (job_type,),
            ).fetchone()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise EventReadError(EVENT_READ_FAILED_REASON) from exc
    return int(row["latest_sequence"])
