from __future__ import annotations

import json
import math
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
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
    "binding_digest": "sha256:5c750927e79633d7b587e894f44002b2ede37cfc86e0bc6f7603a8f3f87f27b9",
    "operation_authority_scope_schema_id": TEST_DYNAMIC_AGENT_OPERATION_SCOPE_SCHEMA_ID,
    "operation_authority_scope_digest": (
        "sha256:bebf964635ad3d37cb0508a49c9815318479523873c20ebbd1e6cdd048977f6e"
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
