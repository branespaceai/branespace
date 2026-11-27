from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
)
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
            dialect="sqlite",
        )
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
        return self._insert_job(new_id(), job_type=job_type, payload=payload)

    def _insert_job(self, job_id, *, job_type, payload) -> Job:
        normalized_job_type = require_non_empty("job_type", job_type)
        payload_json = encode_runtime_payload(payload)
        row = self._connection.execute(
            """
            INSERT INTO jobs (id, job_type, state, payload_json)
            VALUES (?, ?, ?, ?)
            RETURNING *
            """,
            (job_id, normalized_job_type, JobState.QUEUED.value, payload_json),
        ).fetchone()
        if row is None:
            raise RuntimeValidationError(f"job not found: {job_id}.")
        return job_from_row(row)

    def get_job(self, job_id: str) -> Job | None:
        from branespace.data_layer.common.agent_custody.tool_invocations.pending_inputs import (
            parent_input,
        )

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
        row = self._connection.execute(
            """
            UPDATE jobs
            SET state = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE id = ?
            RETURNING *
            """,
            (state.value, job_id),
        ).fetchone()
        if row is None:
            raise RuntimeValidationError(f"job not found: {job_id}.")
        return job_from_row(row)

    def create_run(self, *, job_id: str) -> Run:
        return self._insert_run(new_id(), job_id=job_id)

    def _insert_run(self, run_id, *, job_id) -> Run:
        normalized_job_id = require_non_empty("job_id", job_id)
        try:
            row = self._connection.execute(
                """
                INSERT INTO runs (id, job_id, state)
                VALUES (?, ?, ?)
                RETURNING *
                """,
                (run_id, normalized_job_id, RunState.QUEUED.value),
            ).fetchone()
        except sqlite3.IntegrityError as exc:
            raise RuntimeValidationError(f"job not found: {normalized_job_id}.") from exc
        if row is None:
            raise RuntimeValidationError(f"run not found: {run_id}.")
        return run_from_row(row)

    def get_run(self, run_id: str) -> Run | None:
        from branespace.data_layer.common.agent_custody.tool_invocations.pending_inputs import (
            parent_input,
        )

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

    _parent_readers = (get_job, get_run)

    def read_inspection_prefix(self, job_id):
        from branespace.data_layer.common.agent_custody.terminal.inspection import (
            read_inspection_prefix,
        )

        return read_inspection_prefix(
            self,
            job_id,
            dialect="sqlite",
            originals=_INSPECTION_READERS,
            decoders=(job_from_row, run_from_row, move_from_row),
        )

    def single_move_rows(self, job_id: str):
        from branespace.data_layer.common.agent_custody.currentness.parents import single_move_rows

        return single_move_rows(
            self,
            job_id,
            dialect="sqlite",
            original=_SINGLE_MOVE_READERS,
            decoders=(job_from_row, run_from_row, move_from_row),
        )

    def read_single_move_evidence(
        self, job_id, *, events, roots, windows, child_types, relations, move_id, _admission=None
    ):
        from branespace.data_layer.common.agent_custody.currentness.parents import single_move_rows

        return single_move_rows(
            self,
            job_id,
            dialect="sqlite",
            original=_SINGLE_MOVE_READERS,
            evidence=(events, roots, windows, child_types, relations, move_id),
            admission=_admission,
            decoders=(job_from_row, run_from_row, move_from_row),
        )

    def get_job_and_run(self, job_id: str, run_id: str):
        from branespace.data_layer.common.agent_custody.currentness.parents import (
            read_runtime_parents,
        )

        return read_runtime_parents(
            self,
            job_id,
            run_id,
            dialect="sqlite",
            readers=self._parent_readers,
            decode_job=job_from_row,
            decode_run=run_from_row,
        )

    def get_job_run_moves(self, job_id, run_id, move_ids=(), *, prefix_limit=None):
        from branespace.data_layer.common.agent_custody.currentness.parents import (
            read_runtime_parents,
        )

        return read_runtime_parents(
            self,
            job_id,
            run_id,
            dialect="sqlite",
            readers=self._parent_readers,
            decode_job=job_from_row,
            decode_run=run_from_row,
            decode_move=move_from_row,
            move_ids=move_ids,
            prefix_limit=prefix_limit,
            move_readers=_MOVE_RECEIPT_READERS,
        )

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
        row = self._connection.execute(
            """
            UPDATE runs
            SET state = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE id = ?
            RETURNING *
            """,
            (state.value, run_id),
        ).fetchone()
        if row is None:
            raise RuntimeValidationError(f"run not found: {run_id}.")
        return run_from_row(row)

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
        try:
            row = self._connection.execute(
                """
                INSERT INTO moves (id, run_id, sequence, move_type, state, payload_json)
                SELECT ?, r.id, COALESCE(MAX(m.sequence), 0) + 1, ?, ?, ?
                FROM runs r LEFT JOIN moves m ON m.run_id=r.id
                WHERE r.id=? GROUP BY r.id RETURNING *
                """,
                (
                    move_id,
                    normalized_move_type,
                    MoveState.PENDING.value,
                    payload_json,
                    normalized_run_id,
                ),
            ).fetchone()
        except sqlite3.IntegrityError as exc:
            raise RuntimeValidationError(f"run not found: {normalized_run_id}.") from exc
        if row is None:
            raise RuntimeValidationError(f"run not found: {normalized_run_id}.")
        return move_from_row(row)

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
        row = self._connection.execute(
            """
            UPDATE moves
            SET state = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE id = ?
            RETURNING *
            """,
            (state.value, move_id),
        ).fetchone()
        if row is None:
            raise RuntimeValidationError(f"move not found: {move_id}.")
        return move_from_row(row)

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


_INITIAL_RUNTIME_IMPLEMENTATIONS = SQLiteRuntimeStore, capture_command_implementations(globals())
_MOVE_RECEIPT_READERS = tuple(
    (name, getattr(SQLiteRuntimeStore, name))
    for name in (
        "get_job_and_run",
        "get_move",
        "list_moves_for_run",
    )
)
_INSPECTION_READERS = tuple(
    (name, getattr(SQLiteRuntimeStore, name))
    for name in (
        "get_job",
        "read_runs_for_job",
        "read_moves_for_run",
        "count_moves_for_run",
    )
)
_MODEL_EVIDENCE_READER = SQLiteRuntimeStore.read_single_move_evidence
_SINGLE_MOVE_READERS = tuple(
    (name, getattr(SQLiteRuntimeStore, name))
    for name in (
        "single_move_rows",
        "get_job",
        "list_jobs",
        "list_runs_for_job",
        "list_moves_for_run",
        "read_jobs_for_agent_invocation",
    )
)
