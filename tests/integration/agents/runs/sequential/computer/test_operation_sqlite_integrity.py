from __future__ import annotations

import sqlite3
import unittest
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.inspection import (
    SequentialRunComputerOperationInspector,
)
from branespace.data_layer.sqlite.agents.delegations import (
    SQLiteSequentialRunComputerExecutionStore,
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.serialization.json_codec import (
    decode_json,
)
from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
    RUNTIME_EVENT_SOURCE,
)
from branespace.kernel.ports.agents.sequential_computer_executions import (
    SequentialRunComputerExecutionPersistenceError,
)
from branespace.kernel.ports.agents.sequential_run_delegations import (
    SequentialRunDelegationPersistenceError,
)
from tests.integration.agents.runs.sequential.computer.test_operation_sqlite_projection import (
    _SequentialRunComputerOperationSQLiteFixture,
)
from tests.support.agents.storage_inspection.computer import (
    SQLiteSequentialRunComputerOperationInspectionSnapshotReader,
)


class SequentialRunComputerOperationSQLiteIntegrityTests(
    _SequentialRunComputerOperationSQLiteFixture,
    unittest.TestCase,
):
    def _locked_run(self, digit, *, identity):
        return self._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + digit * 64, identity=identity
        )

    def _completed_run(self, digit, *, identity):
        fixture = self._locked_run(digit, identity=identity)
        return fixture, self._terminalize_run_operation(self._record_run_intent(fixture))

    def _append_job_created_copy(self, row):
        self.events.append(
            event_type=JOB_CREATED_EVENT_TYPE,
            actor_id=row["actor_id"],
            source=RUNTIME_EVENT_SOURCE,
            payload=decode_json(row["payload_json"]),
        )

    def _assert_quarantined_after_reopen(self, terminal):
        self._reopen_database()

        self.assertIn(
            terminal.payload["physical_resource_lock_id"],
            self.store.list_quarantining_physical_resource_lock_ids(),
        )

    def test_late_job_created_event_cannot_clear_completed_run_quarantine(self) -> None:
        fixture, terminal = self._completed_run("e", identity=950)
        row = self._job_created_event_row(job_id=fixture.active.scope.job_id)
        # Deliberately corrupt an offline fixture past both append-only and
        # projection foreign-key guards, then exercise canonical inspection.
        self.connection.commit()
        self.connection.execute("PRAGMA foreign_keys = OFF")
        self.connection.execute("DROP TRIGGER events_no_delete")
        self.connection.execute("DELETE FROM events WHERE id = ?", (row["id"],))
        self._append_job_created_copy(row)
        self.connection.commit()
        self.connection.execute("PRAGMA foreign_keys = ON")
        self._assert_quarantined_after_reopen(terminal)

    def test_private_operation_inspection_preserves_wrapped_sqlite_read_failures(
        self,
    ) -> None:
        fixture = self._locked_run("7", identity=875)
        recorded = self._record_run_intent(fixture)
        inspector = SequentialRunComputerOperationInspector(
            SQLiteSequentialRunComputerOperationInspectionSnapshotReader(app_home=self.app_home)
        )

        def delegation_read_failure(*_args, **_kwargs):
            try:
                raise sqlite3.OperationalError("simulated delegation read failure")
            except sqlite3.Error as exc:
                raise SequentialRunDelegationPersistenceError(
                    "delegation could not be read"
                ) from exc

        def reservation_read_failure(*_args, **_kwargs):
            try:
                raise sqlite3.OperationalError("simulated reservation read failure")
            except sqlite3.Error as exc:
                raise SequentialRunComputerExecutionPersistenceError(
                    "reservation could not be read"
                ) from exc

        def operation_read_failure(*_args, **_kwargs):
            try:
                raise sqlite3.OperationalError("simulated operation read failure")
            except sqlite3.Error as exc:
                raise SequentialRunComputerExecutionPersistenceError(
                    "operation could not be read"
                ) from exc

        for target, method, failure in (
            (
                SQLiteSequentialRunComputerExecutionStore,
                "get_operation",
                operation_read_failure,
            ),
            (SQLiteSequentialRunDelegationStore, "get", delegation_read_failure),
            (
                SQLiteSequentialRunComputerExecutionStore,
                "get_physical_resource_reservation",
                reservation_read_failure,
            ),
        ):
            with self.subTest(method=method), patch.object(target, method, side_effect=failure):
                unavailable = inspector.inspect(operation_id=recorded.operation.operation_id)
                self.assertEqual(
                    (
                        unavailable.validation_state,
                        unavailable.reason_code,
                        unavailable.record,
                    ),
                    ("unavailable", "inspection_unavailable", None),
                )

        def contradictory_delegation(*_args, **_kwargs):
            try:
                raise ValueError("simulated readable delegation contradiction")
            except ValueError as exc:
                raise SequentialRunDelegationPersistenceError(
                    "delegation row is contradictory"
                ) from exc

        with patch.object(
            SQLiteSequentialRunDelegationStore,
            "get",
            side_effect=contradictory_delegation,
        ):
            invalid = inspector.inspect(operation_id=recorded.operation.operation_id)
        self.assertEqual(
            (invalid.validation_state, invalid.reason_code, invalid.record),
            ("invalid", "structural_invalid", None),
        )

        def contradictory_operation(*_args, **_kwargs):
            try:
                raise ValueError("simulated readable operation contradiction")
            except ValueError as exc:
                raise SequentialRunComputerExecutionPersistenceError(
                    "operation row is contradictory"
                ) from exc

        with patch.object(
            SQLiteSequentialRunComputerExecutionStore,
            "get_operation",
            side_effect=contradictory_operation,
        ):
            invalid = inspector.inspect(operation_id=recorded.operation.operation_id)
        self.assertEqual(
            (invalid.validation_state, invalid.reason_code, invalid.record),
            ("invalid", "structural_invalid", None),
        )


if __name__ == "__main__":
    unittest.main()
