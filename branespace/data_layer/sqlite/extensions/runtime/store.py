from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.serialization.json_codec import (
    JsonCodecError,
    decode_json,
    encode_canonical_json,
)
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
from branespace.kernel.ports.extensions.runtime import (
    RUNTIME_READ_FAILED_REASON,
    RuntimeReadError,
)


class SQLiteRuntimeStore:
    def __init__(self, connection: sqlite3.Connection, *, transactions=None) -> None:
        self._connection = connection
        if transactions is not None:
            self._transactions = transactions

    def read_jobs(self, *, limit: int) -> tuple[Job, ...]:
        _require_inspection_limit(limit)
        rows = self._connection.execute(
            "SELECT * FROM jobs ORDER BY created_at, id COLLATE BINARY LIMIT ?", (limit,)
        ).fetchall()
        return _materialize_runtime_rows(label="jobs", rows=rows, mapper=job_from_row)

    def read_runs_for_job(self, *, job_id: str, limit: int) -> tuple[Run, ...]:
        job_id = require_non_empty("job_id", job_id)
        _require_inspection_limit(limit)
        rows = self._connection.execute(
            "SELECT * FROM runs WHERE job_id = ? ORDER BY created_at, id COLLATE BINARY LIMIT ?",
            (job_id, limit),
        ).fetchall()
        return _materialize_runtime_rows(label="runs", rows=rows, mapper=run_from_row)

    def read_jobs_for_invocation(
        self, *, job_type: str, invocation_id: str, limit: int
    ) -> tuple[Job, ...]:
        job_type = require_non_empty("job_type", job_type)
        invocation_id = require_non_empty("invocation_id", invocation_id)
        _require_inspection_limit(limit)
        rows = self._connection.execute(
            "SELECT * FROM jobs WHERE job_type = ? "
            "AND json_type(payload_json, '$.invocation_id') = 'text' "
            "AND json_extract(payload_json, '$.invocation_id') = ? "
            "ORDER BY created_at, id COLLATE BINARY LIMIT ?",
            (job_type, invocation_id, limit),
        ).fetchall()
        return _materialize_runtime_rows(label="jobs", rows=rows, mapper=job_from_row)

    def read_jobs_for_agent_invocation(
        self, *, job_type: str, invocation_id: str, limit: int, offset: int = 0,
    ):
        from branespace.data_layer.agent_custody.graph_sets.jobs import read_agent_jobs

        records = read_agent_jobs(self._connection, job_type=job_type, invocation_id=invocation_id,
                                  limit=limit, offset=offset, dialect="sqlite")
        if records is NotImplemented:
            return NotImplemented
        return _materialize_runtime_rows(label="jobs", rows=records, mapper=job_from_row)

    def read_moves_for_run(
        self, *, run_id: str, limit: int, after_sequence: int = 0
    ) -> tuple[Move, ...]:
        run_id = require_non_empty("run_id", run_id)
        _require_inspection_limit(limit)
        if type(after_sequence) is not int or not 0 <= after_sequence < 2**63:
            raise RuntimeValidationError("move sequence boundary is invalid.")
        rows = self._connection.execute(
            "SELECT * FROM moves WHERE run_id = ? AND sequence > ? ORDER BY sequence LIMIT ?",
            (run_id, after_sequence, limit),
        ).fetchall()
        return _materialize_runtime_rows(label="moves", rows=rows, mapper=move_from_row)

    def count_moves_for_run(self, *, run_id: str) -> int:
        run_id = require_non_empty("run_id", run_id)
        return self._connection.execute(
            "SELECT COUNT(*) FROM moves WHERE run_id = ?", (run_id,)
        ).fetchone()[0]

    def create_job(self, *, job_type: str, payload: Mapping[str, Any]) -> Job:
        normalized_job_type = require_non_empty("job_type", job_type)
        payload_json = encode_runtime_payload(payload)
        job_id = new_id()
        self._connection.execute(
            """
            INSERT INTO jobs (id, job_type, state, payload_json)
            VALUES (?, ?, ?, ?)
            """,
            (job_id, normalized_job_type, JobState.QUEUED.value, payload_json),
        )
        return self._job_by_id(job_id)

    def get_job(self, job_id: str) -> Job | None:
        from branespace.data_layer.agent_custody.tool_invocations.pending_inputs import parent_input

        row = parent_input(self, "job", job_id)
        if row is NotImplemented:
            row = self._connection.execute(
                """
                SELECT id, job_type, state, payload_json, created_at, updated_at
                FROM jobs
                WHERE id = ?
                """,
                (job_id,),
            ).fetchone()
        return None if row is None else job_from_row(row)

    def list_jobs(self) -> tuple[Job, ...]:
        rows = self._connection.execute(
            """
            SELECT id, job_type, state, payload_json, created_at, updated_at
            FROM jobs
            ORDER BY created_at, id
            """
        ).fetchall()
        return tuple(job_from_row(row) for row in rows)

    def update_job_state(self, *, job_id: str, state: JobState) -> Job:
        self._connection.execute(
            """
            UPDATE jobs
            SET state = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE id = ?
            """,
            (state.value, job_id),
        )
        return self._job_by_id(job_id)

    def create_run(self, *, job_id: str) -> Run:
        normalized_job_id = require_non_empty("job_id", job_id)
        run_id = new_id()
        try:
            self._connection.execute(
                """
                INSERT INTO runs (id, job_id, state)
                VALUES (?, ?, ?)
                """,
                (run_id, normalized_job_id, RunState.QUEUED.value),
            )
        except sqlite3.IntegrityError as exc:
            raise RuntimeValidationError(f"job not found: {normalized_job_id}.") from exc
        return self._run_by_id(run_id)

    def get_run(self, run_id: str) -> Run | None:
        from branespace.data_layer.agent_custody.tool_invocations.pending_inputs import parent_input

        row = parent_input(self, "run", run_id)
        if row is NotImplemented:
            row = self._connection.execute(
                """
                SELECT id, job_id, state, created_at, updated_at
                FROM runs
                WHERE id = ?
                """,
                (run_id,),
            ).fetchone()
        return None if row is None else run_from_row(row)

    def list_runs_for_job(self, job_id: str) -> tuple[Run, ...]:
        normalized_job_id = require_non_empty("job_id", job_id)
        rows = self._connection.execute(
            """
            SELECT id, job_id, state, created_at, updated_at
            FROM runs
            WHERE job_id = ?
            ORDER BY created_at, id
            """,
            (normalized_job_id,),
        ).fetchall()
        return tuple(run_from_row(row) for row in rows)

    def update_run_state(self, *, run_id: str, state: RunState) -> Run:
        self._connection.execute(
            """
            UPDATE runs
            SET state = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE id = ?
            """,
            (state.value, run_id),
        )
        return self._run_by_id(run_id)

    def create_move(
        self,
        *,
        run_id: str,
        move_type: str,
        payload: Mapping[str, Any],
    ) -> Move:
        normalized_run_id = require_non_empty("run_id", run_id)
        normalized_move_type = require_non_empty("move_type", move_type)
        payload_json = encode_runtime_payload(payload)
        move_id = new_id()
        sequence = self._next_move_sequence(normalized_run_id)
        try:
            self._connection.execute(
                """
                INSERT INTO moves (id, run_id, sequence, move_type, state, payload_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    move_id,
                    normalized_run_id,
                    sequence,
                    normalized_move_type,
                    MoveState.PENDING.value,
                    payload_json,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise RuntimeValidationError(f"run not found: {normalized_run_id}.") from exc
        return self._move_by_id(move_id)

    def get_move(self, move_id: str) -> Move | None:
        row = self._connection.execute(
            """
            SELECT id, run_id, sequence, move_type, state, payload_json, created_at, updated_at
            FROM moves
            WHERE id = ?
            """,
            (move_id,),
        ).fetchone()
        return None if row is None else move_from_row(row)

    def update_move_state(self, *, move_id: str, state: MoveState) -> Move:
        self._connection.execute(
            """
            UPDATE moves
            SET state = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE id = ?
            """,
            (state.value, move_id),
        )
        return self._move_by_id(move_id)

    def list_moves_for_run(self, run_id: str) -> tuple[Move, ...]:
        rows = self._connection.execute(
            """
            SELECT id, run_id, sequence, move_type, state, payload_json, created_at, updated_at
            FROM moves
            WHERE run_id = ?
            ORDER BY sequence
            """,
            (run_id,),
        ).fetchall()
        return tuple(move_from_row(row) for row in rows)

    def _job_by_id(self, job_id: str) -> Job:
        job = self.get_job(job_id)
        if job is None:
            raise RuntimeValidationError(f"job not found: {job_id}.")
        return job

    def _run_by_id(self, run_id: str) -> Run:
        run = self.get_run(run_id)
        if run is None:
            raise RuntimeValidationError(f"run not found: {run_id}.")
        return run

    def _move_by_id(self, move_id: str) -> Move:
        move = self.get_move(move_id)
        if move is None:
            raise RuntimeValidationError(f"move not found: {move_id}.")
        return move

    def _next_move_sequence(self, run_id: str) -> int:
        row = self._connection.execute(
            """
            SELECT COALESCE(MAX(sequence), 0) + 1
            FROM moves
            WHERE run_id = ?
            """,
            (run_id,),
        ).fetchone()
        return int(row[0])


def _require_inspection_limit(limit):
    if type(limit) is not int or not 1 <= limit <= 100:
        raise RuntimeValidationError("limit must be between 1 and 100.")


def _materialize_runtime_rows[RowT](
    *,
    label: str,
    rows: Sequence[sqlite3.Row],
    mapper: Callable[[sqlite3.Row], RowT],
) -> tuple[RowT, ...]:
    try:
        return tuple(mapper(row) for row in rows)
    except (RuntimeValidationError, TypeError, ValueError, RecursionError) as exc:
        raise RuntimeReadError(f"runtime {label} contain invalid data.") from exc


def read_jobs(
    path: Path,
    *,
    limit: int,
) -> tuple[Job, ...]:
    try:
        connection = connect_readonly_database(path)
        try:
            rows = connection.execute(
                """
                SELECT id, job_type, state, payload_json, created_at, updated_at
                FROM jobs
                ORDER BY created_at, id
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        finally:
            connection.close()
    except (OSError, sqlite3.Error, OverflowError) as exc:
        raise RuntimeReadError(RUNTIME_READ_FAILED_REASON) from exc
    return _materialize_runtime_rows(label="jobs", rows=rows, mapper=job_from_row)


def read_runs_for_job(
    path: Path,
    *,
    job_id: str,
    limit: int,
) -> tuple[Run, ...]:
    try:
        connection = connect_readonly_database(path)
        try:
            rows = connection.execute(
                """
                SELECT id, job_id, state, created_at, updated_at
                FROM runs
                WHERE job_id = ?
                ORDER BY created_at, id
                LIMIT ?
                """,
                (job_id, limit),
            ).fetchall()
        finally:
            connection.close()
    except (OSError, sqlite3.Error, OverflowError) as exc:
        raise RuntimeReadError(RUNTIME_READ_FAILED_REASON) from exc
    return _materialize_runtime_rows(label="runs", rows=rows, mapper=run_from_row)


def read_moves_for_run(
    path: Path,
    *,
    run_id: str,
    limit: int,
) -> tuple[Move, ...]:
    try:
        connection = connect_readonly_database(path)
        try:
            rows = connection.execute(
                """
                SELECT id, run_id, sequence, move_type, state, payload_json, created_at, updated_at
                FROM moves
                WHERE run_id = ?
                ORDER BY sequence
                LIMIT ?
                """,
                (run_id, limit),
            ).fetchall()
        finally:
            connection.close()
    except (OSError, sqlite3.Error, OverflowError) as exc:
        raise RuntimeReadError(RUNTIME_READ_FAILED_REASON) from exc
    return _materialize_runtime_rows(label="moves", rows=rows, mapper=move_from_row)


def encode_runtime_payload(payload: Mapping[str, Any]) -> str:
    validate_payload(payload)
    try:
        return encode_canonical_json(dict(payload))
    except JsonCodecError as exc:
        raise RuntimeValidationError("runtime payload must be JSON-serializable.") from exc


def decode_runtime_payload(payload_json: str) -> Mapping[str, Any]:
    try:
        payload = decode_json(payload_json)
    except JsonCodecError as exc:
        raise RuntimeValidationError("runtime payload must decode from valid JSON.") from exc
    validate_payload(payload)
    return payload


def job_from_row(row: sqlite3.Row) -> Job:
    return Job(
        id=row["id"],
        job_type=row["job_type"],
        state=JobState(row["state"]),
        payload=decode_runtime_payload(row["payload_json"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def run_from_row(row: sqlite3.Row) -> Run:
    return Run(
        id=row["id"],
        job_id=row["job_id"],
        state=RunState(row["state"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def move_from_row(row: sqlite3.Row) -> Move:
    return Move(
        id=row["id"],
        run_id=row["run_id"],
        sequence=row["sequence"],
        move_type=row["move_type"],
        state=MoveState(row["state"]),
        payload=decode_runtime_payload(row["payload_json"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def new_id() -> str:
    return str(uuid.uuid4())
