"""One coherent read for private ADR-123 computer-operation inspection."""

from __future__ import annotations

import sqlite3
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.computer_executions.sequential_operations import (
    SQLiteSequentialRunComputerExecutionStore,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
    SequentialRunComputerOperationRecord,
)
from branespace.kernel.domain.extensions.runtime import (
    MOVE_CREATED_EVENT_TYPE,
    MOVE_STATE_CHANGED_EVENT_TYPE,
    Job,
    Move,
    Run,
)
from branespace.kernel.domain.substrate.branes import Relation
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.agents.sequential_computer_executions import (
    ComputerExecutionPhysicalResourceReservation,
    SequentialRunComputerExecutionPersistenceError,
)
from branespace.kernel.ports.agents.sequential_run_delegations import (
    SequentialRunDelegationPersistenceError,
)

_EVENT_COLUMNS = "sequence, id, event_type, actor_id, source, payload_json, created_at"
_COMPUTER_MOVE_TYPE = "agent.run.computer_execution.v1"


class SQLiteSequentialComputerOperationInspectionReadError(RuntimeError):
    """The requested operation or coherent database snapshot was unavailable."""


class SQLiteSequentialComputerOperationInspectionStructuralError(RuntimeError):
    """Readable rows around the requested operation contradict its grammar."""


@dataclass(frozen=True, slots=True)
class SQLiteSequentialComputerOperationInspectionRows:
    operation: SequentialRunComputerOperationRecord
    job: Job | None
    run: Run | None
    move: Move | None
    delegation: SequentialRunDelegation | None
    active_operation: SequentialRunComputerOperationRecord | None
    events: tuple[Event, ...]
    move_lifecycle_events: tuple[Event, ...]
    relations: tuple[Relation, ...]
    reservation: ComputerExecutionPhysicalResourceReservation | None
    prior_computer_move_count: int
    completed_computer_move_count: int
    running_computer_move_count: int


class SQLiteSequentialComputerOperationInspectionReader:
    """Open the existing database afresh and copy one coherent operation snapshot."""

    __slots__ = ("_database_path",)

    def __init__(self, database_path: Path) -> None:
        if not isinstance(database_path, Path):
            raise TypeError("database_path must be a path.")
        self._database_path = database_path.expanduser().resolve()

    def read(
        self,
        *,
        operation_id: str,
    ) -> SQLiteSequentialComputerOperationInspectionRows | None:
        connection: sqlite3.Connection | None = None
        try:
            connection = connect_readonly_database(self._database_path)
            connection.execute("BEGIN")
            try:
                operation = SQLiteSequentialRunComputerExecutionStore(connection).get_operation(
                    operation_id
                )
            except SequentialRunComputerExecutionPersistenceError as exc:
                _raise_related_projection_error(exc, label="operation")
            if operation is None:
                connection.execute("ROLLBACK")
                return None
            rows = self._read_related_rows(connection, operation=operation)
            connection.execute("ROLLBACK")
            return rows
        except SQLiteSequentialComputerOperationInspectionReadError:
            _rollback_no_raise(connection)
            raise
        except SQLiteSequentialComputerOperationInspectionStructuralError:
            _rollback_no_raise(connection)
            raise
        except sqlite3.Error as exc:
            _rollback_no_raise(connection)
            raise SQLiteSequentialComputerOperationInspectionReadError(
                "run-delegated computer operation snapshot could not be read."
            ) from exc
        except (IndexError, KeyError, TypeError, ValueError, RuntimeError) as exc:
            _rollback_no_raise(connection)
            raise SQLiteSequentialComputerOperationInspectionStructuralError(
                "run-delegated computer operation rows are contradictory."
            ) from exc
        finally:
            if connection is not None:
                connection.close()

    def _read_related_rows(
        self,
        connection: sqlite3.Connection,
        *,
        operation: SequentialRunComputerOperationRecord,
    ) -> SQLiteSequentialComputerOperationInspectionRows:
        payload = operation.payload
        runtime = SQLiteRuntimeStore(connection)
        job = runtime.get_job(payload["job_id"])
        run = runtime.get_run(payload["run_id"])
        move = runtime.get_move(payload["move_id"])
        try:
            delegation = SQLiteSequentialRunDelegationStore(connection).get(
                payload["delegation_id"]
            )
        except SequentialRunDelegationPersistenceError as exc:
            _raise_related_projection_error(exc, label="delegation")
        active_operation = None
        if delegation is not None and delegation.active_operation_id is not None:
            if delegation.active_operation_id == operation.operation_id:
                active_operation = operation
            else:
                try:
                    active_operation = SQLiteSequentialRunComputerExecutionStore(
                        connection
                    ).get_operation(delegation.active_operation_id)
                except SequentialRunComputerExecutionPersistenceError as exc:
                    _raise_related_projection_error(exc, label="active operation")
        events = _operation_events(connection, operation_id=operation.operation_id)
        move_lifecycle_events = _move_lifecycle_events(
            connection,
            move_id=payload["move_id"],
        )
        relations = SQLiteRelationStore(connection).list_relations_for_target_by_types(
            target_type="move",
            target_id=payload["move_id"],
            relation_types=(SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,),
            limit=2,
        )
        try:
            reservation = SQLiteSequentialRunComputerExecutionStore(
                connection
            ).get_physical_resource_reservation(payload["physical_resource_lock_id"])
        except SequentialRunComputerExecutionPersistenceError as exc:
            _raise_related_projection_error(exc, label="reservation")
        counts = _computer_move_counts(
            connection,
            run_id=payload["run_id"],
            move_sequence=payload["move_sequence"],
        )
        return SQLiteSequentialComputerOperationInspectionRows(
            operation=operation,
            job=job,
            run=run,
            move=move,
            delegation=delegation,
            active_operation=active_operation,
            events=events,
            move_lifecycle_events=move_lifecycle_events,
            relations=relations,
            reservation=reservation,
            prior_computer_move_count=counts["prior"],
            completed_computer_move_count=counts["completed"],
            running_computer_move_count=counts["running"],
        )


def _operation_events(
    connection: sqlite3.Connection,
    *,
    operation_id: str,
) -> tuple[Event, ...]:
    rows = connection.execute(
        f"""
        SELECT {_EVENT_COLUMNS}
        FROM events
        WHERE event_type IN (?, ?)
          AND CASE WHEN json_valid(payload_json)
              THEN json_extract(payload_json, '$.operation_id') END = ?
        ORDER BY sequence
        LIMIT 3
        """,
        (
            SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
            SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
            operation_id,
        ),
    ).fetchall()
    return tuple(event_from_row(row) for row in rows)


def _move_lifecycle_events(
    connection: sqlite3.Connection,
    *,
    move_id: str,
) -> tuple[Event, ...]:
    rows = connection.execute(
        f"""
        SELECT {_EVENT_COLUMNS}
        FROM events
        WHERE event_type IN (?, ?)
          AND CASE WHEN json_valid(payload_json)
              THEN json_extract(payload_json, '$.move_id') END = ?
        ORDER BY sequence
        LIMIT 4
        """,
        (
            MOVE_CREATED_EVENT_TYPE,
            MOVE_STATE_CHANGED_EVENT_TYPE,
            move_id,
        ),
    ).fetchall()
    return tuple(event_from_row(row) for row in rows)


def _computer_move_counts(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    move_sequence: int,
) -> dict[str, int]:
    row = connection.execute(
        """
        SELECT COALESCE(SUM(sequence < ?), 0) AS prior,
               COALESCE(SUM(state = 'completed'), 0) AS completed,
               COALESCE(SUM(state = 'running'), 0) AS running
        FROM moves
        WHERE run_id = ? AND move_type = ?
        """,
        (move_sequence, run_id, _COMPUTER_MOVE_TYPE),
    ).fetchone()
    names = ("prior", "completed", "running")
    if row is None or any(type(row[name]) is not int or row[name] < 0 for name in names):
        raise SQLiteSequentialComputerOperationInspectionReadError(
            "run-delegated computer Move counts are unavailable."
        )
    return {name: row[name] for name in names}


def _rollback_no_raise(connection: sqlite3.Connection | None) -> None:
    if connection is None or not connection.in_transaction:
        return
    with suppress(sqlite3.Error):
        connection.execute("ROLLBACK")


def _raise_related_projection_error(exc: RuntimeError, *, label: str) -> NoReturn:
    cause: BaseException | None = exc
    while cause is not None:
        if isinstance(cause, sqlite3.Error):
            raise SQLiteSequentialComputerOperationInspectionReadError(
                f"run-delegated computer operation {label} could not be read."
            ) from exc
        cause = cause.__cause__
    raise SQLiteSequentialComputerOperationInspectionStructuralError(
        f"run-delegated computer operation {label} is contradictory."
    ) from exc
