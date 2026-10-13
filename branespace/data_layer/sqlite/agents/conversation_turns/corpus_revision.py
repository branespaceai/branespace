"""Atomic, content-free watermarks for disposable conversation projections."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.substrate.events.store import (
    EVENT_READ_FAILED_REASON,
    EventReadError,
)
from branespace.kernel.domain.substrate.events import require_non_empty


def read_corpus_revision_watermarks(
    path: Path,
    *,
    event_types: tuple[str, ...],
    feedback_event_type: str,
    projection_job_type: str,
) -> tuple[int, int]:
    try:
        with closing(connect_readonly_database(path)) as connection:
            return corpus_revision_watermarks(
                connection,
                event_types=event_types,
                feedback_event_type=feedback_event_type,
                projection_job_type=projection_job_type,
            )
    except sqlite3.Error as exc:
        raise EventReadError(EVENT_READ_FAILED_REASON) from exc


def corpus_revision_watermarks(
    connection: sqlite3.Connection,
    *,
    event_types: tuple[str, ...],
    feedback_event_type: str,
    projection_job_type: str,
) -> tuple[int, int]:
    """Return (overall, non-feedback) from one SQLite statement snapshot.

    Separate connection reads could misclassify a concurrent deletion followed
    by feedback as feedback-only. The aggregate and its partition must share
    one snapshot, even when their event sequences are far apart.
    """
    normalized = tuple(require_non_empty("event_type", value) for value in event_types)
    placeholders = ", ".join("?" for _ in normalized)
    feedback_event_type = require_non_empty("feedback_event_type", feedback_event_type)
    projection_job_type = require_non_empty("projection_job_type", projection_job_type)
    try:
        row = connection.execute(
            f"""
                SELECT
                    (SELECT COALESCE(MAX(sequence), 0) FROM events
                     WHERE event_type IN ({placeholders})) AS corpus_revision,
                    (SELECT COALESCE(MAX(sequence), 0) FROM events
                     WHERE event_type = ?) AS feedback_revision,
                    (SELECT COALESCE(MAX(e.sequence), 0)
                     FROM events e
                     JOIN jobs j ON j.id = json_extract(e.payload_json, '$.job_id')
                     WHERE e.source = 'kernel.runtime'
                       AND e.event_type IN ('kernel.job.created', 'kernel.job.state_changed')
                       AND j.job_type = ?) AS projection_revision
                """,
            (*normalized, feedback_event_type, projection_job_type),
        ).fetchone()
    except sqlite3.Error as exc:
        raise EventReadError(EVENT_READ_FAILED_REASON) from exc
    non_feedback = max(int(row["corpus_revision"]), int(row["projection_revision"]))
    return max(non_feedback, int(row["feedback_revision"])), non_feedback
