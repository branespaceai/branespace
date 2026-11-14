from __future__ import annotations

from contextlib import contextmanager

from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
    JOB_STATE_CHANGED_EVENT_TYPE,
    MOVE_CREATED_EVENT_TYPE,
    MOVE_STATE_CHANGED_EVENT_TYPE,
    RUN_CREATED_EVENT_TYPE,
    RUN_STATE_CHANGED_EVENT_TYPE,
)

_RUNTIME_EVENT_TYPES = frozenset(
    {
        JOB_CREATED_EVENT_TYPE,
        JOB_STATE_CHANGED_EVENT_TYPE,
        RUN_CREATED_EVENT_TYPE,
        RUN_STATE_CHANGED_EVENT_TYPE,
        MOVE_CREATED_EVENT_TYPE,
        MOVE_STATE_CHANGED_EVENT_TYPE,
    }
)


def _disable_event_immutability(connection) -> None:
    connection.execute("DROP TRIGGER IF EXISTS events_no_update")
    connection.execute("DROP TRIGGER IF EXISTS events_no_delete")


@contextmanager
def _rebuild_event_projections(connection):
    """Allow deliberate fixture rewinds while preserving derived FK integrity.

    Production events remain append-only. These tests remove or reorder facts to
    exercise the validator; disposable heads must represent that damaged ledger.
    """
    if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
        raise AssertionError("Adversarial fixture must keep foreign keys enabled")
    for table in ("event_type_heads", "job_event_heads", "agent_relation_targets"):
        connection.execute("DELETE FROM " + table)
    try:
        yield
    finally:
        connection.execute(
            "INSERT INTO event_type_heads "
            "SELECT event_type,MAX(sequence) FROM events GROUP BY event_type"
        )
        connection.execute(
            "INSERT INTO job_event_heads SELECT j.id,j.job_type,MAX(e.sequence) "
            "FROM jobs j JOIN events e ON json_extract(e.payload_json,'$.job_id')=j.id "
            "WHERE e.source='kernel.runtime' AND e.event_type IN "
            "('kernel.job.created','kernel.job.state_changed') GROUP BY j.id,j.job_type"
        )
        connection.execute(
            "INSERT INTO agent_relation_targets SELECT DISTINCT i.value,e.sequence "
            "FROM events e,json_each(e.payload_json) root,"
            "json_each(CASE WHEN root.type='array' THEN root.value ELSE '[]' END) p,"
            "json_each(CASE WHEN p.type='object' THEN p.value ELSE '{}' END) i "
            "WHERE e.event_type='kernel.relation.created' AND EXISTS "
            "(SELECT 1 FROM json_each(e.payload_json) k WHERE k.key='relation_type' "
            "AND k.value='core.move.attempted_model_inference') "
            "AND root.key='participants' AND i.key='target_id' AND i.type='text'"
        )
        if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise AssertionError("Adversarial fixture left a foreign-key violation")


def _delete_fixture_events(connection, event_ids):
    _disable_event_immutability(connection)
    with _rebuild_event_projections(connection):
        connection.executemany(
            "DELETE FROM events WHERE id = ?", ((event_id,) for event_id in event_ids)
        )


def _rewind_completed_to_running(connection, result, *, remove_relation: bool) -> None:
    _disable_event_immutability(connection)
    if remove_relation:
        _remove_move_relations(connection, result.move_id)
    events = SQLiteEventStore(connection).list_events()
    delete_ids = [
        event.id
        for event in events
        if (
            event.event_type == CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
            and event.payload.get("invocation_id") == result.agent_run_invocation_id
        )
        or (
            event.event_type in _RUNTIME_EVENT_TYPES
            and event.payload.get("from_state") == "running"
            and event.payload.get("to_state") == "completed"
            and any(
                event.payload.get(field) == value
                for field, value in (
                    ("job_id", result.job_id),
                    ("run_id", result.run_id),
                    ("move_id", result.move_id),
                )
            )
        )
    ]
    _delete_fixture_events(connection, delete_ids)
    connection.execute("UPDATE jobs SET state = 'running' WHERE id = ?", (result.job_id,))
    connection.execute("UPDATE runs SET state = 'running' WHERE id = ?", (result.run_id,))
    connection.execute("UPDATE moves SET state = 'running' WHERE id = ?", (result.move_id,))


def _move_relations(connection, move_id: str):
    return SQLiteRelationStore(connection).list_relations_for_target_by_types(
        target_type="move",
        target_id=move_id,
        relation_types=(AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,),
        limit=100,
    )


def _remove_move_relations(connection, move_id: str) -> None:
    _disable_event_immutability(connection)
    relations = _move_relations(connection, move_id)
    for relation in relations:
        connection.execute("DELETE FROM relations WHERE id = ?", (relation.id,))
        _delete_fixture_events(connection, (relation.source_event_id,))
