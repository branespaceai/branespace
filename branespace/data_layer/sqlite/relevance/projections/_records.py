from __future__ import annotations

import sqlite3

from branespace.data_layer.common.relevance.current.projection_records import (
    COLUMN_NAMES as COLUMN_NAMES,
)
from branespace.data_layer.common.relevance.current.projection_records import (
    COLUMNS,
    coordination_record_from_row,
)
from branespace.data_layer.common.relevance.current.projection_records import (
    QUALIFIED_COLUMNS as QUALIFIED_COLUMNS,
)
from branespace.data_layer.sqlite.serialization.json_codec import decode_json
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionValidationError,
)
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)


def record_from_row(row: sqlite3.Row) -> RelevanceHostProjectionCoordinationRecord:
    return coordination_record_from_row(row, decode_json=decode_json)


def list_unresolved_operational_records(
    connection: sqlite3.Connection, *, after_job_id: str = "", limit: int = 100
) -> tuple[RelevanceHostProjectionCoordinationRecord, ...]:
    """Only exact unresolved operation facts; never infer failures from queued work."""
    if type(after_job_id) is not str or type(limit) is not int or not 1 <= limit <= 100:
        raise RelevanceHostProjectionValidationError("operational reconciliation page is invalid")
    rows = connection.execute(
        f"""
        SELECT {COLUMNS}
        FROM relevance_host_projection_coordination
        WHERE job_id > ?
            AND NOT EXISTS (
                SELECT 1 FROM relevance_host_projection_abandonments AS abandoned
                WHERE abandoned.job_id = relevance_host_projection_coordination.job_id
            )
            AND (lifecycle_state = 'outcome_unknown'
                 OR (lifecycle_state = 'active' AND inflight_operation_id IS NOT NULL))
        ORDER BY job_id
        LIMIT ?
        """,
        (after_job_id, limit),
    ).fetchall()
    return tuple(record_from_row(row) for row in rows)
