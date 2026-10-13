"""Selected cancellation evidence from actual initialization and T1 persistence."""

import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.runs.sequential.execution.currentness.computer import (
    SequentialComputerCurrentnessProof,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    expire_sequential_run_delegation_at_access,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE,
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
    SequentialRunComputerExecutionIntent,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.computer.computer_executions import ComputerExecutionPersistenceError
from tests.integration.agents.runs.sequential.storage.computer_operation_fixture import (
    SelectedComputerOperationFixture,
)
from tests.integration.substrate.restore.native import fixture


class SelectedComputerCancellationContract(SelectedComputerOperationFixture):
    def test_run_operation_read_keeps_exact_run_and_exclusive_cursor(self):
        self.reserve()
        operation = self.operation()
        with self.storage.session(readonly=True) as reader, reader.read_snapshot():
            operations = reader.sequential_computer_operations
            self.assertEqual(
                operations.read_operations_for_run(run_id=self.claim.run.id, limit=1),
                (operation,),
            )
            self.assertEqual(
                operations.read_operations_for_run(
                    run_id=self.claim.run.id, limit=1, after_operation_id=operation.operation_id
                ),
                (),
            )
            self.assertEqual(operations.read_operations_for_run(run_id=str(uuid4()), limit=1), ())
            for limit in (0, True, 257):
                with (
                    self.subTest(limit=limit),
                    self.assertRaises(ValueError),
                ):
                    operations.read_operations_for_run(run_id=self.claim.run.id, limit=limit)

    def arrange_cancellation(self):
        self.arrange_operations()
        with self.writer.read_snapshot():
            self.history = self.writer.history.current()
        # Exercise the real snapshot and Move proof without minting a mounted
        # currentness proof or permission to dispatch/cancel a provider effect.
        self.view = SimpleNamespace(
            _run_resource=SimpleNamespace(
                _storage_provider=self.storage, _storage_history=self.history
            ),
            _app_home=self.home,
            _binding=self.claim.binding,
            _authority_scope=self.claim.authority_scope,
            _run_binding=self.claim.binding.computer_binding,
            _run_policy=self.initial.consent.policy,
            _run_limits=self.initial.consent.limits,
            _direct_binding=SimpleNamespace(physical_resource_lock_id=self.lock_id),
        )
        self.view._require_exact_active_operation_move = MethodType(
            SequentialComputerCurrentnessProof._require_exact_active_operation_move, self.view
        )

    def snapshot(self, *, delegation=None):
        return SequentialComputerCurrentnessProof._cancellation_quarantine_snapshot(
            self.view,
            delegation=delegation
            or self.writer.sequential_delegations.get(self.claim.delegation.delegation_id),
            run_id=self.claim.run.id,
            operation_id=self.operation_id,
        )

    def exclude(self, operation):
        with self.storage.session(readonly=True) as reader, reader.read_snapshot():
            quarantine = reader.computer_quarantine
            return quarantine.list_quarantining_physical_resource_lock_ids_excluding_exact_run_operation(
                operation=operation
            )

    def append_fact(self, event_type, payload, *, source=SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE):
        with self.writer.transaction():
            return self.writer.events.append(
                event_type=event_type,
                actor_id=self.claim.binding.payload["agent_provider_plugin_id"],
                source=source,
                payload=payload,
            )

    def test_application_snapshot_excludes_only_exact_active_operation_without_mutation(self):
        self.reserve()
        before = self.writer.events.list_events()
        operation, reservation = self.operation(), self.reservation()
        self.assertEqual(self.snapshot(), ())
        self.assertEqual(self.operation(), operation)
        self.assertEqual(self.reservation(), reservation)
        self.assertEqual(self.writer.events.list_events(), before)
        self.assertEqual(
            self.writer.computer_quarantine.list_quarantining_physical_resource_lock_ids(),
            (self.lock_id,),
        )

    def test_second_unresolved_intent_on_same_resource_remains_quarantined(self):
        self.reserve()
        payload = dict(self.facts._captured_intent.payload)
        payload["operation_id"] = str(uuid4())
        self.append_fact(
            SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
            SequentialRunComputerExecutionIntent(payload).payload,
        )
        self.assertEqual(self.snapshot(), (self.lock_id,))
        self.assertEqual(self.exclude(self.operation()), (self.lock_id,))

    def test_duplicate_canonical_intent_cannot_be_excluded(self):
        self.reserve()
        operation = self.operation()
        self.append_fact(
            SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE, self.facts._captured_intent.payload
        )
        with self.assertRaises(ComputerExecutionPersistenceError):
            self.snapshot()
        with self.assertRaises(ComputerExecutionPersistenceError):
            self.exclude(operation)

    def test_any_canonical_terminal_evidence_prevents_exclusion(self):
        self.reserve()
        operation = self.operation()
        # Even incomplete terminal evidence makes cancellation's active proof
        # unavailable; it never guesses whether that effect actually settled.
        self.append_fact(
            SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
            {"operation_id": self.operation_id},
        )
        with self.assertRaisesRegex(ValueError, "terminal evidence"):
            self.snapshot()
        with self.assertRaises(ComputerExecutionPersistenceError):
            self.exclude(operation)

    def test_foreign_source_terminal_evidence_blocks_application_snapshot(self):
        self.reserve()
        self.append_fact(
            SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
            {"operation_id": self.operation_id},
            source="foreign-source",
        )
        with self.assertRaisesRegex(ValueError, "terminal evidence"):
            self.snapshot()

    def test_missing_reservation_cannot_be_excluded(self):
        self.reserve()
        operation = self.operation()
        with self.writer.transaction():
            self.writer._connection.execute(
                "DELETE FROM computer_execution_physical_resource_reservations"
            )
        with self.assertRaisesRegex(ValueError, "reservation"):
            self.snapshot()
        with self.assertRaises(ComputerExecutionPersistenceError):
            self.exclude(operation)

    def test_reservation_timestamp_substitution_cannot_be_excluded(self):
        self.reserve()
        operation = self.operation()
        with self.writer.transaction():
            self.writer._connection.execute(
                "UPDATE computer_execution_physical_resource_reservations "
                "SET reserved_at = '2026-08-01T12:01:01Z'"
            )
        with self.assertRaisesRegex(ValueError, "reservation"):
            self.snapshot()
        with self.assertRaises(ComputerExecutionPersistenceError):
            self.exclude(operation)

    def test_missing_operation_projection_cannot_be_excluded(self):
        self.reserve()
        operation = self.operation()
        with self.writer.transaction():
            self.writer._connection.execute("DELETE FROM agent_run_sequential_computer_operations")
        with self.assertRaisesRegex(ValueError, "projection"):
            self.snapshot()
        with self.assertRaises(ComputerExecutionPersistenceError):
            self.exclude(operation)

    def test_completed_move_cannot_prove_active_cancellation(self):
        self.reserve()
        with self.writer.transaction() as scope:
            self.runtime.transition_move_in_current_transaction(
                scope=scope,
                move_id=self.move.id,
                state=MoveState.COMPLETED,
                actor_id=self.claim.binding.payload["agent_provider_plugin_id"],
            )
        with self.assertRaisesRegex(ValueError, "Move"):
            self.snapshot()
        self.assertEqual(self.operation().state.value, "intent_recorded")
        self.assertEqual(self.reservation().operation_id, self.operation_id)

    def test_settled_operation_cannot_be_used_as_an_active_exclusion(self):
        self.reserve()
        prior = self.operation()
        self.settle()
        for operation in (prior, self.operation()):
            with (
                self.subTest(state=operation.state),
                self.assertRaises(ComputerExecutionPersistenceError),
            ):
                self.exclude(operation)

    def test_changed_captured_history_cannot_prove_cancellation(self):
        self.reserve()
        identity = replace(self.history.identity, history_id=str(uuid4()))
        self.view._run_resource._storage_history = replace(
            self.history, identity=identity, history_id=identity.history_id
        )
        with self.assertRaises((CoreStorageUnavailable, ConversationStorageError)):
            self.snapshot()
        self.assertEqual(self.reservation().operation_id, self.operation_id)

    def test_expired_delegation_retains_only_exact_original_t1_lineage(self):
        self.reserve()
        current = self.writer.sequential_delegations.get(self.claim.delegation.delegation_id)
        expired = expire_sequential_run_delegation_at_access(
            current, expected_revision=current.revision, observed_at=current.scope.expires_at
        )
        self.assertEqual(self.snapshot(delegation=expired), ())
        with self.assertRaisesRegex(ValueError, "revision"):
            self.snapshot(delegation=replace(expired, revision=expired.revision + 1))

    def test_malformed_other_canonical_intent_fails_closed(self):
        self.reserve()
        self.append_fact(SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE, {})
        with self.assertRaises(ComputerExecutionPersistenceError):
            self.snapshot()


class SQLiteSelectedComputerCancellationTests(
    SelectedComputerCancellationContract, unittest.TestCase
):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = select_core_storage(self.home).conversation_storage()
        self.arrange_cancellation()


class PostgreSQLSelectedComputerCancellationTests(
    SelectedComputerCancellationContract, fixture.PostgreSQLRestoreFixture
):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        self.storage = self.provider()
        self.arrange_cancellation()

    def test_native_snapshot_never_opens_sqlite(self):
        self.reserve()
        with patch.object(sqlite3, "connect", side_effect=AssertionError("SQLite fallback")):
            self.assertEqual(self.snapshot(), ())

    def test_concurrent_settlement_does_not_mix_snapshot_generations(self):
        self.reserve()
        original = type(self.writer.sequential_computer_operations).get_operation
        settled = False

        def get_operation(reader, operation_id):
            nonlocal settled
            operation = original(reader, operation_id)
            if reader._connection is not self.writer._connection and not settled:
                settled = True
                self.settle()
            return operation

        with patch.object(
            type(self.writer.sequential_computer_operations), "get_operation", get_operation
        ):
            self.assertEqual(self.snapshot(), ())
        self.assertTrue(settled)
        self.assertEqual(self.operation().state.value, "terminal_recorded")
        self.assertIsNone(self.reservation())
        with self.assertRaisesRegex(ValueError, "lineage"):
            self.snapshot()

    def test_foreign_transaction_participant_cannot_exclude_operation(self):
        self.reserve()
        operation = self.operation()
        quarantine = self.writer.computer_quarantine
        with (
            self.storage.session(readonly=True) as other,
            patch.object(quarantine, "_transactions", other.transactions),
            self.assertRaises(ComputerExecutionPersistenceError),
        ):
            quarantine.list_quarantining_physical_resource_lock_ids_excluding_exact_run_operation(
                operation=operation
            )
