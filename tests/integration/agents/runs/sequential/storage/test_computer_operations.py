"""Selected T1/T2 computer persistence through the actual application fact owner."""

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    revoke_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
    build_sequential_run_computer_execution_terminal,
    terminalize_sequential_run_computer_operation,
)
from branespace.kernel.domain.extensions.runtime import RunState
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.sequential_computer_executions import (
    SequentialRunComputerExecutionPersistenceError,
    SequentialRunComputerExecutionResourceLockedError,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from tests.integration.agents.runs.sequential.storage.computer_operation_fixture import (
    SelectedComputerOperationFixture,
)
from tests.integration.substrate.restore.native import fixture


class SelectedComputerOperationContract(SelectedComputerOperationFixture):
    def fixture_execute(self, session, statement, values=()):
        return session._connection.execute(statement, values)

    def test_known_outcome_records_one_operation_and_releases_reservation(self):
        self.reserve()
        self.assertTrue(self.facts.t1_confirmed)
        self.assertFalse(self.facts.provider_started)
        self.assertEqual(self.operation().state.value, "intent_recorded")
        self.assertEqual(self.reservation().operation_id, self.operation_id)
        self.assertEqual(
            self.writer.computer_quarantine.list_quarantining_physical_resource_lock_ids(),
            (self.lock_id,),
        )
        self.settle()
        self.assertTrue(self.facts.t2_confirmed)
        self.assertFalse(self.facts.provider_started)
        operation = self.operation()
        self.assertEqual(
            (operation.state.value, operation.provider_outcome),
            ("terminal_recorded", "launch_failed"),
        )
        self.assertIsNone(self.reservation())
        self.assertEqual(
            self.writer.computer_quarantine.list_quarantining_physical_resource_lock_ids(), ()
        )
        delegation = self.writer.sequential_delegations.get(self.claim.delegation.delegation_id)
        self.assertEqual(delegation.allowance_reserved, 1)
        self.assertIsNone(delegation.active_operation_id)
        with self.storage.session(readonly=True) as other, other.read_snapshot():
            self.assertEqual(
                other.sequential_computer_operations.get_operation(self.operation_id), operation
            )

    def test_t1_rollback_removes_move_intent_operation_lock_and_allowance(self):
        before = self.writer.events.list_events()
        with self.assertRaisesRegex(RuntimeError, "rollback"), self.writer.transaction() as scope:
            self.reserve_in(scope)
            raise RuntimeError("rollback")
        self.assertEqual(self.writer.events.list_events(), before)
        self.assertEqual(self.writer.runtime.list_moves_for_run(self.claim.run.id), ())
        self.assertIsNone(self.operation())
        self.assertIsNone(self.reservation())
        self.assertEqual(
            self.writer.sequential_delegations.get(self.claim.delegation.delegation_id),
            self.claim.delegation,
        )

    def test_t2_rollback_preserves_intent_reservation_and_spent_allowance(self):
        self.reserve()
        before = self.writer.events.list_events()
        operation, reservation = self.operation(), self.reservation()
        with self.assertRaisesRegex(RuntimeError, "rollback"), self.writer.transaction() as scope:
            self.settle_in(scope)
            raise RuntimeError("rollback")
        self.assertEqual(self.writer.events.list_events(), before)
        self.assertEqual(self.operation(), operation)
        self.assertEqual(self.reservation(), reservation)
        delegation = self.writer.sequential_delegations.get(self.claim.delegation.delegation_id)
        self.assertEqual(
            (delegation.active_operation_id, delegation.allowance_reserved), (self.operation_id, 1)
        )
        self.assertFalse(self.facts.t2_confirmed)

    def test_direct_profile_reservation_blocks_t1_without_a_prefix(self):
        with self.storage.session() as other, other.transaction():
            marker = "?" if isinstance(other._connection, sqlite3.Connection) else "%s"
            self.fixture_execute(
                other,
                "INSERT INTO computer_execution_physical_resource_reservations "
                "(physical_resource_lock_id, operation_schema_id, operation_id, reserved_at) "
                f"VALUES ({', '.join([marker] * 4)})",
                (
                    self.lock_id,
                    "computer.execute.operation_record.v1",
                    str(uuid4()),
                    "2026-08-01T12:00:30Z",
                ),
            )
        reservation = self.reservation()
        before = self.writer.events.list_events()
        with self.assertRaises(SequentialRunComputerExecutionResourceLockedError):
            self.reserve()
        self.assertIsNone(self.operation())
        self.assertEqual(self.reservation(), reservation)
        self.assertEqual(self.writer.events.list_events(), before)
        self.assertEqual(self.writer.runtime.list_moves_for_run(self.claim.run.id), ())

    def test_lost_t1_acknowledgement_keeps_committed_reservation_unconfirmed(self):
        with self._lose_next_commit(), self.assertRaises(TransactionCommitOutcomeUnknownError):
            self.reserve()
        self.assertEqual(self.operation().state.value, "intent_recorded")
        self.assertEqual(self.reservation().operation_id, self.operation_id)
        self.assertFalse(self.facts.t1_confirmed)
        self.assertFalse(self.facts.provider_started)

    def test_lost_t2_acknowledgement_does_not_confirm_or_replay_effect(self):
        self.reserve()
        with self._lose_next_commit(), self.assertRaises(TransactionCommitOutcomeUnknownError):
            self.settle()
        self.assertEqual(self.operation().state.value, "terminal_recorded")
        self.assertIsNone(self.reservation())
        self.assertFalse(self.facts.t2_confirmed)
        self.assertFalse(self.facts.provider_started)
        self.assertEqual(len(self.writer.runtime.list_moves_for_run(self.claim.run.id)), 1)

    @contextmanager
    def _lose_next_commit(self):
        original = self.writer.transactions.transaction

        @contextmanager
        def uncertain(**kwargs):
            with original(**kwargs) as scope:
                yield scope
            raise TransactionCommitOutcomeUnknownError("synthetic lost acknowledgement")

        with patch.object(self.writer.transactions, "transaction", uncertain):
            yield

    def test_foreign_scope_cannot_terminalize(self):
        self.reserve()
        with (
            self.storage.session() as other,
            other.transaction() as scope,
            self.assertRaises(TransactionScopeError),
        ):
            self.writer.sequential_computer_operations.terminalize_operation(
                scope=scope, expected=self.operation(), replacement=self.operation()
            )

    def test_stopped_run_cannot_record_intent(self):
        with self.writer.transaction() as scope:
            self.runtime.transition_run_in_current_transaction(
                scope=scope,
                run_id=self.claim.run.id,
                state=RunState.FAILED,
                actor_id=self.claim.binding.payload["agent_provider_plugin_id"],
            )
        before = self.writer.events.list_events()
        with self.assertRaises(ValueError):
            self.reserve()
        self.assertIsNone(self.operation())
        self.assertIsNone(self.reservation())
        self.assertEqual(self.writer.events.list_events(), before)

    def test_competing_terminal_writers_release_only_once(self):
        self.reserve()
        before = self.operation()
        terminal = build_sequential_run_computer_execution_terminal(
            intent=self.facts._captured_intent,
            intent_event_id=self.intent.intent_event_id,
            response=self.effect.value.response,
            recorded_at="2026-08-01T12:02:00Z",
        )
        with self.writer.transaction():
            event = self.writer.events.append(
                event_type=SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
                actor_id=self.claim.binding.payload["agent_provider_plugin_id"],
                source=SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE,
                payload=terminal.payload,
            )
        after = terminalize_sequential_run_computer_operation(
            before, terminal=terminal, terminal_event_id=event.id
        )

        def finish():
            try:
                with self.storage.session() as other, other.transaction() as scope:
                    other.sequential_computer_operations.terminalize_operation(
                        scope=scope, expected=before, replacement=after
                    )
                return True
            except SequentialRunComputerExecutionPersistenceError:
                return False

        with ThreadPoolExecutor(max_workers=2) as workers:
            self.assertEqual(sorted(workers.map(lambda _: finish(), range(2))), [False, True])
        self.assertEqual(self.operation(), after)
        self.assertIsNone(self.reservation())

    def test_missing_reservation_cannot_be_silently_released(self):
        self.reserve()
        with self.writer.transaction():
            self.fixture_execute(
                self.writer, "DELETE FROM computer_execution_physical_resource_reservations"
            )
        before = self.writer.events.list_events()
        with self.assertRaises(SequentialRunComputerExecutionPersistenceError):
            self.settle()
        self.assertEqual(self.writer.events.list_events(), before)
        self.assertEqual(self.operation().state.value, "intent_recorded")
        self.assertEqual(
            self.writer.computer_quarantine.list_quarantining_physical_resource_lock_ids(),
            (self.lock_id,),
        )

    def test_revocation_preserves_known_effect_settlement_without_refund(self):
        self.reserve()
        with self.writer.transaction() as scope:
            current = self.writer.sequential_delegations.get(self.claim.delegation.delegation_id)
            self.writer.sequential_delegations.compare_and_set(
                scope=scope,
                expected_revision=current.revision,
                expected_state=current.state,
                replacement=revoke_sequential_run_delegation(
                    current, transitioned_at="2026-08-01T12:01:30Z"
                ),
            )
        self.settle()
        current = self.writer.sequential_delegations.get(self.claim.delegation.delegation_id)
        self.assertEqual((current.state.value, current.allowance_reserved), ("revoked", 1))
        self.assertIsNone(current.active_operation_id)
        self.assertIsNone(self.reservation())


class SQLiteSelectedComputerOperationTests(SelectedComputerOperationContract, unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = select_core_storage(self.home).conversation_storage()
        self.arrange_operations()


class PostgreSQLSelectedComputerOperationTests(
    SelectedComputerOperationContract, fixture.PostgreSQLRestoreFixture
):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        self.storage = self.provider()
        self.arrange_operations()

    def test_native_owner_never_opens_sqlite(self):
        with patch.object(sqlite3, "connect", side_effect=AssertionError("SQLite fallback")):
            self.test_known_outcome_records_one_operation_and_releases_reservation()

    def test_foreign_history_cannot_record_intent(self):
        with self.writer.read_snapshot():
            history = self.writer.history.current()
        identity = replace(history.identity, history_id=str(uuid4()))
        foreign = replace(history, identity=identity, history_id=identity.history_id)
        with (
            patch.object(self.writer.sequential_computer_operations, "_expected_history", foreign),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.reserve()

    def test_mixed_participant_cannot_record_intent(self):
        with (
            self.storage.session() as other,
            patch.object(self.writer.sequential_computer_operations, "_events", other.events),
            self.assertRaises(TransactionScopeError),
        ):
            self.reserve()

    def test_terminal_actor_substitution_cannot_release_reservation(self):
        self.reserve()
        before = self.writer.events.list_events()
        append = self.writer.events.append

        def wrong_actor(**values):
            if values["event_type"] == SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE:
                values["actor_id"] = "plugin.foreign"
            return append(**values)

        with (
            patch.object(self.writer.events, "append", side_effect=wrong_actor),
            self.assertRaises(SequentialRunComputerExecutionPersistenceError),
        ):
            self.settle()
        self.assertEqual(self.writer.events.list_events(), before)
        self.assertEqual(self.operation().state.value, "intent_recorded")
        self.assertEqual(self.reservation().operation_id, self.operation_id)

    def test_database_enforces_each_operation_lineage_uniqueness(self):
        from psycopg import errors, sql

        self.reserve()
        self.settle()
        original = dict(self.operation().payload)
        for name, retained in {
            "move": ("move_id",),
            "run_sequence": ("run_id", "move_sequence"),
            "allowance": ("delegation_id", "allowance_ordinal"),
            "request": ("operation_request_commitment",),
            "intent": ("intent_event_id",),
            "terminal": ("terminal_event_id",),
        }.items():
            values = dict(original)
            for key in (
                "operation_id",
                "move_id",
                "run_id",
                "delegation_id",
                "intent_event_id",
                "terminal_event_id",
            ):
                values[key] = str(uuid4())
            values["operation_request_commitment"] = "hmac-sha256:" + "d" * 64
            values.update({key: original[key] for key in retained})
            with (
                self.subTest(index=name),
                self.assertRaises(errors.UniqueViolation) as caught,
                self.writer.transaction(),
            ):
                self.writer._connection.execute(
                    sql.SQL(
                        "INSERT INTO agent_run_sequential_computer_operations ({}) VALUES ({})"
                    ).format(
                        sql.SQL(",").join(map(sql.Identifier, values)),
                        sql.SQL(",").join(sql.Placeholder() for _ in values),
                    ),
                    tuple(values.values()),
                )
            self.assertEqual(
                caught.exception.diag.constraint_name, "sequential_computer_operation_" + name
            )
