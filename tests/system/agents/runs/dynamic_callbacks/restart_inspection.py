from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from collections.abc import Iterator, Mapping, Sequence
from contextlib import closing, suppress
from pathlib import Path
from typing import Any

from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.identity.current import read_local_identity
from tests.system.agents.runs.dynamic_callbacks.proof_readback import (
    DynamicAgentProofInvocationResult,
)
from tests.system.agents.runs.dynamic_callbacks.restart_rows import (
    _CLOSURE_PAYLOAD_FIELDS,
    _EXPECTED_RELATION_PARTICIPANTS,
    _INTENT_PAYLOAD_FIELDS,
    _RELEVANT_EVENT_TYPES,
    _TERMINAL_EVENT_TYPES,
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    EVENT_PAGE_SIZE,
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    PROOF_COMPLETED_REASON,
    PROOF_COMPLETION_EVENT_TYPE,
    PROOF_EVENT_SOURCE,
    PROOF_FAILED_REASON,
    PROOF_FAILURE_EVENT_TYPE,
    PROOF_INTENT_EVENT_TYPE,
    RELATION_CREATED_EVENT_TYPE,
    RELATION_EVENT_SOURCE,
    DynamicAgentCallbackInspectionError,
    _event_from_row,
    _EventRow,
    _EventScan,
    _invalid,
    _JobEvidence,
    _MoveRow,
    _read_exact_event,
    _read_job,
    _read_move_relations,
    _read_moves,
    _read_relation_participants,
    _read_run,
    _RelationRow,
    _require_not_persisted,
    _required_payload_text,
    _required_text,
)
from tools.repository.repository_paths import REPOSITORY_ROOT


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


class DynamicAgentCallbackProofAssertions:
    def inspect_result(
        self,
        result: DynamicAgentProofInvocationResult,
    ) -> dict[str, object]:
        job_id = result.job_id
        run_id = result.run_id
        self.assertIsInstance(job_id, str)
        self.assertIsInstance(run_id, str)
        return dict(
            inspect_database(
                database_path(result.app_home),
                job_id=job_id,
                run_id=run_id,
            )
        )

    def run_restart_probe(
        self,
        result: DynamicAgentProofInvocationResult,
    ) -> dict[str, object]:
        job_id = result.job_id
        run_id = result.run_id
        self.assertIsInstance(job_id, str)
        self.assertIsInstance(run_id, str)
        completed = subprocess.run(
            (
                sys.executable,
                "-m",
                "tests.system.agents.runs.dynamic_callbacks.restart_probe",
                "--database",
                str(database_path(result.app_home)),
                "--job-id",
                job_id,
                "--run-id",
                run_id,
            ),
            cwd=REPOSITORY_ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr or completed.stdout)
        return json.loads(completed.stdout)

    def assert_no_lifecycle_rows(self, app_home: Path) -> None:
        with closing(connect_database(database_path(app_home))) as connection:
            for table_name in ("jobs", "runs", "moves"):
                self.assertEqual(
                    connection.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[0],
                    0,
                    table_name,
                )
            identity = read_local_identity(connection)
            self.assertIsNotNone(identity)
            relations = connection.execute("SELECT id FROM relations").fetchall()
            self.assertEqual([row["id"] for row in relations], [identity.ownership_relation_id])
            proof_event_count = connection.execute(
                "SELECT COUNT(*) FROM events WHERE event_type LIKE 'tests.dynamic_agent_callback.%'"
            ).fetchone()[0]
            self.assertEqual(proof_event_count, 0)

    def read_durable_json_documents(self, app_home: Path) -> list[object]:
        with closing(connect_database(database_path(app_home))) as connection:
            documents = [
                json.loads(row[0])
                for table_name in ("jobs", "moves", "events")
                for row in connection.execute(
                    f"SELECT payload_json FROM {table_name} ORDER BY rowid"
                ).fetchall()
            ]
            documents.extend(
                {
                    "relation_type": row[0],
                    "source_event_id": row[1],
                    "weight": row[2],
                    "schema_version": row[3],
                }
                for row in connection.execute(
                    """
                    SELECT relation_type, source_event_id, weight, schema_version
                    FROM relations
                    ORDER BY id
                    """
                ).fetchall()
            )
            documents.extend(
                {
                    "position": row[0],
                    "role": row[1],
                    "target_type": row[2],
                    "target_id": row[3],
                }
                for row in connection.execute(
                    """
                    SELECT position, role, target_type, target_id
                    FROM relation_participants
                    ORDER BY relation_id, position
                    """
                ).fetchall()
            )
        return documents

    def recursive_keys(self, value: object) -> set[str]:
        if isinstance(value, dict):
            return set(value) | {
                nested_key
                for nested_value in value.values()
                for nested_key in self.recursive_keys(nested_value)
            }
        if isinstance(value, list | tuple):
            return {
                nested_key
                for nested_value in value
                for nested_key in self.recursive_keys(nested_value)
            }
        return set()
