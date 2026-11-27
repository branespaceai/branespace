"""Existing Job/Run/Move projections on one serialized PostgreSQL session."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from typing import Any

from psycopg import Connection

from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
)
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    Move,
    MoveState,
    Run,
    RunState,
    RuntimeValidationError,
    require_non_empty,
    validate_payload,
)
from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
    to_json_compatible,
)
from branespace.kernel.ports.extensions.runtime import RuntimeReadError


class PostgreSQLRuntimeStore:
    def __init__(self, connection: Connection, transactions: PostgreSQLUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def read_jobs(self, *, limit: int) -> tuple[Job, ...]:
        _require_inspection_limit(limit)
        rows = self._connection.execute(
            'SELECT * FROM jobs ORDER BY created_at COLLATE "C", id COLLATE "C" LIMIT %s',
            (limit,),
        ).fetchall()
        return _materialize_runtime_rows("jobs", rows, _job)

    def read_runs_for_job(self, *, job_id: str, limit: int) -> tuple[Run, ...]:
        job_id = require_non_empty("job_id", job_id)
        _require_inspection_limit(limit)
        rows = self._connection.execute(
            "SELECT * FROM runs WHERE job_id = %s "
            'ORDER BY created_at COLLATE "C", id COLLATE "C" LIMIT %s',
            (job_id, limit),
        ).fetchall()
        return _materialize_runtime_rows("runs", rows, _run)

    def read_jobs_for_invocation(
        self, *, job_type: str, invocation_id: str, limit: int
    ) -> tuple[Job, ...]:
        job_type = require_non_empty("job_type", job_type)
        invocation_id = require_non_empty("invocation_id", invocation_id)
        _require_inspection_limit(limit)
        rows = self._connection.execute(
            "SELECT * FROM jobs WHERE job_type = %s "
            "AND jsonb_typeof(payload_json::jsonb -> 'invocation_id') = 'string' "
            "AND payload_json::jsonb ->> 'invocation_id' = %s "
            'ORDER BY created_at COLLATE "C", id COLLATE "C" LIMIT %s',
            (job_type, invocation_id, limit),
        ).fetchall()
        return _materialize_runtime_rows("jobs", rows, _job)

    def read_jobs_for_agent_invocation(
        self,
        *,
        job_type: str,
        invocation_id: str,
        limit: int,
        offset: int = 0,
    ):
        from branespace.data_layer.common.agent_custody.graph_sets.selections import read_agent_jobs

        records = read_agent_jobs(
            self._connection,
            job_type=job_type,
            invocation_id=invocation_id,
            limit=limit,
            offset=offset,
            dialect="postgresql",
        )
        return (
            NotImplemented
            if records is NotImplemented
            else _materialize_runtime_rows("jobs", records, _job)
        )

    def read_moves_for_run(
        self, *, run_id: str, limit: int, after_sequence: int = 0
    ) -> tuple[Move, ...]:
        run_id = require_non_empty("run_id", run_id)
        _require_inspection_limit(limit)
        if type(after_sequence) is not int or not 0 <= after_sequence < 2**63:
            raise RuntimeValidationError("move sequence boundary is invalid.")
        rows = self._connection.execute(
            "SELECT * FROM moves WHERE run_id = %s AND sequence > %s ORDER BY sequence LIMIT %s",
            (run_id, after_sequence, limit),
        ).fetchall()
        return _materialize_runtime_rows("moves", rows, _move)

    def count_moves_for_run(self, *, run_id: str) -> int:
        run_id = require_non_empty("run_id", run_id)
        return self._connection.execute(
            "SELECT COUNT(*) AS total FROM moves WHERE run_id = %s", (run_id,)
        ).fetchone()["total"]

    def create_job(self, *, job_type: str, payload: Mapping[str, Any]) -> Job:
        self._transactions.require_writable(self._connection)
        row = self._connection.execute(
            "INSERT INTO jobs (id, job_type, state, payload_json) "
            "VALUES (%s, %s, %s, %s) RETURNING *",
            (
                str(uuid.uuid4()),
                require_non_empty("job_type", job_type),
                JobState.QUEUED.value,
                _encode_payload(payload),
            ),
        ).fetchone()
        return _job(row)

    def get_job(self, job_id: str) -> Job | None:
        from branespace.data_layer.common.agent_custody.tool_invocations.pending_inputs import (
            parent_input,
        )

        row = parent_input(self, "job", job_id)
        if row is NotImplemented:
            row = self._connection.execute("SELECT * FROM jobs WHERE id = %s", (job_id,)).fetchone()
        return None if row is None else _job(row)

    def list_jobs(self) -> tuple[Job, ...]:
        rows = self._connection.execute("SELECT * FROM jobs ORDER BY created_at, id").fetchall()
        return tuple(_job(row) for row in rows)

    def update_job_state(self, *, job_id: str, state: JobState) -> Job:
        self._transactions.require_writable(self._connection)
        row = self._connection.execute(
            """
            UPDATE jobs SET state = %s, updated_at = to_char(
                clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'
            ) WHERE id = %s RETURNING *
            """,
            (state.value, job_id),
        ).fetchone()
        if row is None:
            raise RuntimeValidationError(f"job not found: {job_id}.")
        return _job(row)

    def create_run(self, *, job_id: str) -> Run:
        self._transactions.require_writable(self._connection)
        job_id = require_non_empty("job_id", job_id)
        # Validate before INSERT so a caught missing-parent error does not abort
        # the caller's transaction. The schema also enforces the parent link.
        if self.get_job(job_id) is None:
            raise RuntimeValidationError(f"job not found: {job_id}.")
        row = self._connection.execute(
            "INSERT INTO runs (id, job_id, state) VALUES (%s, %s, %s) RETURNING *",
            (str(uuid.uuid4()), job_id, RunState.QUEUED.value),
        ).fetchone()
        return _run(row)

    def get_run(self, run_id: str) -> Run | None:
        from branespace.data_layer.common.agent_custody.tool_invocations.pending_inputs import (
            parent_input,
        )

        row = parent_input(self, "run", run_id)
        if row is NotImplemented:
            row = self._connection.execute("SELECT * FROM runs WHERE id = %s", (run_id,)).fetchone()
        return None if row is None else _run(row)

    _parent_readers = (get_job, get_run)

    def read_inspection_prefix(self, job_id):
        from branespace.data_layer.common.agent_custody.terminal.inspection import (
            read_inspection_prefix,
        )

        return read_inspection_prefix(
            self,
            job_id,
            dialect="postgresql",
            originals=_INSPECTION_READERS,
            decoders=(_job, _run, _move),
        )

    def single_move_rows(self, job_id: str):
        from branespace.data_layer.common.agent_custody.currentness.parents import single_move_rows

        return single_move_rows(
            self,
            job_id,
            dialect="postgresql",
            original=_SINGLE_MOVE_READERS,
            decoders=(_job, _run, _move),
        )

    def read_single_move_evidence(
        self, job_id, *, events, roots, windows, child_types, relations, move_id, _admission=None
    ):
        from branespace.data_layer.common.agent_custody.currentness.parents import single_move_rows

        return single_move_rows(
            self,
            job_id,
            dialect="postgresql",
            original=_SINGLE_MOVE_READERS,
            evidence=(events, roots, windows, child_types, relations, move_id),
            admission=_admission,
            decoders=(_job, _run, _move),
        )

    def get_job_and_run(self, job_id: str, run_id: str):
        from branespace.data_layer.common.agent_custody.currentness.parents import (
            read_runtime_parents,
        )

        return read_runtime_parents(
            self,
            job_id,
            run_id,
            dialect="postgresql",
            readers=self._parent_readers,
            decode_job=_job,
            decode_run=_run,
        )

    def get_job_run_moves(self, job_id, run_id, move_ids=(), *, prefix_limit=None):
        from branespace.data_layer.common.agent_custody.currentness.parents import (
            read_runtime_parents,
        )

        return read_runtime_parents(
            self,
            job_id,
            run_id,
            dialect="postgresql",
            readers=self._parent_readers,
            decode_job=_job,
            decode_run=_run,
            decode_move=_move,
            move_ids=move_ids,
            prefix_limit=prefix_limit,
            move_readers=_MOVE_RECEIPT_READERS,
        )

    def list_runs_for_job(self, job_id: str) -> tuple[Run, ...]:
        rows = self._connection.execute(
            "SELECT * FROM runs WHERE job_id = %s ORDER BY created_at, id",
            (require_non_empty("job_id", job_id),),
        ).fetchall()
        return tuple(_run(row) for row in rows)

    def update_run_state(self, *, run_id: str, state: RunState) -> Run:
        self._transactions.require_writable(self._connection)
        row = self._connection.execute(
            """
            UPDATE runs SET state = %s, updated_at = to_char(
                clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'
            ) WHERE id = %s RETURNING *
            """,
            (state.value, run_id),
        ).fetchone()
        if row is None:
            raise RuntimeValidationError(f"run not found: {run_id}.")
        return _run(row)

    def create_move(self, *, run_id: str, move_type: str, payload: Mapping[str, Any]) -> Move:
        self._transactions.require_writable(self._connection)
        run_id = require_non_empty("run_id", run_id)
        move_type = require_non_empty("move_type", move_type)
        payload_json = _encode_payload(payload)
        # The caller's database write gate is held through commit; independent
        # sessions cannot allocate the same per-Run position concurrently. The
        # allocation also checks parent existence without rereading its payload.
        row = self._connection.execute(
            """
            INSERT INTO moves (id, run_id, sequence, move_type, state, payload_json)
            SELECT %s, r.id, COALESCE(MAX(m.sequence), 0) + 1, %s, %s, %s
            FROM runs r LEFT JOIN moves m ON m.run_id = r.id
            WHERE r.id = %s GROUP BY r.id RETURNING *
            """,
            (
                str(uuid.uuid4()),
                move_type,
                MoveState.PENDING.value,
                payload_json,
                run_id,
            ),
        ).fetchone()
        if row is None:
            raise RuntimeValidationError(f"run not found: {run_id}.")
        return _move(row)

    def get_move(self, move_id: str) -> Move | None:
        row = self._connection.execute("SELECT * FROM moves WHERE id = %s", (move_id,)).fetchone()
        return None if row is None else _move(row)

    def update_move_state(self, *, move_id: str, state: MoveState) -> Move:
        self._transactions.require_writable(self._connection)
        row = self._connection.execute(
            """
            UPDATE moves SET state = %s, updated_at = to_char(
                clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'
            ) WHERE id = %s RETURNING *
            """,
            (state.value, move_id),
        ).fetchone()
        if row is None:
            raise RuntimeValidationError(f"move not found: {move_id}.")
        return _move(row)

    def list_moves_for_run(self, run_id: str) -> tuple[Move, ...]:
        rows = self._connection.execute(
            "SELECT * FROM moves WHERE run_id = %s ORDER BY sequence", (run_id,)
        ).fetchall()
        return tuple(_move(row) for row in rows)


def _encode_payload(payload: Mapping[str, Any]) -> str:
    validate_payload(payload)
    try:
        return json.dumps(
            to_json_compatible(payload),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    except (TypeError, ValueError, RecursionError) as exc:
        raise RuntimeValidationError("runtime payload must be JSON-serializable.") from exc


def _decode_payload(payload_json: str) -> Mapping[str, Any]:
    try:
        payload = to_json_compatible(
            json.loads(payload_json, object_pairs_hook=json_object_without_duplicate_keys)
        )
        validate_payload(payload)
        return payload
    except TypeError, ValueError, RecursionError:
        pass
    raise RuntimeValidationError("runtime payload must decode from valid JSON.")


def _require_inspection_limit(limit):
    if type(limit) is not int or not 1 <= limit <= 100:
        raise RuntimeValidationError("limit must be between 1 and 100.")


def _materialize_runtime_rows(label, rows, mapper):
    try:
        return tuple(mapper(row) for row in rows)
    except TypeError, ValueError, RecursionError:
        pass
    raise RuntimeReadError(f"runtime {label} contain invalid data.")


def _job(row) -> Job:
    return Job(
        id=row["id"],
        job_type=row["job_type"],
        state=JobState(row["state"]),
        payload=_decode_payload(row["payload_json"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _run(row) -> Run:
    return Run(
        id=row["id"],
        job_id=row["job_id"],
        state=RunState(row["state"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _move(row) -> Move:
    return Move(
        id=row["id"],
        run_id=row["run_id"],
        sequence=row["sequence"],
        move_type=row["move_type"],
        state=MoveState(row["state"]),
        payload=_decode_payload(row["payload_json"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


_INITIAL_RUNTIME_IMPLEMENTATIONS = (
    PostgreSQLRuntimeStore,
    capture_command_implementations(globals()),
)
_MOVE_RECEIPT_READERS = tuple(
    (name, getattr(PostgreSQLRuntimeStore, name))
    for name in (
        "get_job_and_run",
        "get_move",
        "list_moves_for_run",
    )
)
_INSPECTION_READERS = tuple(
    (name, getattr(PostgreSQLRuntimeStore, name))
    for name in (
        "get_job",
        "read_runs_for_job",
        "read_moves_for_run",
        "count_moves_for_run",
    )
)
_MODEL_EVIDENCE_READER = PostgreSQLRuntimeStore.read_single_move_evidence
_SINGLE_MOVE_READERS = tuple(
    (name, getattr(PostgreSQLRuntimeStore, name))
    for name in (
        "single_move_rows",
        "get_job",
        "list_jobs",
        "list_runs_for_job",
        "list_moves_for_run",
        "read_jobs_for_agent_invocation",
    )
)
