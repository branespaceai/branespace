from __future__ import annotations

import sqlite3
import unittest
from dataclasses import replace as dataclass_replace
from unittest.mock import patch

from branespace.app.services.agent_runs.sequential.computer_operation_inspection import (
    SequentialRunComputerOperationInspector,
)
from branespace.app.services.agent_runs.sequential.sqlite_computer_operation_inspection import (
    SQLiteSequentialRunComputerOperationInspectionSnapshotReader,
)
from branespace.data_layer.sqlite.agent_run_delegations import (
    SQLiteSequentialRunComputerExecutionStore,
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.kernel.domain.agents.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
    build_sequential_run_computer_execution_intent,
    create_intent_sequential_run_computer_operation,
    sequential_run_computer_operation_request_commitment,
)
from branespace.kernel.domain.agents.sequential_run_delegations import (
    reserve_sequential_run_delegation_operation,
)
from branespace.kernel.ports.computer_executions import (
    ComputerChallengePreparationState,
    ComputerExecutionPersistenceError,
)
from branespace.kernel.ports.sequential_computer_executions import (
    ComputerExecutionPhysicalResourceReservation,
    SequentialRunComputerExecutionPersistenceError,
    SequentialRunComputerExecutionResourceLockedError,
)
from branespace.kernel.ports.sequential_run_delegations import (
    SequentialRunDelegationPersistenceError,
)
from tests.integration.agents.runs.test_sequential_run_computer_operation_sqlite_projection import (
    _TOKEN,
    _FixedOperationSnapshotReader,
    _request,
    _SequentialRunComputerOperationSQLiteFixture,
)
from tests.support.computer.execution_sqlite import (
    ONE_MINUTE_LATER,
    _prepared_challenge,
    _uuid,
)


class SequentialRunComputerOperationSQLiteIntegrityTests(
    _SequentialRunComputerOperationSQLiteFixture,
    unittest.TestCase,
):
    def test_private_terminal_inspection_requires_exact_active_successor_reservation(
        self,
    ) -> None:
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + ("6" * 64),
            identity=865,
        )
        recorded = self._record_run_intent(fixture)
        terminal = self._terminalize_run_operation(recorded)
        snapshot = SQLiteSequentialRunComputerOperationInspectionSnapshotReader(
            app_home=self.app_home
        ).read_sequential_run_computer_operation_inspection_snapshot(
            operation_id=terminal.operation_id
        )
        self.assertIsNotNone(snapshot)
        assert snapshot is not None
        assert snapshot.delegation is not None
        successor_operation_id = _uuid(865_101)
        successor_delegation = reserve_sequential_run_delegation_operation(
            snapshot.delegation,
            expected_revision=snapshot.delegation.revision,
            operation_id=successor_operation_id,
            transitioned_at="2026-07-26T12:00:05Z",
        )
        successor_intent = build_sequential_run_computer_execution_intent(
            delegation=successor_delegation,
            operation_id=successor_operation_id,
            invocation_id=fixture.active.scope.invocation_id,
            job_id=fixture.active.scope.job_id,
            run_id=fixture.active.scope.run_id,
            move_id=_uuid(865_102),
            move_sequence=2,
            agent_binding_digest=fixture.agent_binding_digest,
            binding=fixture.binding,
            policy=fixture.policy,
            limits=fixture.limits,
            operation_request_commitment=sequential_run_computer_operation_request_commitment(
                challenge_token=_TOKEN,
                operation_id=successor_operation_id,
                delegation_id=fixture.active.delegation_id,
                allowance_ordinal=2,
                request=_request(),
            ),
            recorded_at="2026-07-26T12:00:05Z",
        )
        successor = create_intent_sequential_run_computer_operation(
            intent=successor_intent,
            intent_event_id=_uuid(865_103),
        )
        exact_reservation = ComputerExecutionPhysicalResourceReservation(
            physical_resource_lock_id=successor.payload["physical_resource_lock_id"],
            operation_schema_id=successor.payload["schema_id"],
            operation_id=successor.operation_id,
            reserved_at=successor.payload["created_at"],
        )
        with_successor = dataclass_replace(
            snapshot,
            delegation=successor_delegation,
            active_operation=successor,
            reservation=exact_reservation,
            completed_computer_move_count=1,
            running_computer_move_count=1,
        )
        valid = SequentialRunComputerOperationInspector(
            _FixedOperationSnapshotReader(with_successor)
        ).inspect(operation_id=terminal.operation_id)
        self.assertEqual((valid.validation_state, valid.reason_code), ("valid", None))

        invalid = SequentialRunComputerOperationInspector(
            _FixedOperationSnapshotReader(
                dataclass_replace(
                    with_successor,
                    reservation=dataclass_replace(
                        exact_reservation,
                        reserved_at="2026-07-26T12:00:06Z",
                    ),
                )
            )
        ).inspect(operation_id=terminal.operation_id)
        self.assertEqual(
            (invalid.validation_state, invalid.reason_code, invalid.record),
            ("invalid", "structural_invalid", None),
        )

    def test_private_operation_inspection_preserves_wrapped_sqlite_read_failures(
        self,
    ) -> None:
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + ("7" * 64),
            identity=875,
        )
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

    def test_direct_operation_blocks_run_t1_and_rolls_back_its_prefix(self) -> None:
        direct = self._approve(
            self._prepare(
                _prepared_challenge(
                    902,
                    physical_resource_lock_id="shared-direct-first-resource",
                )
            ),
            now=ONE_MINUTE_LATER,
        )
        _, _, direct_operation, _ = self._record_intent(
            direct,
            authority_id=_uuid(902_001),
            operation_id=_uuid(902_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id=direct_operation.physical_resource_lock_id,
            identity=820,
        )
        self._reopen_database()

        with self.assertRaises(SequentialRunComputerExecutionResourceLockedError):
            self._record_run_intent(fixture)

        self.assertEqual(self.delegations.get(fixture.active.delegation_id), fixture.active)
        self.assertEqual(
            SQLiteRuntimeStore(self.connection).list_moves_for_run(fixture.active.scope.run_id),
            (),
        )
        self.assertIsNone(self.run_operations.get_operation(fixture.operation_id))
        count = self.connection.execute(
            "SELECT COUNT(*) FROM events WHERE event_type = ?",
            (SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,),
        ).fetchone()[0]
        self.assertEqual(count, 0)

    def test_canonical_run_intent_survives_lost_projections_and_blocks_direct_use(
        self,
    ) -> None:
        direct = self._approve(
            self._prepare(
                _prepared_challenge(
                    904,
                    physical_resource_lock_id="lost-run-projections-resource",
                )
            ),
            now=ONE_MINUTE_LATER,
        )
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id=direct.physical_resource_lock_id,
            identity=830,
        )
        recorded = self._record_run_intent(fixture)

        self.connection.execute(
            "DELETE FROM agent_run_sequential_computer_operations WHERE operation_id = ?",
            (recorded.operation.operation_id,),
        )
        self.connection.execute(
            "DELETE FROM computer_execution_physical_resource_reservations "
            "WHERE physical_resource_lock_id = ?",
            (direct.physical_resource_lock_id,),
        )
        self.connection.commit()
        self._reopen_database()

        self.assertIsNone(self.run_operations.get_operation(recorded.operation.operation_id))
        self.assertIsNone(
            self.run_operations.get_physical_resource_reservation(direct.physical_resource_lock_id)
        )
        self.assertIn(
            direct.physical_resource_lock_id,
            self.store.list_quarantining_physical_resource_lock_ids(),
        )
        self.assertEqual(
            self._prepare_result(
                _prepared_challenge(
                    905,
                    physical_resource_lock_id="lost-run-projections-resource",
                )
            ).state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        with self.assertRaises(ComputerExecutionPersistenceError):
            self._record_intent(
                direct,
                authority_id=_uuid(904_001),
                operation_id=_uuid(904_002),
                recorded_at=ONE_MINUTE_LATER,
            )

    def test_orphan_run_intent_projection_without_event_or_reservation_still_quarantines(
        self,
    ) -> None:
        direct = self._approve(
            self._prepare(
                _prepared_challenge(
                    905,
                    physical_resource_lock_id="orphan-run-intent-resource",
                )
            ),
            now=ONE_MINUTE_LATER,
        )
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id=direct.physical_resource_lock_id,
            identity=835,
        )
        recorded = self._record_run_intent(fixture)

        self.connection.execute("PRAGMA foreign_keys = OFF")
        self.connection.execute("DROP TRIGGER events_no_delete")
        self.connection.execute(
            "DELETE FROM events WHERE id = ?",
            (recorded.intent_event_id,),
        )
        self.connection.execute(
            "DELETE FROM computer_execution_physical_resource_reservations "
            "WHERE physical_resource_lock_id = ?",
            (direct.physical_resource_lock_id,),
        )
        self.connection.commit()
        self.connection.execute("PRAGMA foreign_keys = ON")
        self._reopen_database()

        self.assertIn(
            direct.physical_resource_lock_id,
            self.store.list_quarantining_physical_resource_lock_ids(),
        )
        self.assertEqual(
            self._prepare_result(
                _prepared_challenge(
                    906,
                    physical_resource_lock_id="orphan-run-intent-resource",
                )
            ).state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )

    def test_malformed_orphan_run_intent_projection_makes_quarantine_unavailable(
        self,
    ) -> None:
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + ("7" * 64),
            identity=837,
        )
        recorded = self._record_run_intent(fixture)

        self.connection.execute("PRAGMA foreign_keys = OFF")
        self.connection.execute("PRAGMA ignore_check_constraints = ON")
        self.connection.execute("DROP TRIGGER events_no_delete")
        self.connection.execute(
            "DROP TRIGGER agent_run_sequential_computer_operations_transition_coherence"
        )
        self.connection.execute(
            "DELETE FROM events WHERE id = ?",
            (recorded.intent_event_id,),
        )
        self.connection.execute(
            "DELETE FROM computer_execution_physical_resource_reservations WHERE operation_id = ?",
            (recorded.operation.operation_id,),
        )
        self.connection.execute(
            "UPDATE agent_run_sequential_computer_operations "
            "SET physical_resource_lock_id = 'malformed' WHERE operation_id = ?",
            (recorded.operation.operation_id,),
        )
        self.connection.commit()
        self.connection.execute("PRAGMA ignore_check_constraints = OFF")
        self.connection.execute("PRAGMA foreign_keys = ON")
        self._reopen_database()

        with self.assertRaises(ComputerExecutionPersistenceError):
            self.store.list_quarantining_physical_resource_lock_ids()

    def test_t1_reservation_timestamp_readback_mismatch_rolls_back_entire_prefix(
        self,
    ) -> None:
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + ("8" * 64),
            identity=839,
        )
        exact_get = self.run_operations.get_physical_resource_reservation

        def mismatched_reservation(lock_id: str):
            reservation = exact_get(lock_id)
            if reservation is None:
                return None
            return dataclass_replace(
                reservation,
                reserved_at="2026-07-26T12:00:05Z",
            )

        with (
            patch.object(
                self.run_operations,
                "get_physical_resource_reservation",
                side_effect=mismatched_reservation,
            ),
            self.assertRaises(SequentialRunComputerExecutionPersistenceError),
        ):
            self._record_run_intent(fixture)

        self.assertEqual(self.delegations.get(fixture.active.delegation_id), fixture.active)
        self.assertEqual(
            SQLiteRuntimeStore(self.connection).list_moves_for_run(fixture.active.scope.run_id),
            (),
        )
        self.assertIsNone(self.run_operations.get_operation(fixture.operation_id))
        self.assertIsNone(
            self.run_operations.get_physical_resource_reservation(
                fixture.active.scope.payload["physical_resource_lock_id"]
            )
        )
        count = self.connection.execute(
            "SELECT COUNT(*) FROM events WHERE event_type = ?",
            (SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,),
        ).fetchone()[0]
        self.assertEqual(count, 0)

    def test_t2_requires_reservation_timestamp_identity_and_rolls_back_release(
        self,
    ) -> None:
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + ("9" * 64),
            identity=841,
        )
        recorded = self._record_run_intent(fixture)
        self.connection.execute(
            "UPDATE computer_execution_physical_resource_reservations "
            "SET reserved_at = '2026-07-26T12:00:05Z' WHERE operation_id = ?",
            (recorded.operation.operation_id,),
        )
        self.connection.commit()

        with self.assertRaises(SequentialRunComputerExecutionPersistenceError):
            self._terminalize_run_operation(recorded)

        self.assertEqual(
            self.run_operations.get_operation(recorded.operation.operation_id),
            recorded.operation,
        )
        reservation = self.run_operations.get_physical_resource_reservation(
            fixture.active.scope.payload["physical_resource_lock_id"]
        )
        self.assertIsNotNone(reservation)
        assert reservation is not None
        self.assertEqual(reservation.reserved_at, "2026-07-26T12:00:05Z")
        count = self.connection.execute(
            "SELECT COUNT(*) FROM events WHERE event_type = ?",
            (SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,),
        ).fetchone()[0]
        self.assertEqual(count, 0)

    def test_forged_or_null_run_event_actor_cannot_clear_canonical_quarantine(
        self,
    ) -> None:
        locks: list[str] = []
        for offset, actor_id in enumerate((None, "plugin.agent.forged")):
            with self.subTest(actor_id=actor_id):
                fixture = self._initialize_sequential_fixture(
                    physical_resource_lock_id=(
                        _prepared_challenge(
                            906 + offset,
                            physical_resource_lock_id=f"forged-run-actor-{offset}",
                        ).physical_resource_lock_id
                    ),
                    identity=840 + (offset * 10),
                )
                recorded = self._record_run_intent(fixture, actor_id=actor_id)
                terminal = self._terminalize_run_operation(
                    recorded,
                    actor_id=actor_id,
                )
                lock_id = terminal.payload["physical_resource_lock_id"]
                locks.append(lock_id)
                self.assertIsNone(self.run_operations.get_physical_resource_reservation(lock_id))

        self._reopen_database()
        quarantining = self.store.list_quarantining_physical_resource_lock_ids()
        for lock_id in locks:
            self.assertIn(lock_id, quarantining)


if __name__ == "__main__":
    unittest.main()
