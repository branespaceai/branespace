from __future__ import annotations

import argparse
import json
import math
import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROOF_JOB_TYPE = "tests.dynamic_agent_callback.job"
PROOF_MOVE_TYPE = "tests.dynamic_agent_callback.move"
PROOF_EVENT_SOURCE = "tests.dynamic_agent_callback"
PROOF_INTENT_EVENT_TYPE = "tests.dynamic_agent_callback.model_intent"
PROOF_COMPLETION_EVENT_TYPE = "tests.dynamic_agent_callback.completed"
PROOF_FAILURE_EVENT_TYPE = "tests.dynamic_agent_callback.failed"
PROOF_RELATION_TYPE = "tests.dynamic_agent_callback.move_model_chain"

PROOF_COMPLETED_REASON = "dynamic callback proof completed."
PROOF_FAILED_REASON = "dynamic callback proof failed."
TEST_DYNAMIC_AGENT_OPERATION_SCOPE_SCHEMA_ID = "tests.dynamic_agent_callback.authority_scope.v1"
MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID = "model.infer.authority_scope.v1"

MODEL_INVOCATION_STARTED_EVENT_TYPE = "kernel.model.invocation.started"
MODEL_INVOCATION_COMPLETED_EVENT_TYPE = "kernel.model.invocation.completed"
MODEL_INVOCATION_FAILED_EVENT_TYPE = "kernel.model.invocation.failed"
MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE = "kernel.model.invocation.response_invalid"
CAPABILITY_INVOCATION_TRACED_EVENT_TYPE = "kernel.capability.invocation.traced"
RELATION_CREATED_EVENT_TYPE = "kernel.relation.created"
MODEL_INVOCATION_EVENT_SOURCE = "kernel.model.invocation"
CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE = "kernel.capabilities.invocation"
RELATION_EVENT_SOURCE = "kernel.relations"

MOVE_PAGE_SIZE = 8
EVENT_PAGE_SIZE = 8
RELATION_CARDINALITY_LIMIT = 2
PARTICIPANT_CARDINALITY_LIMIT = 6
READ_FAILED_REASON = "dynamic callback inspection invalid."

_JOB_STATES = frozenset({"queued", "running", "completed", "failed", "cancelled"})
_RUN_STATES = _JOB_STATES
_MOVE_STATES = frozenset({"pending", "running", "completed", "failed", "skipped"})
_TERMINAL_EVENT_TYPES = frozenset(
    {
        MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
        MODEL_INVOCATION_FAILED_EVENT_TYPE,
        MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    }
)
_RELEVANT_EVENT_TYPES = (
    PROOF_INTENT_EVENT_TYPE,
    PROOF_COMPLETION_EVENT_TYPE,
    PROOF_FAILURE_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    RELATION_CREATED_EVENT_TYPE,
)
_EXPECTED_RELATION_PARTICIPANTS = (
    (1, "move", "move"),
    (2, "intent", "event"),
    (3, "started", "event"),
    (4, "terminal", "event"),
    (5, "trace", "event"),
)
_EXPECTED_JOB_PAYLOAD = {
    "schema_version": 1,
    "caller_plugin_id": "tests.dynamic_agent_callback.caller",
    "agent_plugin_id": "tests.dynamic_agent_callback.agent",
    "model_provider_id": "tests.dynamic_agent_callback.model_provider_a.default",
    "model_provider_plugin_id": "tests.dynamic_agent_callback.model_provider_a",
    "model_id": "tests.dynamic_agent_callback.model",
    "steward_plugin_id": "ai.branespace.core.models",
    "contract_id": "model.infer.v1",
    "contract_digest": "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391",
    "agent_manifest_digest": "sha256:13176abfd83fb771a89f067923195b401955927cfa7d14e41225ea9fa6320229",
    "model_provider_manifest_digest": (
        "sha256:b17fb37211c661d9acd65167a92f33dcb78a1f8b9eaaadc4f46a53602c5861b8"
    ),
    "model_provider_runtime_artifact_revision": "sha256:" + ("a" * 64),
    "provider_class": "deterministic_test",
    "data_egress_class": "none",
    "connection_type_id": None,
    "binding_digest": "sha256:134f0229aff021fa7f195b713c9e53a4c59b6fe03ce5c05033c5a8da324b723b",
    "operation_authority_scope_schema_id": TEST_DYNAMIC_AGENT_OPERATION_SCOPE_SCHEMA_ID,
    "operation_authority_scope_digest": (
        "sha256:80000b2ac6bdb3e97ba5bec8b42122ec466586665a697a17feebb6fc0734abb8"
    ),
    "model_authority_scope_schema_id": MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
    "model_authority_scope_digest": (
        "sha256:9642f9727c362fb47237c6898c8ddcff29a26911e523971a321366dfeac9c9a3"
    ),
    "payload_persisted": False,
    "response_data_persisted": False,
}
_MOVE_PAYLOAD_FIELDS = frozenset(
    {
        "schema_version",
        "callback_ordinal",
        "binding_digest",
        "payload_persisted",
        "response_data_persisted",
    }
)
_INTENT_PAYLOAD_FIELDS = frozenset(
    {
        "schema_version",
        "job_id",
        "run_id",
        "move_id",
        "callback_ordinal",
        "child_model_invocation_id",
        "payload_persisted",
        "response_data_persisted",
    }
)
_CLOSURE_PAYLOAD_FIELDS = frozenset(
    {
        "schema_version",
        "job_id",
        "run_id",
        "reason",
        "payload_persisted",
        "response_data_persisted",
    }
)


class DynamicAgentCallbackInspectionError(RuntimeError):
    """Raised with a fixed reason when durable proof state is not trustworthy."""


@dataclass(frozen=True, slots=True)
class _MoveRow:
    id: str
    run_id: str
    sequence: int
    move_type: str
    state: str


@dataclass(frozen=True, slots=True)
class _JobEvidence:
    id: str
    job_type: str
    state: str
    caller_plugin_id: str
    agent_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    model_id: str
    provider_class: str
    data_egress_class: str
    connection_type_id: str | None
    binding_digest: str
    model_authority_scope_schema_id: str
    model_authority_scope_digest: str


@dataclass(frozen=True, slots=True)
class _EventRow:
    sequence: int
    id: str
    event_type: str
    source: str
    payload: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class _RelationRow:
    id: str
    relation_type: str
    source_event_id: str


@dataclass(frozen=True, slots=True)
class _EventScan:
    counts: Mapping[str, int]
    completion: _EventRow | None
    failure: _EventRow | None


def inspect_database(
    database_path: Path | str,
    *,
    job_id: str,
    run_id: str,
) -> Mapping[str, Any]:
    """Reconstruct one private proof run from a single read-only SQLite snapshot."""

    normalized_job_id = _required_text(job_id)
    normalized_run_id = _required_text(run_id)
    path = Path(database_path).expanduser().resolve()
    if not path.is_file():
        raise _invalid()

    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(
            f"{path.as_uri()}?mode=ro",
            uri=True,
            isolation_level=None,
            timeout=5.0,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute("BEGIN")
        result = _inspect_snapshot(
            connection,
            job_id=normalized_job_id,
            run_id=normalized_run_id,
        )
        connection.execute("ROLLBACK")
        return result
    except DynamicAgentCallbackInspectionError:
        raise
    except (OSError, sqlite3.Error, TypeError, ValueError, RecursionError) as exc:
        raise _invalid() from exc
    finally:
        if connection is not None:
            if connection.in_transaction:
                with suppress(sqlite3.Error):
                    connection.execute("ROLLBACK")
            connection.close()


def _inspect_snapshot(
    connection: sqlite3.Connection,
    *,
    job_id: str,
    run_id: str,
) -> Mapping[str, Any]:
    _require_tables(connection)
    job = _read_job(connection, job_id=job_id)
    run = _read_run(connection, job_id=job_id, run_id=run_id)
    moves = _read_moves(
        connection,
        run_id=run_id,
        binding_digest=job.binding_digest,
    )
    event_scan = _scan_relevant_events(connection, job_id=job_id, run_id=run_id)

    _validate_lifecycle_shape(job_state=job.state, run_state=run["state"], moves=moves)
    move_inspections = tuple(
        _inspect_move(
            connection,
            move=move,
            job_id=job_id,
            run_id=run_id,
            job=job,
        )
        for move in moves
    )
    closure = _inspect_closure(
        event_scan=event_scan,
        job_state=job.state,
        run_state=run["state"],
        last_child_sequence=max(
            (
                inspection["provenance"]["relation_event_sequence"]
                for inspection in move_inspections
                if inspection["provenance"] is not None
            ),
            default=0,
        ),
    )
    completed_count = sum(move.state == "completed" for move in moves)
    active_move_state = None if not moves or moves[-1].state == "completed" else moves[-1].state

    return {
        "status": "ok",
        "job": {"id": job_id, "state": job.state, "type": job.job_type},
        "run": {"id": run_id, "job_id": job_id, "state": run["state"]},
        "move_count": len(moves),
        "completed_move_count": completed_count,
        "active_move_state": active_move_state,
        "moves": list(move_inspections),
        "closure": closure,
        "relevant_event_counts": dict(event_scan.counts),
    }


def _require_tables(connection: sqlite3.Connection) -> None:
    required = {"events", "jobs", "runs", "moves", "relations", "relation_participants"}
    placeholders = ", ".join("?" for _ in required)
    rows = connection.execute(
        f"SELECT name FROM sqlite_master WHERE type = 'table' AND name IN ({placeholders})",
        tuple(sorted(required)),
    ).fetchall()
    if {row["name"] for row in rows} != required:
        raise _invalid()


def _read_job(connection: sqlite3.Connection, *, job_id: str) -> _JobEvidence:
    rows = connection.execute(
        """
        SELECT id, job_type, state, payload_json, created_at, updated_at
        FROM jobs
        WHERE id = ?
        LIMIT 2
        """,
        (job_id,),
    ).fetchall()
    if len(rows) != 1:
        raise _invalid()
    row = rows[0]
    if (
        _required_text(row["id"]) != job_id
        or _required_text(row["job_type"]) != PROOF_JOB_TYPE
        or _required_text(row["state"]) not in _JOB_STATES
    ):
        raise _invalid()
    payload = _json_object(row["payload_json"])
    if (
        payload != _EXPECTED_JOB_PAYLOAD
        or type(payload.get("schema_version")) is not int
        or payload.get("payload_persisted") is not False
        or payload.get("response_data_persisted") is not False
    ):
        raise _invalid()
    _required_text(row["created_at"])
    _required_text(row["updated_at"])
    return _JobEvidence(
        id=job_id,
        job_type=row["job_type"],
        state=row["state"],
        caller_plugin_id=_required_text(payload["caller_plugin_id"]),
        agent_plugin_id=_required_text(payload["agent_plugin_id"]),
        model_provider_id=_required_text(payload["model_provider_id"]),
        model_provider_plugin_id=_required_text(payload["model_provider_plugin_id"]),
        model_id=_required_text(payload["model_id"]),
        provider_class=_required_text(payload["provider_class"]),
        data_egress_class=_required_text(payload["data_egress_class"]),
        connection_type_id=payload["connection_type_id"],
        binding_digest=_required_text(payload["binding_digest"]),
        model_authority_scope_schema_id=_required_text(payload["model_authority_scope_schema_id"]),
        model_authority_scope_digest=_required_text(payload["model_authority_scope_digest"]),
    )


def _read_run(
    connection: sqlite3.Connection,
    *,
    job_id: str,
    run_id: str,
) -> Mapping[str, str]:
    rows = connection.execute(
        """
        SELECT id, job_id, state, created_at, updated_at
        FROM runs
        WHERE job_id = ?
        ORDER BY created_at, id
        LIMIT 2
        """,
        (job_id,),
    ).fetchall()
    if len(rows) != 1:
        raise _invalid()
    row = rows[0]
    if (
        _required_text(row["id"]) != run_id
        or _required_text(row["job_id"]) != job_id
        or _required_text(row["state"]) not in _RUN_STATES
    ):
        raise _invalid()
    _required_text(row["created_at"])
    _required_text(row["updated_at"])
    return {"state": row["state"]}


def _read_moves(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    binding_digest: str,
) -> tuple[_MoveRow, ...]:
    malformed = connection.execute(
        """
        SELECT 1
        FROM moves
        WHERE run_id = ?
          AND (typeof(sequence) != 'integer' OR sequence <= 0)
        LIMIT 1
        """,
        (run_id,),
    ).fetchone()
    if malformed is not None:
        raise _invalid()

    after_sequence = 0
    expected_sequence = 1
    seen_ids: set[str] = set()
    moves: list[_MoveRow] = []
    while True:
        rows = connection.execute(
            """
            SELECT id, run_id, sequence, move_type, state, payload_json,
                   created_at, updated_at
            FROM moves
            WHERE run_id = ? AND sequence > ?
            ORDER BY run_id, sequence
            LIMIT ?
            """,
            (run_id, after_sequence, MOVE_PAGE_SIZE),
        ).fetchall()
        if not rows:
            break
        for row in rows:
            move = _move_from_row(
                row,
                expected_run_id=run_id,
                expected_binding_digest=binding_digest,
            )
            if (
                move.id in seen_ids
                or move.sequence != expected_sequence
                or move.sequence <= after_sequence
            ):
                raise _invalid()
            seen_ids.add(move.id)
            moves.append(move)
            after_sequence = move.sequence
            expected_sequence += 1
    return tuple(moves)


def _move_from_row(
    row: sqlite3.Row,
    *,
    expected_run_id: str,
    expected_binding_digest: str,
) -> _MoveRow:
    move_id = _required_text(row["id"])
    run_id = _required_text(row["run_id"])
    sequence = row["sequence"]
    move_type = _required_text(row["move_type"])
    state = _required_text(row["state"])
    if (
        run_id != expected_run_id
        or type(sequence) is not int
        or sequence < 1
        or move_type != PROOF_MOVE_TYPE
        or state not in _MOVE_STATES
    ):
        raise _invalid()
    payload = _json_object(row["payload_json"])
    if (
        frozenset(payload) != _MOVE_PAYLOAD_FIELDS
        or payload["schema_version"] != 1
        or type(payload["schema_version"]) is not int
        or payload["callback_ordinal"] != sequence
        or type(payload["callback_ordinal"]) is not int
        or payload["binding_digest"] != expected_binding_digest
        or payload["payload_persisted"] is not False
        or payload["response_data_persisted"] is not False
    ):
        raise _invalid()
    _required_text(row["created_at"])
    _required_text(row["updated_at"])
    return _MoveRow(
        id=move_id,
        run_id=run_id,
        sequence=sequence,
        move_type=move_type,
        state=state,
    )


def _scan_relevant_events(
    connection: sqlite3.Connection,
    *,
    job_id: str,
    run_id: str,
) -> _EventScan:
    counts = {event_type: 0 for event_type in _RELEVANT_EVENT_TYPES}
    completion: _EventRow | None = None
    failure: _EventRow | None = None
    for event in _iter_relevant_events(connection):
        counts[event.event_type] += 1
        if event.event_type not in {
            PROOF_COMPLETION_EVENT_TYPE,
            PROOF_FAILURE_EVENT_TYPE,
        }:
            continue
        _validate_closure_event(event)
        if event.payload["job_id"] != job_id or event.payload["run_id"] != run_id:
            continue
        if event.event_type == PROOF_COMPLETION_EVENT_TYPE:
            if completion is not None:
                raise _invalid()
            completion = event
        else:
            if failure is not None:
                raise _invalid()
            failure = event
    return _EventScan(counts=counts, completion=completion, failure=failure)


def _iter_relevant_events(
    connection: sqlite3.Connection,
    *,
    event_types: Sequence[str] = _RELEVANT_EVENT_TYPES,
) -> Iterator[_EventRow]:
    selected_event_types = tuple(event_types)
    if not selected_event_types:
        return
    placeholders = ", ".join("?" for _ in selected_event_types)
    malformed = connection.execute(
        f"""
        SELECT 1
        FROM events
        WHERE event_type IN ({placeholders})
          AND (typeof(sequence) != 'integer' OR sequence <= 0)
        LIMIT 1
        """,
        selected_event_types,
    ).fetchone()
    if malformed is not None:
        raise _invalid()

    after_sequence = 0
    while True:
        rows = connection.execute(
            f"""
            SELECT sequence, id, event_type, actor_id, source, payload_json, created_at
            FROM events
            WHERE sequence > ? AND event_type IN ({placeholders})
            ORDER BY sequence
            LIMIT ?
            """,
            (after_sequence, *selected_event_types, EVENT_PAGE_SIZE),
        ).fetchall()
        if not rows:
            break
        for row in rows:
            event = _event_from_row(row)
            if event.sequence <= after_sequence:
                raise _invalid()
            after_sequence = event.sequence
            yield event


def _event_from_row(row: sqlite3.Row) -> _EventRow:
    sequence = row["sequence"]
    event_id = _required_text(row["id"])
    event_type = _required_text(row["event_type"])
    source = _required_text(row["source"])
    if type(sequence) is not int or sequence < 1 or event_type not in _RELEVANT_EVENT_TYPES:
        raise _invalid()
    actor_id = row["actor_id"]
    if actor_id is not None:
        _required_text(actor_id)
    payload = _json_object(row["payload_json"])
    _required_text(row["created_at"])
    return _EventRow(
        sequence=sequence,
        id=event_id,
        event_type=event_type,
        source=source,
        payload=payload,
    )


def _validate_lifecycle_shape(
    *,
    job_state: str,
    run_state: str,
    moves: Sequence[_MoveRow],
) -> None:
    if (job_state, run_state) not in {
        ("running", "running"),
        ("completed", "completed"),
        ("failed", "failed"),
    }:
        raise _invalid()

    non_completed = [move for move in moves if move.state != "completed"]
    if len(non_completed) > 1 or (non_completed and non_completed[0] is not moves[-1]):
        raise _invalid()
    if any(move.state == "skipped" for move in moves):
        raise _invalid()
    if run_state == "completed" and non_completed:
        raise _invalid()
    if run_state == "failed" and non_completed and non_completed[0].state != "failed":
        raise _invalid()
    if run_state == "running" and non_completed and non_completed[0].state != "running":
        raise _invalid()


def _inspect_move(
    connection: sqlite3.Connection,
    *,
    move: _MoveRow,
    job_id: str,
    run_id: str,
    job: _JobEvidence,
) -> Mapping[str, Any]:
    relations = _read_move_relations(connection, move_id=move.id)
    if move.state == "running":
        if relations:
            raise _invalid()
        return {
            "id": move.id,
            "sequence": move.sequence,
            "state": move.state,
            "provenance": None,
        }
    if move.state == "failed" and not relations:
        return {
            "id": move.id,
            "sequence": move.sequence,
            "state": move.state,
            "provenance": None,
        }
    if len(relations) != 1:
        raise _invalid()

    relation = relations[0]
    participants = _read_relation_participants(connection, relation_id=relation.id)
    target_ids: dict[str, str] = {}
    for row, expected in zip(participants, _EXPECTED_RELATION_PARTICIPANTS, strict=True):
        position, role, target_type = expected
        if (
            type(row["position"]) is not int
            or row["position"] != position
            or row["role"] != role
            or row["target_type"] != target_type
        ):
            raise _invalid()
        target_ids[role] = _required_text(row["target_id"])
    if target_ids["move"] != move.id:
        raise _invalid()

    relation_source = _read_exact_event(connection, event_id=relation.source_event_id)
    intent = _read_exact_event(connection, event_id=target_ids["intent"])
    started = _read_exact_event(connection, event_id=target_ids["started"])
    terminal = _read_exact_event(connection, event_id=target_ids["terminal"])
    trace = _read_exact_event(connection, event_id=target_ids["trace"])
    if (
        relation_source.event_type != RELATION_CREATED_EVENT_TYPE
        or relation_source.source != RELATION_EVENT_SOURCE
        or intent.event_type != PROOF_INTENT_EVENT_TYPE
        or intent.source != PROOF_EVENT_SOURCE
        or started.event_type != MODEL_INVOCATION_STARTED_EVENT_TYPE
        or started.source != MODEL_INVOCATION_EVENT_SOURCE
        or terminal.event_type not in _TERMINAL_EVENT_TYPES
        or terminal.source != MODEL_INVOCATION_EVENT_SOURCE
        or trace.event_type != CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
        or trace.source != CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE
    ):
        raise _invalid()
    if not (
        intent.sequence
        < started.sequence
        < terminal.sequence
        < trace.sequence
        < relation_source.sequence
    ):
        raise _invalid()

    _validate_intent(
        intent,
        job_id=job_id,
        run_id=run_id,
        move_id=move.id,
        move_sequence=move.sequence,
    )
    _validate_relation_source(
        relation_source,
        relation=relation,
        participants=participants,
    )
    child_invocation_id = _required_payload_text(intent, "child_model_invocation_id")
    _validate_child_chain(
        started=started,
        terminal=terminal,
        trace=trace,
        child_invocation_id=child_invocation_id,
        move_state=move.state,
        job=job,
    )
    _validate_move_event_cardinality(
        connection,
        relation=relation,
        child_invocation_id=child_invocation_id,
        expected={
            "relation": relation_source.id,
            "intent": intent.id,
            "started": started.id,
            "terminal": terminal.id,
            "trace": trace.id,
        },
    )
    return {
        "id": move.id,
        "sequence": move.sequence,
        "state": move.state,
        "provenance": {
            "child_invocation_id": child_invocation_id,
            "relation_id": relation.id,
            "relation_event_sequence": relation_source.sequence,
            "intent_event_id": intent.id,
            "started_event_id": started.id,
            "terminal_event_id": terminal.id,
            "terminal_event_type": terminal.event_type,
            "trace_event_id": trace.id,
        },
    }


def _validate_relation_source(
    event: _EventRow,
    *,
    relation: _RelationRow,
    participants: Sequence[Mapping[str, Any]],
) -> None:
    payload = event.payload
    if (
        payload.get("relation_id") != relation.id
        or payload.get("relation_type") != relation.relation_type
        or payload.get("schema_version") != 1
        or payload.get("weight") != 1.0
        or payload.get("participants") != list(participants)
    ):
        raise _invalid()


def _read_move_relations(
    connection: sqlite3.Connection,
    *,
    move_id: str,
) -> tuple[_RelationRow, ...]:
    rows = connection.execute(
        """
        SELECT DISTINCT r.id, r.relation_type, r.source_event_id,
                        r.created_at, r.weight, r.schema_version
        FROM relations AS r
        JOIN relation_participants AS rp ON rp.relation_id = r.id
        WHERE rp.target_type = 'move'
          AND rp.target_id = ?
          AND r.relation_type = ?
        ORDER BY r.created_at, r.id
        LIMIT ?
        """,
        (move_id, PROOF_RELATION_TYPE, RELATION_CARDINALITY_LIMIT),
    ).fetchall()
    relations: list[_RelationRow] = []
    for row in rows:
        relation_id = _required_text(row["id"])
        relation_type = _required_text(row["relation_type"])
        source_event_id = _required_text(row["source_event_id"])
        weight = row["weight"]
        schema_version = row["schema_version"]
        if (
            relation_type != PROOF_RELATION_TYPE
            or type(weight) not in {int, float}
            or not math.isfinite(weight)
            or weight < 0
            or type(schema_version) is not int
            or schema_version < 1
        ):
            raise _invalid()
        _required_text(row["created_at"])
        relations.append(
            _RelationRow(
                id=relation_id,
                relation_type=relation_type,
                source_event_id=source_event_id,
            )
        )
    return tuple(relations)


def _read_relation_participants(
    connection: sqlite3.Connection,
    *,
    relation_id: str,
) -> tuple[Mapping[str, Any], ...]:
    rows = connection.execute(
        """
        SELECT position, role, target_type, target_id
        FROM relation_participants
        WHERE relation_id = ?
        ORDER BY position
        LIMIT ?
        """,
        (relation_id, PARTICIPANT_CARDINALITY_LIMIT),
    ).fetchall()
    if len(rows) != len(_EXPECTED_RELATION_PARTICIPANTS):
        raise _invalid()
    return tuple(
        {
            "position": row["position"],
            "role": _required_text(row["role"]),
            "target_type": _required_text(row["target_type"]),
            "target_id": _required_text(row["target_id"]),
        }
        for row in rows
    )


def _read_exact_event(connection: sqlite3.Connection, *, event_id: str) -> _EventRow:
    rows = connection.execute(
        """
        SELECT sequence, id, event_type, actor_id, source, payload_json, created_at
        FROM events
        WHERE id = ?
        LIMIT 2
        """,
        (event_id,),
    ).fetchall()
    if len(rows) != 1:
        raise _invalid()
    return _event_from_row(rows[0])


def _validate_intent(
    intent: _EventRow,
    *,
    job_id: str,
    run_id: str,
    move_id: str,
    move_sequence: int,
) -> None:
    payload = intent.payload
    if (
        frozenset(payload) != _INTENT_PAYLOAD_FIELDS
        or type(payload.get("schema_version")) is not int
        or type(payload.get("callback_ordinal")) is not int
        or payload
        != {
            "schema_version": 1,
            "job_id": job_id,
            "run_id": run_id,
            "move_id": move_id,
            "callback_ordinal": move_sequence,
            "child_model_invocation_id": payload.get("child_model_invocation_id"),
            "payload_persisted": False,
            "response_data_persisted": False,
        }
    ):
        raise _invalid()
    _required_payload_text(intent, "child_model_invocation_id")


def _validate_child_chain(
    *,
    started: _EventRow,
    terminal: _EventRow,
    trace: _EventRow,
    child_invocation_id: str,
    move_state: str,
    job: _JobEvidence,
) -> None:
    if any(
        event.payload.get("invocation_id") != child_invocation_id
        for event in (started, terminal, trace)
    ):
        raise _invalid()
    if (
        started.payload.get("capability_name") != "model.infer"
        or terminal.payload.get("capability_name") != "model.infer"
        or trace.payload.get("capability_name") != "model.infer"
        or trace.payload.get("selected_capability_name") != "model.infer"
        or started.payload.get("caller_plugin_id") != job.agent_plugin_id
        or terminal.payload.get("caller_plugin_id") != job.agent_plugin_id
        or trace.payload.get("caller_plugin_id") != job.agent_plugin_id
    ):
        raise _invalid()
    if (
        started.payload.get("selected_provider_id") != job.model_provider_id
        or terminal.payload.get("selected_provider_id") != job.model_provider_id
        or trace.payload.get("requested_provider_id") != job.model_provider_id
        or trace.payload.get("selected_provider_id") != job.model_provider_id
        or started.payload.get("selected_provider_plugin_id") != job.model_provider_plugin_id
        or terminal.payload.get("selected_provider_plugin_id") != job.model_provider_plugin_id
        or trace.payload.get("selected_provider_plugin_id") != job.model_provider_plugin_id
        or started.payload.get("selected_model_id") != job.model_id
        or terminal.payload.get("selected_model_id") != job.model_id
        or started.payload.get("provider_class") != job.provider_class
        or terminal.payload.get("provider_class") != job.provider_class
        or started.payload.get("data_egress_class") != job.data_egress_class
        or terminal.payload.get("data_egress_class") != job.data_egress_class
        or started.payload.get("connection_type_id") != job.connection_type_id
        or terminal.payload.get("connection_type_id") != job.connection_type_id
        or started.payload.get("authority_scope_schema_id") != job.model_authority_scope_schema_id
        or terminal.payload.get("authority_scope_schema_id") != job.model_authority_scope_schema_id
        or started.payload.get("authority_scope_digest") != job.model_authority_scope_digest
        or terminal.payload.get("authority_scope_digest") != job.model_authority_scope_digest
    ):
        raise _invalid()
    expected_terminal_state = {
        MODEL_INVOCATION_COMPLETED_EVENT_TYPE: "completed",
        MODEL_INVOCATION_FAILED_EVENT_TYPE: "failed",
        MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE: "response_invalid",
    }[terminal.event_type]
    if terminal.payload.get("terminal_state") != expected_terminal_state:
        raise _invalid()
    expected_trace_state = {
        "completed": "succeeded",
        "failed": "provider_failed",
        "response_invalid": "response_invalid",
    }[expected_terminal_state]
    if trace.payload.get("invocation_state") != expected_trace_state:
        raise _invalid()
    if (move_state, expected_terminal_state) not in {
        ("completed", "completed"),
        ("failed", "completed"),
        ("failed", "failed"),
        ("failed", "response_invalid"),
    }:
        raise _invalid()
    for event in (started, terminal, trace):
        _require_not_persisted(event.payload)


def _validate_move_event_cardinality(
    connection: sqlite3.Connection,
    *,
    relation: _RelationRow,
    child_invocation_id: str,
    expected: Mapping[str, str],
) -> None:
    observed: dict[str, str] = {}
    for event in _iter_relevant_events(connection):
        category: str | None = None
        if (
            event.event_type == RELATION_CREATED_EVENT_TYPE
            and event.payload.get("relation_id") == relation.id
        ):
            category = "relation"
        elif (
            event.event_type == PROOF_INTENT_EVENT_TYPE
            and event.payload.get("child_model_invocation_id") == child_invocation_id
        ):
            category = "intent"
        elif (
            event.event_type == MODEL_INVOCATION_STARTED_EVENT_TYPE
            and event.payload.get("invocation_id") == child_invocation_id
        ):
            category = "started"
        elif (
            event.event_type in _TERMINAL_EVENT_TYPES
            and event.payload.get("invocation_id") == child_invocation_id
        ):
            category = "terminal"
        elif (
            event.event_type == CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
            and event.payload.get("invocation_id") == child_invocation_id
        ):
            category = "trace"
        if category is not None:
            if category in observed:
                raise _invalid()
            observed[category] = event.id
    if observed != dict(expected):
        raise _invalid()


def _validate_closure_event(event: _EventRow) -> None:
    expected_reason = {
        PROOF_COMPLETION_EVENT_TYPE: PROOF_COMPLETED_REASON,
        PROOF_FAILURE_EVENT_TYPE: PROOF_FAILED_REASON,
    }.get(event.event_type)
    payload = event.payload
    if (
        expected_reason is None
        or event.source != PROOF_EVENT_SOURCE
        or frozenset(payload) != _CLOSURE_PAYLOAD_FIELDS
        or type(payload["schema_version"]) is not int
        or payload["schema_version"] != 1
        or _required_text(payload["job_id"]) != payload["job_id"]
        or _required_text(payload["run_id"]) != payload["run_id"]
        or payload["reason"] != expected_reason
        or payload["payload_persisted"] is not False
        or payload["response_data_persisted"] is not False
    ):
        raise _invalid()


def _inspect_closure(
    *,
    event_scan: _EventScan,
    job_state: str,
    run_state: str,
    last_child_sequence: int,
) -> Mapping[str, Any] | None:
    closure: _EventRow | None
    if (job_state, run_state) == ("completed", "completed"):
        if event_scan.completion is None or event_scan.failure is not None:
            raise _invalid()
        closure = event_scan.completion
    elif (job_state, run_state) == ("failed", "failed"):
        if event_scan.failure is None or event_scan.completion is not None:
            raise _invalid()
        closure = event_scan.failure
    else:
        if event_scan.completion is not None or event_scan.failure is not None:
            raise _invalid()
        closure = None

    if closure is None:
        return None
    if closure.sequence <= last_child_sequence:
        raise _invalid()
    return {
        "event_id": closure.id,
        "event_type": closure.event_type,
        "sequence": closure.sequence,
    }


def _required_payload_text(event: _EventRow, key: str) -> str:
    return _required_text(event.payload.get(key))


def _require_not_persisted(payload: Mapping[str, Any]) -> None:
    if payload.get("payload_persisted", False) is not False:
        raise _invalid()
    if payload.get("response_data_persisted", False) is not False:
        raise _invalid()


def _json_object(value: object) -> Mapping[str, Any]:
    if not isinstance(value, str):
        raise _invalid()
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise _invalid()
    return parsed


def _required_text(value: object) -> str:
    if not isinstance(value, str) or not value or value.strip() != value:
        raise _invalid()
    return value


def _invalid() -> DynamicAgentCallbackInspectionError:
    return DynamicAgentCallbackInspectionError(READ_FAILED_REASON)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect a test-only dynamic callback proof.")
    parser.add_argument("--database", required=True)
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--run-id", required=True)
    arguments = parser.parse_args(argv)
    try:
        result = inspect_database(
            arguments.database,
            job_id=arguments.job_id,
            run_id=arguments.run_id,
        )
    except DynamicAgentCallbackInspectionError:
        print(json.dumps({"reason": READ_FAILED_REASON, "status": "invalid"}, sort_keys=True))
        return 1
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
