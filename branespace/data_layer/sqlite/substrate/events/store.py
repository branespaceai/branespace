from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Mapping
from contextlib import closing, nullcontext
from pathlib import Path
from typing import Any

from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.serialization.json_codec import (
    JsonCodecError,
    decode_json,
    encode_canonical_json,
)
from branespace.kernel.domain.extensions.runtime_artifacts import validate_runtime_artifact_digest
from branespace.kernel.domain.substrate.events import (
    Event,
    EventValidationError,
    require_non_empty,
    validate_decoded_payload,
    validate_event_payload,
    validate_optional_actor_id,
)
from branespace.kernel.ports.substrate.events import (
    EVENT_READ_FAILED_REASON,
    EventReadError,
    EventReadResult,
)


class SQLiteEventStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def head_sequence(self) -> int:
        row = self._connection.execute(
            "SELECT COALESCE(MAX(sequence), 0) AS sequence FROM events"
        ).fetchone()
        return int(row["sequence"])

    def append(
        self,
        *,
        event_type: str,
        actor_id: str | None,
        source: str,
        payload: Mapping[str, Any],
    ) -> Event:
        normalized_event_type = require_non_empty("event_type", event_type)
        normalized_actor_id = validate_optional_actor_id(actor_id)
        normalized_source = require_non_empty("source", source)
        validate_event_payload(normalized_event_type, normalized_source, payload)
        try:
            payload_json = encode_canonical_json(dict(payload))
        except JsonCodecError as exc:
            raise EventValidationError("payload must be JSON-serializable.") from exc
        event_id = str(uuid.uuid4())

        self._connection.execute(
            """
            INSERT INTO events (id, event_type, actor_id, source, payload_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            (event_id, normalized_event_type, normalized_actor_id, normalized_source, payload_json),
        )
        return self._event_by_id(event_id)

    def read_results_after(
        self, *, after_sequence: int, limit: int, event_type: str | None = None
    ) -> tuple[EventReadResult, ...]:
        if type(after_sequence) is not int or not 0 <= after_sequence < 2**63:
            raise ValueError("event sequence boundary is invalid.")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("event read limit is invalid.")
        if event_type is not None and (type(event_type) is not str or not event_type):
            raise ValueError("event type filter is invalid.")
        predicate = " AND event_type = ?" if event_type is not None else ""
        parameters = (
            (after_sequence, event_type, limit)
            if event_type is not None
            else (after_sequence, limit)
        )
        try:
            rows = self._connection.execute(
                "SELECT sequence, id, event_type, actor_id, source, payload_json, created_at "
                "FROM events WHERE sequence > ?" + predicate + " ORDER BY sequence LIMIT ?",
                parameters,
            ).fetchall()
        except sqlite3.Error:
            raise EventReadError(EVENT_READ_FAILED_REASON) from None
        return tuple(_event_read_result_from_row(row) for row in rows)

    def list_events(self) -> tuple[Event, ...]:
        rows = self._connection.execute(
            """
            SELECT sequence, id, event_type, actor_id, source, payload_json, created_at
            FROM events
            ORDER BY sequence
            """
        ).fetchall()
        return tuple(event_from_row(row) for row in rows)

    def list_events_by_type(
        self,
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
        return _events_by_type_from_connection(
            self._connection,
            event_types=event_types,
            limit=limit,
            move_id=move_id,
            invocation_id=invocation_id,
            job_id=job_id,
            run_id=run_id,
            operation_id=operation_id,
            parent_operation_id=parent_operation_id,
            capability_name=capability_name,
            after_sequence=after_sequence,
        )

    def list_events_for_job_or_run(self, *, job_id: str, run_id: str) -> tuple[Event, ...]:
        """Read complete correlated history in sequence order in the caller's snapshot."""
        job_id = require_non_empty("job_id", job_id)
        run_id = require_non_empty("run_id", run_id)
        rows = self._connection.execute(
            """
            SELECT sequence, id, event_type, actor_id, source, payload_json, created_at
            FROM events
            WHERE (json_extract(payload_json, '$.job_id') = ?
                   AND json_type(payload_json, '$.job_id') = 'text')
               OR (json_extract(payload_json, '$.run_id') = ?
                   AND json_type(payload_json, '$.run_id') = 'text')
            ORDER BY sequence
            """,
            (job_id, run_id),
        ).fetchall()
        return tuple(event_from_row(row) for row in rows)

    def list_events_for_run_by_type(
        self, *, run_id: str, event_type: str, limit: int, operation_id: str | None = None
    ) -> tuple[Event, ...]:
        """Bounded exact Run facts, optionally narrowed to one operation."""
        run_id = require_non_empty("run_id", run_id)
        event_type = require_non_empty("event_type", event_type)
        if type(limit) is not int or not 1 <= limit <= 1024:
            raise ValueError("event limit is invalid.")
        if operation_id is not None:
            operation_id = require_non_empty("operation_id", operation_id)
        rows = self._connection.execute(
            """
            SELECT sequence, id, event_type, actor_id, source, payload_json, created_at
            FROM events
            WHERE event_type = ?
              AND json_extract(payload_json, '$.run_id') = ?
              AND json_type(payload_json, '$.run_id') = 'text'
              AND (? IS NULL OR (json_extract(payload_json, '$.operation_id') = ?
                   AND json_type(payload_json, '$.operation_id') = 'text'))
            ORDER BY sequence LIMIT ?
            """,
            (event_type, run_id, operation_id, operation_id, limit),
        ).fetchall()
        return tuple(event_from_row(row) for row in rows)

    def get_event(self, event_id: str) -> Event | None:
        normalized_event_id = require_non_empty("event_id", event_id)
        row = self._connection.execute(
            """
            SELECT sequence, id, event_type, actor_id, source, payload_json, created_at
            FROM events
            WHERE id = ?
            """,
            (normalized_event_id,),
        ).fetchone()
        return None if row is None else event_from_row(row)

    def get_event_at_sequence(self, sequence: int) -> Event | None:
        """Resolve one exact causal revision without loading the event ledger."""
        if type(sequence) is not int or not 1 <= sequence < 2**63:
            raise EventValidationError("event sequence is invalid.")
        row = self._connection.execute(
            "SELECT sequence, id, event_type, actor_id, source, payload_json, created_at "
            "FROM events WHERE sequence = ?",
            (sequence,),
        ).fetchone()
        return None if row is None else event_from_row(row)

    def _event_by_id(self, event_id: str) -> Event:
        event = self.get_event(event_id)
        if event is None:
            raise EventValidationError(f"Event was not persisted: {event_id}")
        return event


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


def read_events_after(
    path: Path,
    *,
    after_sequence: int,
    limit: int,
) -> tuple[Event, ...]:
    try:
        connection = connect_readonly_database(path)
        try:
            rows = connection.execute(
                """
                SELECT sequence, id, event_type, actor_id, source, payload_json, created_at
                FROM events
                WHERE sequence > ?
                ORDER BY sequence
                LIMIT ?
                """,
                (after_sequence, limit),
            ).fetchall()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise EventReadError(EVENT_READ_FAILED_REASON) from exc
    return tuple(event_from_row(row) for row in rows)


def read_event_results_after(
    path: Path,
    *,
    after_sequence: int,
    limit: int,
) -> tuple[EventReadResult, ...]:
    try:
        with closing(connect_readonly_database(path)) as connection:
            results = SQLiteEventStore(connection).read_results_after(
                after_sequence=after_sequence, limit=limit
            )
    except sqlite3.Error:
        raise EventReadError(EVENT_READ_FAILED_REASON) from None
    return results


def read_event_results_by_type_after(
    path: Path,
    *,
    event_type: str,
    after_sequence: int,
    limit: int,
) -> tuple[EventReadResult, ...]:
    normalized_event_type = require_non_empty("event_type", event_type)
    try:
        connection = connect_readonly_database(path)
        try:
            rows = connection.execute(
                """
                SELECT sequence, id, event_type, actor_id, source, payload_json, created_at
                FROM events
                WHERE event_type = ?
                  AND sequence > ?
                ORDER BY sequence
                LIMIT ?
                """,
                (normalized_event_type, after_sequence, limit),
            ).fetchall()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise EventReadError(EVENT_READ_FAILED_REASON) from exc
    return tuple(_event_read_result_from_row(row) for row in rows)


def read_event_result_by_id(path: Path, *, event_id: str) -> EventReadResult | None:
    normalized_event_id = require_non_empty("event_id", event_id)
    try:
        connection = connect_readonly_database(path)
        try:
            row = connection.execute(
                """
                SELECT sequence, id, event_type, actor_id, source, payload_json, created_at
                FROM events
                WHERE id = ?
                """,
                (normalized_event_id,),
            ).fetchone()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise EventReadError(EVENT_READ_FAILED_REASON) from exc
    if row is None:
        return None
    return _event_read_result_from_row(row)


def read_event_results_for_invocation_after(
    path: Path,
    *,
    event_types: tuple[str, ...],
    invocation_id: str,
    after_sequence: int,
) -> tuple[EventReadResult, ...]:
    """Select one invocation before decoding, independent of unrelated traffic."""
    if not event_types:
        return ()
    normalized_types = tuple(require_non_empty("event_type", value) for value in event_types)
    normalized_id = require_non_empty("invocation_id", invocation_id)
    placeholders = ", ".join("?" for _ in normalized_types)
    try:
        with closing(connect_readonly_database(path)) as connection:
            rows = connection.execute(
                f"""
                SELECT sequence, id, event_type, actor_id, source, payload_json, created_at
                FROM events
                WHERE event_type IN ({placeholders}) AND sequence > ?
                  AND CASE WHEN json_valid(payload_json)
                      THEN json_extract(payload_json, '$.invocation_id') END = ?
                ORDER BY sequence
                """,
                (*normalized_types, after_sequence, normalized_id),
            ).fetchall()
    except sqlite3.Error as exc:
        raise EventReadError(EVENT_READ_FAILED_REASON) from exc
    return tuple(_event_read_result_from_row(row) for row in rows)


def read_event_results_by_types_after(
    path: Path,
    *,
    event_types: tuple[str, ...],
    after_sequence: int,
    limit: int,
) -> tuple[EventReadResult, ...]:
    if not event_types:
        return ()
    normalized_event_types = tuple(
        require_non_empty("event_type", event_type) for event_type in event_types
    )
    placeholders = ", ".join("?" for _ in normalized_event_types)
    try:
        connection = connect_readonly_database(path)
        try:
            rows = connection.execute(
                f"""
                SELECT sequence, id, event_type, actor_id, source, payload_json, created_at
                FROM events
                WHERE event_type IN ({placeholders})
                  AND sequence > ?
                ORDER BY sequence
                LIMIT ?
                """,
                (*normalized_event_types, after_sequence, limit),
            ).fetchall()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise EventReadError(EVENT_READ_FAILED_REASON) from exc
    return tuple(_event_read_result_from_row(row) for row in rows)


def read_events_by_type_after(
    path: Path,
    *,
    event_type: str,
    after_sequence: int,
    limit: int,
) -> tuple[Event, ...]:
    normalized_event_type = require_non_empty("event_type", event_type)
    try:
        connection = connect_readonly_database(path)
        try:
            rows = connection.execute(
                """
                SELECT sequence, id, event_type, actor_id, source, payload_json, created_at
                FROM events
                WHERE event_type = ?
                  AND sequence > ?
                ORDER BY sequence
                LIMIT ?
                """,
                (normalized_event_type, after_sequence, limit),
            ).fetchall()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise EventReadError(EVENT_READ_FAILED_REASON) from exc
    return tuple(event_from_row(row) for row in rows)


def read_events_by_type(
    path: Path,
    *,
    event_types: tuple[str, ...],
    connection: sqlite3.Connection | None = None,
) -> tuple[Event, ...]:
    """Join a caller's snapshot when supplied; never close its connection."""
    if not event_types:
        return ()

    try:
        with (
            closing(connect_readonly_database(path))
            if connection is None
            else nullcontext(connection)
        ) as current:
            events = _events_by_type_from_connection(current, event_types=event_types)
    except sqlite3.Error as exc:
        raise EventReadError(EVENT_READ_FAILED_REASON) from exc
    return events


def read_distinct_plugin_runtime_fallback_events(
    path: Path,
    *,
    event_types: tuple[str, ...],
    event_source: str,
    plugin_id: str,
    current_manifest_digest: str,
    limit: int,
    include_scoped: bool = False,
    current_fallback_runtime_artifact_revision: str | None = None,
    connection: sqlite3.Connection | None = None,
) -> tuple[Event, ...]:
    """Read bounded provenance, allowing only an explicitly proved current fallback.

    Without that exact current revision, same-manifest empty declarations remain
    malformed. A scoped provider cannot reinterpret them as whole-runtime proof.
    """

    if not event_types:
        return ()
    normalized_event_types = tuple(
        require_non_empty("event_type", event_type) for event_type in event_types
    )
    normalized_event_source = require_non_empty("event_source", event_source)
    normalized_plugin_id = require_non_empty("plugin_id", plugin_id)
    normalized_current_manifest_digest = require_non_empty(
        "current_manifest_digest",
        current_manifest_digest,
    )
    if type(limit) is not int or limit <= 0 or type(include_scoped) is not bool:
        raise ValueError("limit must be a positive integer.")
    if current_fallback_runtime_artifact_revision is not None:
        if not include_scoped:
            raise ValueError("current fallback evidence requires semantic history inspection.")
        current_fallback_runtime_artifact_revision = validate_runtime_artifact_digest(
            current_fallback_runtime_artifact_revision,
            field_name="current_fallback_runtime_artifact_revision",
        )
    placeholders = ", ".join("?" for _ in normalized_event_types)
    try:
        with (
            closing(connect_readonly_database(path))
            if connection is None
            else nullcontext(connection)
        ) as current:
            rows = current.execute(
                f"""
                WITH source_events AS (
                    SELECT
                        sequence,
                        id,
                        event_type,
                        actor_id,
                        source,
                        payload_json,
                        created_at,
                        json_type(
                            payload_json,
                            '$.runtime_artifact_revision'
                        ) AS runtime_artifact_revision_type,
                        json_extract(
                            payload_json,
                            '$.runtime_artifact_revision'
                        ) AS runtime_artifact_revision,
                        json_type(
                            payload_json,
                            '$.manifest_digest'
                        ) AS manifest_digest_type,
                        json_extract(
                            payload_json,
                            '$.manifest_digest'
                        ) AS manifest_digest,
                        json_type(
                            payload_json,
                            '$.provider_runtime_artifacts'
                        ) AS provider_runtime_artifacts_type,
                        json_array_length(
                            payload_json,
                            '$.provider_runtime_artifacts'
                        ) AS provider_runtime_artifacts_count,
                        (
                            SELECT COUNT(*)
                            FROM json_each(events.payload_json)
                        ) AS top_level_key_count,
                        (
                            SELECT COUNT(DISTINCT entry.key)
                            FROM json_each(events.payload_json) AS entry
                        ) AS distinct_top_level_key_count
                    FROM events
                    WHERE event_type IN ({placeholders})
                      AND source = ?
                ),
                plugin_events AS (
                    SELECT *
                    FROM source_events
                    WHERE EXISTS (
                        SELECT 1
                        FROM json_each(source_events.payload_json) AS entry
                        WHERE entry.key = 'plugin_id'
                          AND entry.type = 'text'
                          AND entry.atom = ?
                    )
                ),
                first_explicit_marker AS (
                    SELECT MIN(sequence) AS sequence
                    FROM plugin_events
                    WHERE provider_runtime_artifacts_type IS NOT NULL
                ),
                canonical_fallback_candidates AS (
                    SELECT
                        *,
                        CASE
                            WHEN provider_runtime_artifacts_type = 'array'
                            THEN 0
                            ELSE 1
                        END AS evidence_priority
                    FROM plugin_events
                    WHERE top_level_key_count = distinct_top_level_key_count
                      AND runtime_artifact_revision_type = 'text'
                      AND length(runtime_artifact_revision) = 71
                      AND substr(runtime_artifact_revision, 1, 7) = 'sha256:'
                      AND substr(runtime_artifact_revision, 8)
                          NOT GLOB '*[^0-9a-f]*'
                      AND manifest_digest_type = 'text'
                      AND length(manifest_digest) = 71
                      AND substr(manifest_digest, 1, 7) = 'sha256:'
                      AND substr(manifest_digest, 8) NOT GLOB '*[^0-9a-f]*'
                      AND (manifest_digest <> ? OR (
                          ? = 1 AND provider_runtime_artifacts_type = 'array'
                          AND provider_runtime_artifacts_count > 0
                      ))
                      AND (
                          (
                              provider_runtime_artifacts_type = 'array'
                              AND (provider_runtime_artifacts_count = 0 OR ? = 1)
                          )
                          OR (
                              provider_runtime_artifacts_type IS NULL
                              AND sequence < (
                                  SELECT sequence FROM first_explicit_marker
                              )
                          )
                      )
                ),
                ranked_candidates AS (
                    SELECT
                        *,
                        ROW_NUMBER() OVER (
                            PARTITION BY runtime_artifact_revision,
                                CASE WHEN ? = 1 THEN json_extract(
                                    payload_json, '$.provider_runtime_artifacts'
                                ) ELSE '' END
                            ORDER BY evidence_priority, sequence
                        ) AS candidate_rank
                    FROM canonical_fallback_candidates
                ),
                malformed_witness AS (
                    SELECT *
                    FROM plugin_events
                    WHERE (
                        top_level_key_count <> distinct_top_level_key_count
                        OR (
                            provider_runtime_artifacts_type IS NULL
                            AND sequence >= (
                                SELECT sequence FROM first_explicit_marker
                            )
                        )
                        OR runtime_artifact_revision_type NOT IN ('text', 'null')
                        OR (
                            runtime_artifact_revision_type = 'text'
                            AND (
                                length(runtime_artifact_revision) <> 71
                                OR substr(runtime_artifact_revision, 1, 7) <> 'sha256:'
                                OR substr(runtime_artifact_revision, 8)
                                    GLOB '*[^0-9a-f]*'
                            )
                        )
                        OR (
                            runtime_artifact_revision_type = 'text'
                            AND length(runtime_artifact_revision) = 71
                            AND substr(
                                runtime_artifact_revision,
                                1,
                                7
                            ) = 'sha256:'
                            AND substr(runtime_artifact_revision, 8)
                                NOT GLOB '*[^0-9a-f]*'
                            AND (
                                manifest_digest_type IS NULL
                                OR manifest_digest_type <> 'text'
                                OR length(manifest_digest) <> 71
                                OR substr(manifest_digest, 1, 7) <> 'sha256:'
                                OR substr(manifest_digest, 8) GLOB '*[^0-9a-f]*'
                                OR (
                                    provider_runtime_artifacts_type IS NOT NULL
                                    AND provider_runtime_artifacts_type <> 'array'
                                )
                                OR (
                                    manifest_digest = ?
                                    AND (
                                        provider_runtime_artifacts_type IS NULL
                                        OR (
                                            provider_runtime_artifacts_type = 'array'
                                            AND provider_runtime_artifacts_count = 0
                                            AND NOT (? IS NOT NULL
                                                AND runtime_artifact_revision = ?)
                                        )
                                    )
                                )
                            )
                        )
                    )
                    ORDER BY sequence
                    LIMIT 1
                ),
                bounded_results AS (
                    SELECT
                        sequence,
                        id,
                        event_type,
                        actor_id,
                        source,
                        payload_json,
                        created_at
                    FROM ranked_candidates
                    WHERE candidate_rank = 1
                    ORDER BY sequence
                    LIMIT ?
                )
                SELECT
                    sequence,
                    id,
                    event_type,
                    actor_id,
                    source,
                    payload_json,
                    created_at,
                    1 AS is_malformed_witness
                FROM malformed_witness
                UNION ALL
                SELECT
                    sequence,
                    id,
                    event_type,
                    actor_id,
                    source,
                    payload_json,
                    created_at,
                    0 AS is_malformed_witness
                FROM bounded_results
                ORDER BY sequence
                """,
                (
                    *normalized_event_types,
                    normalized_event_source,
                    normalized_plugin_id,
                    normalized_current_manifest_digest,
                    int(include_scoped),
                    int(include_scoped),
                    int(include_scoped),
                    normalized_current_manifest_digest,
                    current_fallback_runtime_artifact_revision,
                    current_fallback_runtime_artifact_revision,
                    limit,
                ),
            ).fetchall()
    except sqlite3.Error as exc:
        raise EventReadError(EVENT_READ_FAILED_REASON) from exc
    if any(row["is_malformed_witness"] != 0 for row in rows):
        raise EventReadError(EVENT_READ_FAILED_REASON)
    return tuple(event_from_row(row) for row in rows)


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
    return tuple(event_from_row(row) for row in rows)


def event_from_row(row: sqlite3.Row) -> Event:
    try:
        payload = validate_decoded_payload(decode_json(row["payload_json"]))
    except JsonCodecError as exc:
        raise EventValidationError("payload must decode from valid JSON.") from exc
    return Event(
        sequence=row["sequence"],
        id=row["id"],
        event_type=row["event_type"],
        actor_id=row["actor_id"],
        source=row["source"],
        payload=payload,
        created_at=row["created_at"],
    )


def _event_read_result_from_row(row: sqlite3.Row) -> EventReadResult:
    try:
        event = event_from_row(row)
    except EventValidationError as exc:
        return EventReadResult(
            sequence=row["sequence"],
            event_id=row["id"],
            event_type=row["event_type"],
            created_at=row["created_at"],
            event=None,
            error=_bounded_event_read_error(str(exc)),
        )
    return EventReadResult(
        sequence=event.sequence,
        event_id=event.id,
        event_type=event.event_type,
        created_at=event.created_at,
        event=event,
        error=None,
    )


def _bounded_event_read_error(error: str) -> str:
    stripped = error.strip()
    if not stripped:
        return "event row could not be materialized."
    if len(stripped) <= 200:
        return stripped
    return stripped[:197].rstrip() + "..."
