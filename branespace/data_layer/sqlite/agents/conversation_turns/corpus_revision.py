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
    connection, *, event_types, feedback_event_type, projection_job_type
) -> tuple[int, int]:
    from branespace.data_layer.common.agent_custody.context_currentness.corpus_revision import (
        read_watermarks,
    )

    try:
        return read_watermarks(
            connection,
            dialect="sqlite",
            event_types=event_types,
            feedback_event_type=feedback_event_type,
            projection_job_type=projection_job_type,
        )
    except sqlite3.Error as exc:
        raise EventReadError(EVENT_READ_FAILED_REASON) from exc
