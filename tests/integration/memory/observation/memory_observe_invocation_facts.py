from __future__ import annotations

import json
import unittest
from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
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


def _corpus_rows(fixture: _Fixture) -> tuple[tuple[str], ...]:
    if (fixture.app_home / "data" / "plugins").exists():
        raise AssertionError("Memory observation created a private database")
    with closing(connect_database(database_path(fixture.app_home))) as connection:
        rows = connection.execute(
            "SELECT o.disposition FROM memory_corpus_observations o "
            "JOIN memory_corpus_scopes s ON s.scope_key=o.scope_key "
            "WHERE s.plugin_id=? ORDER BY o.observation_id",
            (PROVIDER_ONE_PLUGIN_ID,),
        ).fetchall()
    return tuple((row[0],) for row in rows)


def _corpus_payloads(fixture: _Fixture) -> tuple[tuple[str], ...]:
    with closing(connect_database(database_path(fixture.app_home))) as connection:
        rows = connection.execute(
            "SELECT r.proposition_text FROM memory_corpus_revisions r "
            "JOIN memory_corpus_scopes s ON s.scope_key=r.scope_key "
            "WHERE s.plugin_id=? ORDER BY r.observation_id,r.proposition_ordinal",
            (PROVIDER_ONE_PLUGIN_ID,),
        ).fetchall()
    return tuple((row[0],) for row in rows)


if __name__ == "__main__":
    unittest.main()
