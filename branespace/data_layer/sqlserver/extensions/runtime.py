"""Job/Run/Move projections participating in the caller's native SQLServer writer."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from typing import Any

from pyodbc import Connection

from branespace.data_layer.common.agent_custody.graph_sets.selections import (
    job_type_key as _type_key,
)
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
)
from branespace.data_layer.sqlserver.database.mutations import write_and_read
from branespace.data_layer.sqlserver.database.statements import row, rows
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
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

_UTC_NOW = "CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z'"


class SQLServerRuntimeStore:
    def __init__(self, connection: Connection, transactions: SQLServerUnitOfWork) -> None:
        self._connection, self._transactions = connection, transactions

    def read_jobs(self, *, limit: int) -> tuple[Job, ...]:
        _require_inspection_limit(limit)
        records = rows(
            self._connection,
            "SELECT * FROM jobs ORDER BY created_at, id OFFSET 0 ROWS FETCH NEXT %(page_limit)s ROWS ONLY",
            {"page_limit": limit},
        )
        return _materialize_runtime_rows("jobs", records, _job)

    def read_runs_for_job(self, *, job_id: str, limit: int) -> tuple[Run, ...]:
        job_id = require_non_empty("job_id", job_id)
        _require_inspection_limit(limit)
        records = rows(
            self._connection,
            (
                "SELECT * FROM runs WHERE job_id=%(job_id)s ORDER BY created_at, id OFFSET 0 "
                "ROWS FETCH NEXT %(page_limit)s ROWS ONLY"
            ),
            {"job_id": job_id, "page_limit": limit},
        )
        return _materialize_runtime_rows("runs", records, _run)

    def read_jobs_for_invocation(
        self, *, job_type: str, invocation_id: str, limit: int
    ) -> tuple[Job, ...]:
        job_type = require_non_empty("job_type", job_type)
        invocation_id = require_non_empty("invocation_id", invocation_id)
        _require_inspection_limit(limit)
        records = rows(
            self._connection,
            (
                "SELECT * FROM jobs WHERE job_type_key=%(type_key)s AND ((CASE "
                "[__core__].core_json_type(payload_json,N'$',N'invocation_id') WHEN 0 THEN "
                "'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' WHEN 4 "
                "THEN 'array' WHEN 5 THEN 'object' END)='string' AND "
                "CONVERT(varbinary(max),([__core__].core_json_scalar(payload_json,N'$',N'invoca"
                "tion_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),%"
                "(invocation_id)s)) ORDER BY created_at, id OFFSET 0 ROWS FETCH NEXT "
                "%(page_limit)s ROWS ONLY"
            ),
            {"type_key": _type_key(job_type), "invocation_id": invocation_id, "page_limit": limit},
        )
        if any(record["job_type"] != job_type for record in records):
            raise RuntimeReadError("runtime job type index is inconsistent.")
        return _materialize_runtime_rows("jobs", records, _job)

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
            dialect="sqlserver",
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
        records = rows(
            self._connection,
            (
                "SELECT * FROM moves WHERE run_id=%(run_id)s AND sequence>%(after_sequence)s "
                "ORDER BY sequence OFFSET 0 ROWS FETCH NEXT %(page_limit)s ROWS ONLY"
            ),
            {"run_id": run_id, "after_sequence": after_sequence, "page_limit": limit},
        )
        return _materialize_runtime_rows("moves", records, _move)

    def count_moves_for_run(self, *, run_id: str) -> int:
        return int(
            row(
                self._connection,
                "SELECT COUNT(*) AS total FROM moves WHERE run_id=%(run_id)s",
                {"run_id": require_non_empty("run_id", run_id)},
            )["total"]
        )

    def create_job(self, *, job_type: str, payload: Mapping[str, Any]) -> Job:
        self._transactions.require_writable(self._connection)
        job_type = require_non_empty("job_type", job_type)
        payload_json = _encode_payload(payload)
        identity = str(uuid.uuid4())
        return self._write_record(
            "jobs",
            _job,
            (
                "INSERT INTO jobs (id, job_type, job_type_key, state, payload_json) VALUES "
                "(%(id)s, %(job_type)s, %(type_key)s, 'queued', %(payload_json)s)"
            ),
            {
                "id": identity,
                "job_type": job_type,
                "type_key": _type_key(job_type),
                "payload_json": payload_json,
            },
        )

    def get_job(self, job_id: str) -> Job | None:
        from branespace.data_layer.common.agent_custody.tool_invocations.pending_inputs import (
            parent_input,
        )

        record = parent_input(self, "job", job_id)
        if record is NotImplemented:
            record = row(self._connection, "SELECT * FROM jobs WHERE id=%(id)s", {"id": job_id})
        return None if record is None else _job(record)

    def list_jobs(self) -> tuple[Job, ...]:
        return tuple(
            _job(record)
            for record in rows(self._connection, "SELECT * FROM jobs ORDER BY created_at, id")
        )

    def update_job_state(self, *, job_id: str, state: JobState) -> Job:
        return self._update_state("jobs", job_id, state, _job)

    def create_run(self, *, job_id: str) -> Run:
        self._transactions.require_writable(self._connection)
        job_id = require_non_empty("job_id", job_id)
        identity = str(uuid.uuid4())
        return self._write_record(
            "runs",
            _run,
            "INSERT INTO runs (id, job_id, state) SELECT %(id)s,id,'queued' FROM jobs WHERE id=%(job_id)s",
            {"id": identity, "job_id": job_id},
            missing=f"job not found: {job_id}.",
        )

    def get_run(self, run_id: str) -> Run | None:
        from branespace.data_layer.common.agent_custody.tool_invocations.pending_inputs import (
            parent_input,
        )

        record = parent_input(self, "run", run_id)
        if record is NotImplemented:
            record = row(self._connection, "SELECT * FROM runs WHERE id=%(id)s", {"id": run_id})
        return None if record is None else _run(record)

    _parent_readers = (get_job, get_run)

    def read_inspection_prefix(self, job_id):
        from branespace.data_layer.common.agent_custody.terminal.inspection import (
            read_inspection_prefix,
        )

        return read_inspection_prefix(
            self,
            job_id,
            dialect="sqlserver",
            originals=_INSPECTION_READERS,
            decoders=(_job, _run, _move),
        )

    def single_move_rows(self, job_id: str):
        from branespace.data_layer.common.agent_custody.currentness.parents import single_move_rows

        return single_move_rows(
            self,
            job_id,
            dialect="sqlserver",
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
            dialect="sqlserver",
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
            dialect="sqlserver",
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
            dialect="sqlserver",
            readers=self._parent_readers,
            decode_job=_job,
            decode_run=_run,
            decode_move=_move,
            move_ids=move_ids,
            prefix_limit=prefix_limit,
            move_readers=_MOVE_RECEIPT_READERS,
        )

    def list_runs_for_job(self, job_id: str) -> tuple[Run, ...]:
        return tuple(
            _run(record)
            for record in rows(
                self._connection,
                "SELECT * FROM runs WHERE job_id=%(job_id)s ORDER BY created_at, id",
                {"job_id": require_non_empty("job_id", job_id)},
            )
        )

    def update_run_state(self, *, run_id: str, state: RunState) -> Run:
        return self._update_state("runs", run_id, state, _run)

    def create_move(self, *, run_id: str, move_type: str, payload: Mapping[str, Any]) -> Move:
        self._transactions.require_writable(self._connection)
        run_id = require_non_empty("run_id", run_id)
        move_type = require_non_empty("move_type", move_type)
        payload_json = _encode_payload(payload)
        identity = str(uuid.uuid4())
        # The database write gate remains held through commit, including this
        # allocation, which also checks parent existence without a second read.
        return self._write_record(
            "moves",
            _move,
            (
                "INSERT INTO moves (id, run_id, sequence, move_type, state, payload_json) "
                "SELECT %(id)s,r.id,(SELECT COALESCE(MAX(m.sequence),0)+1 FROM moves m WHERE m.run_id=r.id),"
                "CAST(%(move_type)s AS nvarchar(max)),'pending',CAST(%(payload_json)s AS nvarchar(max)) "
                "FROM runs r WHERE r.id=%(run_id)s"
            ),
            {
                "id": identity,
                "run_id": run_id,
                "move_type": move_type,
                "payload_json": payload_json,
            },
            missing=f"run not found: {run_id}.",
        )

    def get_move(self, move_id: str) -> Move | None:
        record = row(self._connection, "SELECT * FROM moves WHERE id=%(id)s", {"id": move_id})
        return None if record is None else _move(record)

    def update_move_state(self, *, move_id: str, state: MoveState) -> Move:
        return self._update_state("moves", move_id, state, _move)

    def list_moves_for_run(self, run_id: str) -> tuple[Move, ...]:
        return tuple(
            _move(record)
            for record in rows(
                self._connection,
                "SELECT * FROM moves WHERE run_id=%(run_id)s ORDER BY sequence",
                {"run_id": run_id},
            )
        )

    def _write_record(
        self, table, materialize, statement, values, *, missing="runtime projection is unavailable."
    ):
        record = write_and_read(
            self._connection, statement, values, select=f"SELECT * FROM {table} WHERE id=%(id)s"
        )
        if record is None:
            raise RuntimeValidationError(missing)
        return materialize(record)

    def _update_state(self, table, identity, state, materialize):
        self._transactions.require_writable(self._connection)
        return self._write_record(
            table,
            materialize,
            f"UPDATE {table} SET state=%(state)s, updated_at={_UTC_NOW} WHERE id=%(id)s",
            {"state": state.value, "id": identity},
        )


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


def _materialize_runtime_rows(label, records, mapper):
    try:
        return tuple(mapper(record) for record in records)
    except TypeError, ValueError, RecursionError:
        pass
    raise RuntimeReadError(f"runtime {label} contain invalid data.")


def _job(record) -> Job:
    return Job(
        id=record["id"],
        job_type=record["job_type"],
        state=JobState(record["state"]),
        payload=_decode_payload(record["payload_json"]),
        created_at=record["created_at"],
        updated_at=record["updated_at"],
    )


def _run(record) -> Run:
    return Run(
        id=record["id"],
        job_id=record["job_id"],
        state=RunState(record["state"]),
        created_at=record["created_at"],
        updated_at=record["updated_at"],
    )


def _move(record) -> Move:
    return Move(
        id=record["id"],
        run_id=record["run_id"],
        sequence=record["sequence"],
        move_type=record["move_type"],
        state=MoveState(record["state"]),
        payload=_decode_payload(record["payload_json"]),
        created_at=record["created_at"],
        updated_at=record["updated_at"],
    )


_INITIAL_RUNTIME_IMPLEMENTATIONS = SQLServerRuntimeStore, capture_command_implementations(globals())
_MOVE_RECEIPT_READERS = tuple(
    (name, getattr(SQLServerRuntimeStore, name))
    for name in (
        "get_job_and_run",
        "get_move",
        "list_moves_for_run",
    )
)
_INSPECTION_READERS = tuple(
    (name, getattr(SQLServerRuntimeStore, name))
    for name in (
        "get_job",
        "read_runs_for_job",
        "read_moves_for_run",
        "count_moves_for_run",
    )
)
_MODEL_EVIDENCE_READER = SQLServerRuntimeStore.read_single_move_evidence
_SINGLE_MOVE_READERS = tuple(
    (name, getattr(SQLServerRuntimeStore, name))
    for name in (
        "single_move_rows",
        "get_job",
        "list_jobs",
        "list_runs_for_job",
        "list_moves_for_run",
        "read_jobs_for_agent_invocation",
    )
)
