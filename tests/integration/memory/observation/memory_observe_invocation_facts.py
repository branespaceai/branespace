from __future__ import annotations

import json
import unittest
from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.migrations import (
    connect_plugin_database,
    plugin_database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_EVENT_SOURCE,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.models.model_embedding_invocations import (
    MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
    MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from tests.support.memory.operations.operation_plans import (
    PROVIDER_ONE_PLUGIN_ID,
)

from .memory_observe_invocation_runtime import _Fixture


def _all_events(fixture: _Fixture):
    with closing(connect_database(database_path(fixture.app_home))) as connection:
        return SQLiteEventStore(connection).list_events()


def _memory_events(fixture: _Fixture):
    return tuple(
        event
        for event in _all_events(fixture)
        if event.event_type
        in {
            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
        }
        and event.source == MEMORY_OPERATION_EVENT_SOURCE
    )


def _memory_outcome(fixture: _Fixture):
    outcomes = tuple(
        event
        for event in _memory_events(fixture)
        if event.event_type == MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE
    )
    if len(outcomes) != 1:
        raise AssertionError(f"expected one Memory outcome fact, got {len(outcomes)}")
    return outcomes[0]


def _relevant_facts(fixture: _Fixture):
    relevant_types = {
        MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
        MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
        MODEL_INVOCATION_STARTED_EVENT_TYPE,
        MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
        MODEL_INVOCATION_FAILED_EVENT_TYPE,
        MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
        MODEL_EMBEDDING_STARTED_EVENT_TYPE,
        MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
        MODEL_EMBEDDING_FAILED_EVENT_TYPE,
        MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE,
    }
    return tuple(event for event in _all_events(fixture) if event.event_type in relevant_types)


def _inference_event_types(fixture: _Fixture) -> tuple[str, ...]:
    inference_types = {
        MODEL_INVOCATION_STARTED_EVENT_TYPE,
        MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
        MODEL_INVOCATION_FAILED_EVENT_TYPE,
        MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    }
    return tuple(
        event.event_type for event in _all_events(fixture) if event.event_type in inference_types
    )


def _embedding_event_types(fixture: _Fixture) -> tuple[str, ...]:
    embedding_types = {
        MODEL_EMBEDDING_STARTED_EVENT_TYPE,
        MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
        MODEL_EMBEDDING_FAILED_EVENT_TYPE,
        MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE,
    }
    return tuple(
        event.event_type for event in _all_events(fixture) if event.event_type in embedding_types
    )


def _memory_provider_calls(fixture: _Fixture) -> tuple[dict[str, object], ...]:
    return _json_lines(fixture.memory_call_log_path)


def _inference_calls(fixture: _Fixture) -> tuple[dict[str, object], ...]:
    return _json_lines(fixture.inference_call_log_path)


def _embedding_calls(fixture: _Fixture) -> tuple[dict[str, object], ...]:
    return _json_lines(fixture.embedding_call_log_path)


def _json_lines(path: Path) -> tuple[dict[str, object], ...]:
    if not path.exists():
        return ()
    return tuple(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines())


def _private_rows(fixture: _Fixture) -> tuple[tuple[str], ...]:
    database_file = plugin_database_path(
        fixture.app_home,
        plugin_id=PROVIDER_ONE_PLUGIN_ID,
    )
    if not database_file.exists():
        return ()
    with closing(connect_plugin_database(database_file)) as connection:
        rows = connection.execute(
            "SELECT disposition FROM observed_items ORDER BY observation_id"
        ).fetchall()
    return tuple((row[0],) for row in rows)


def _private_payloads(fixture: _Fixture) -> tuple[tuple[str], ...]:
    database_file = plugin_database_path(
        fixture.app_home,
        plugin_id=PROVIDER_ONE_PLUGIN_ID,
    )
    with closing(connect_plugin_database(database_file)) as connection:
        rows = connection.execute(
            "SELECT payload_text FROM observed_items ORDER BY observation_id"
        ).fetchall()
    return tuple((row[0],) for row in rows)


if __name__ == "__main__":
    unittest.main()
