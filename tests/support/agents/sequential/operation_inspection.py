"""Focused assertions for private run-delegated operation inspection."""

from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path

from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.inspection import (
    SequentialRunComputerOperationInspector,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.sqlite_inspection import (
    SQLiteSequentialRunComputerOperationInspectionSnapshotReader,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerOperationRecord,
)


def assert_private_operation_inspection(
    *,
    case: unittest.TestCase,
    app_home: Path,
    connection: sqlite3.Connection,
    operation: SequentialRunComputerOperationRecord,
    missing_operation_id: str,
) -> None:
    reader = SQLiteSequentialRunComputerOperationInspectionSnapshotReader(app_home=app_home)
    unknown = SequentialRunComputerOperationInspector(reader).inspect(
        operation_id=operation.operation_id
    )
    case.assertEqual(
        (unknown.validation_state, unknown.reason_code),
        ("incomplete", "operation_outcome_unknown"),
    )
    case.assertIsNotNone(unknown.record)
    assert unknown.record is not None
    case.assertTrue(unknown.record["resource_quarantined"])

    custody = _ExactLiveOperationCustody(operation)
    live = SequentialRunComputerOperationInspector(
        reader,
        live_custody=custody,
    ).inspect(operation_id=operation.operation_id)
    case.assertEqual(
        (live.validation_state, live.reason_code),
        ("incomplete", "operation_in_progress"),
    )
    case.assertEqual(custody.call_count, 1)

    missing = SequentialRunComputerOperationInspector(reader).inspect(
        operation_id=missing_operation_id
    )
    case.assertEqual(
        (missing.validation_state, missing.reason_code, missing.record),
        ("unavailable", "inspection_unavailable", None),
    )

    connection.execute("DROP TRIGGER agent_run_sequential_delegations_revision_discipline")
    connection.execute(
        "UPDATE agent_run_sequential_delegations SET active_operation_id = ? "
        "WHERE delegation_id = ?",
        (
            "00000000-0000-4000-8000-000000000999",
            operation.payload["delegation_id"],
        ),
    )
    connection.commit()
    mislinked = SequentialRunComputerOperationInspector(reader).inspect(
        operation_id=operation.operation_id
    )
    case.assertEqual(
        (mislinked.validation_state, mislinked.reason_code, mislinked.record),
        ("invalid", "structural_invalid", None),
    )
    connection.execute(
        "UPDATE agent_run_sequential_delegations SET active_operation_id = ? "
        "WHERE delegation_id = ?",
        (operation.operation_id, operation.payload["delegation_id"]),
    )
    connection.commit()

    connection.execute(
        "DELETE FROM computer_execution_physical_resource_reservations WHERE operation_id = ?",
        (operation.operation_id,),
    )
    invalid = SequentialRunComputerOperationInspector(reader).inspect(
        operation_id=operation.operation_id
    )
    case.assertEqual(
        (invalid.validation_state, invalid.reason_code, invalid.record),
        ("invalid", "structural_invalid", None),
    )


class _ExactLiveOperationCustody:
    def __init__(self, operation: SequentialRunComputerOperationRecord) -> None:
        self._operation = operation
        self.call_count = 0

    def owns_live_operation(
        self,
        *,
        operation_id: str,
        invocation_id: str,
        job_id: str,
        run_id: str,
        move_id: str,
    ) -> bool:
        self.call_count += 1
        payload = self._operation.payload
        return (
            operation_id == self._operation.operation_id
            and invocation_id == payload["invocation_id"]
            and job_id == payload["job_id"]
            and run_id == payload["run_id"]
            and move_id == payload["move_id"]
        )
