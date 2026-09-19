from __future__ import annotations

import unittest
from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)


def assert_no_permission_prompt_events(
    test_case: unittest.TestCase,
    event_type_values: tuple[str, ...],
) -> None:
    prompt_events = tuple(
        event_type
        for event_type in event_type_values
        if (
            "permission_prompt" in event_type
            or "permission.prompt" in event_type
            or "permission.recovery" in event_type
        )
    )
    test_case.assertEqual(prompt_events, ())


def command_idempotency_rows(app_home: Path) -> tuple[dict[str, object], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        rows = connection.execute(
            """
            SELECT state, failure_category, failure_reason, created_at, expires_at
            FROM command_idempotency
            ORDER BY created_at, idempotency_key
            """
        ).fetchall()
    return tuple(dict(row) for row in rows)


def capability_invocation_trace_events(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).list_events_by_type(
            event_types=(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,)
        )


def event_types(app_home: Path) -> tuple[str, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(event.event_type for event in SQLiteEventStore(connection).list_events())
