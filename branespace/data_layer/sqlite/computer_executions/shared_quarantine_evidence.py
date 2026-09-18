"""Read-only bridge for exhaustive shared computer quarantine evidence."""

from __future__ import annotations

import sqlite3

from branespace.data_layer.sqlite.computer_executions.records import (
    _AUTHORITY_COLUMNS_SQL,
    _CHALLENGE_COLUMNS_SQL,
    _authority_from_row,
    _challenge_from_row,
    _require_uuid,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_OPERATION_RECORD_SCHEMA_ID,
    SequentialRunComputerExecutionIntent,
    SequentialRunComputerExecutionValidationError,
    SequentialRunComputerOperationRecord,
    create_intent_sequential_run_computer_operation,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
)
from branespace.kernel.domain.substrate.events import Event

_SHARED_EVIDENCE_PAGE_SIZE = 256


class _SQLiteComputerExecutionAdmissionRecordReader:
    """Minimal read-only admission adapter for shared canonical evidence."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def get_challenge(
        self,
        challenge_id: str,
    ) -> ComputerSupervisedChallenge | None:
        exact_id = _require_uuid("challenge_id", challenge_id)
        row = self._connection.execute(
            f"""
            SELECT {_CHALLENGE_COLUMNS_SQL}
            FROM computer_supervised_challenges
            WHERE challenge_id = ?
            """,
            (exact_id,),
        ).fetchone()
        return None if row is None else _challenge_from_row(row)

    def get_authority(
        self,
        authority_id: str,
    ) -> ComputerSupervisedAuthority | None:
        exact_id = _require_uuid("authority_id", authority_id)
        row = self._connection.execute(
            f"""
            SELECT {_AUTHORITY_COLUMNS_SQL}
            FROM computer_supervised_authorities
            WHERE authority_id = ?
            """,
            (exact_id,),
        ).fetchone()
        return None if row is None else _authority_from_row(row)


def list_shared_quarantining_physical_resource_lock_ids(
    connection: sqlite3.Connection,
) -> tuple[str, ...]:
    """Read exhaustive direct/run quarantine truth in the current snapshot."""

    from branespace.data_layer.sqlite.computer_executions.evidence import (
        _SQLiteComputerExecutionEvidence,
    )

    return _SQLiteComputerExecutionEvidence(
        connection,
        admission_records=_SQLiteComputerExecutionAdmissionRecordReader(connection),
        page_size=_SHARED_EVIDENCE_PAGE_SIZE,
    ).list_quarantining_physical_resource_lock_ids()


def list_shared_quarantining_physical_resource_lock_ids_excluding_exact_run_operation(
    connection: sqlite3.Connection,
    *,
    operation: SequentialRunComputerOperationRecord,
) -> tuple[str, ...]:
    """Exclude only one fully proven run T1 owner from shared quarantine."""

    from branespace.data_layer.sqlite.computer_executions.evidence import (
        _SQLiteComputerExecutionEvidence,
    )

    return _SQLiteComputerExecutionEvidence(
        connection,
        admission_records=_SQLiteComputerExecutionAdmissionRecordReader(connection),
        page_size=_SHARED_EVIDENCE_PAGE_SIZE,
    ).list_quarantining_physical_resource_lock_ids_excluding_exact_run_operation(
        operation=operation,
    )


def _run_intent_matches_operation(
    event: Event,
    *,
    intent: SequentialRunComputerExecutionIntent,
    operation: SequentialRunComputerOperationRecord,
) -> bool:
    try:
        derived = create_intent_sequential_run_computer_operation(
            intent=intent,
            intent_event_id=event.id,
        )
    except SequentialRunComputerExecutionValidationError:
        return False
    return derived == operation


def _reservation_row_matches_run_operation(
    row: sqlite3.Row,
    *,
    operation: SequentialRunComputerOperationRecord,
) -> bool:
    try:
        return (
            row["physical_resource_lock_id"] == operation.payload["physical_resource_lock_id"]
            and row["operation_schema_id"] == SEQUENTIAL_RUN_COMPUTER_OPERATION_RECORD_SCHEMA_ID
            and row["operation_id"] == operation.operation_id
            and row["reserved_at"] == operation.payload["created_at"]
        )
    except IndexError, KeyError, TypeError:
        return False
