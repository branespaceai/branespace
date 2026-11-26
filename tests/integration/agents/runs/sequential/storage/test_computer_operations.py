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
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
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
    parameter_marker = "?"

    def fixture_execute(self, session, statement, values=()):
        return session._connection.execute(statement, values)

    def test_known_outcome_records_one_operation_and_releases_reservation(self):
        self.reserve()
        self.assertTrue(self.facts.t1_confirmed)
        self.assertFalse(self.facts.provider_started)
        self.assertEqual(self.operation().state.value, "intent_recorded")
        self.assertEqual(self.reservation().operation_id, self.operation_id)
        self.assertEqual(
            self.quarantine(),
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
        self.assertEqual(self.quarantine(), ())
        delegation = self.delegation()
        self.assertEqual(delegation.allowance_reserved, 1)
        self.assertIsNone(delegation.active_operation_id)
        with self.storage.session(readonly=True) as other, other.read_snapshot():
            self.assertEqual(
                other.sequential_computer_operations.get_operation(self.operation_id), operation
            )

    def test_t1_rollback_removes_move_intent_operation_lock_and_allowance(self):
        before = self.events()
        with (
            self.assertRaisesRegex(RuntimeError, "rollback"),
            self.run_storage.write("fixture.computer.rollback_intent") as phase,
        ):
            self.reserve_in(phase)
            raise RuntimeError("rollback")
        self.assertEqual(self.events(), before)
        self.assertEqual(self.moves(), ())
        self.assertIsNone(self.operation())
        self.assertIsNone(self.reservation())
        self.assertEqual(
            self.delegation(),
            self.claim.delegation,
        )

    def test_t2_rollback_preserves_intent_reservation_and_spent_allowance(self):
        self.reserve()
        before = self.events()
        operation, reservation = self.operation(), self.reservation()
        with (
            self.assertRaisesRegex(RuntimeError, "rollback"),
            self.run_storage.write("fixture.computer.rollback_settle") as phase,
        ):
            self.settle_in(phase)
            raise RuntimeError("rollback")
        self.assertEqual(self.events(), before)
        self.assertEqual(self.operation(), operation)
        self.assertEqual(self.reservation(), reservation)
        delegation = self.delegation()
        self.assertEqual(
            (delegation.active_operation_id, delegation.allowance_reserved), (self.operation_id, 1)
        )
        self.assertFalse(self.facts.t2_confirmed)

    def test_direct_profile_reservation_blocks_t1_without_a_prefix(self):
        with self.storage.session() as other, other.transaction():
            marker = self.parameter_marker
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
        before = self.events()
        with self.assertRaises(SequentialRunComputerExecutionResourceLockedError):
            self.reserve()
        self.assertIsNone(self.operation())
        self.assertEqual(self.reservation(), reservation)
        self.assertEqual(self.events(), before)
        self.assertEqual(self.moves(), ())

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
        self.assertEqual(len(self.moves()), 1)

    @contextmanager
    def _lose_next_commit(self):
        original = RunStorage.write

        @contextmanager
        def uncertain(owner, operation):
            with original(owner, operation) as phase:
                yield phase
            if owner is self.run_storage:
                raise TransactionCommitOutcomeUnknownError("synthetic lost acknowledgement")

        with patch.object(RunStorage, "write", uncertain):
            yield

    def test_foreign_scope_cannot_terminalize(self):
        self.reserve()
        operation = self.operation()
        with self.run_storage.write("fixture.computer.foreign_scope") as other:
            foreign_scope = other.scope
        with (
            self.run_storage.write("fixture.computer.local_scope") as phase,
            self.assertRaises(TransactionScopeError),
        ):
            phase.session.sequential_computer_operations.terminalize_operation(
                scope=foreign_scope,
                expected=operation,
                replacement=operation,
            )

    def test_stopped_run_cannot_record_intent(self):
        with self.run_storage.write("fixture.run.fail") as phase:
            phase.session.runtime_commands.transition_run_in_current_transaction(
                scope=phase.scope,
                run_id=self.claim.run.id,
                state=RunState.FAILED,
                actor_id=self.claim.binding.payload["agent_provider_plugin_id"],
            )
        before = self.events()
        with self.assertRaises(ValueError):
            self.reserve()
        self.assertIsNone(self.operation())
        self.assertIsNone(self.reservation())
        self.assertEqual(self.events(), before)

    def test_competing_terminal_writers_release_only_once(self):
        self.reserve()
        before = self.operation()
        terminal = build_sequential_run_computer_execution_terminal(
            intent=self.facts._captured_intent,
            intent_event_id=self.intent.intent_event_id,
            response=self.effect.value.response,
            recorded_at="2026-08-01T12:02:00Z",
        )
        with self.storage.session() as writer, writer.transaction():
            event = writer.events.append(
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
        with self.storage.session() as writer, writer.transaction():
            self.fixture_execute(
                writer, "DELETE FROM computer_execution_physical_resource_reservations"
            )
        before = self.events()
        with self.assertRaises(SequentialRunComputerExecutionPersistenceError):
            self.settle()
        self.assertEqual(self.events(), before)
        self.assertEqual(self.operation().state.value, "intent_recorded")
        self.assertEqual(
            self.quarantine(),
            (self.lock_id,),
        )

    def test_revocation_preserves_known_effect_settlement_without_refund(self):
        self.reserve()
        with self.run_storage.write("fixture.delegation.revoke") as phase:
            current = phase.session.sequential_delegations.get(self.claim.delegation.delegation_id)
            phase.session.sequential_delegations.compare_and_set(
                scope=phase.scope,
                expected_revision=current.revision,
                expected_state=current.state,
                replacement=revoke_sequential_run_delegation(
                    current, transitioned_at="2026-08-01T12:01:30Z"
                ),
            )
        self.settle()
        current = self.delegation()
        self.assertEqual((current.state.value, current.allowance_reserved), ("revoked", 1))
        self.assertIsNone(current.active_operation_id)
        self.assertIsNone(self.reservation())


class SQLiteSelectedComputerOperationTests(SelectedComputerOperationContract, unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = self.enterContext(select_core_storage(self.home)).conversation_storage()
        self.arrange_operations()


class PostgreSQLSelectedComputerOperationTests(
    SelectedComputerOperationContract, fixture.PostgreSQLRestoreFixture
):
    parameter_marker = "%s"

    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        self.storage = self.provider()
        self.arrange_operations()

    def test_native_owner_never_opens_sqlite(self):
        with patch.object(sqlite3, "connect", side_effect=AssertionError("SQLite fallback")):
            self.test_known_outcome_records_one_operation_and_releases_reservation()

    def test_foreign_history_cannot_record_intent(self):
        history = self.run_storage.history
        identity = replace(history.identity, history_id=str(uuid4()))
        foreign = replace(history, identity=identity, history_id=identity.history_id)
        with (
            self.assertRaises(CoreStorageUnavailable),
            self.run_storage.write("fixture.computer.foreign_history") as phase,
            patch.object(
                phase.session.sequential_computer_operations, "_expected_history", foreign
            ),
        ):
            self.reserve_in(phase)

    def test_mixed_participant_cannot_record_intent(self):
        with self.run_storage.read("fixture.capture.foreign_events") as other:
            foreign_events = other.session.events
        with (
            self.assertRaises(TransactionScopeError),
            self.run_storage.write("fixture.computer.foreign_participant") as phase,
            patch.object(phase.session.sequential_computer_operations, "_events", foreign_events),
        ):
            self.reserve_in(phase)

    def test_terminal_actor_substitution_cannot_release_reservation(self):
        self.reserve()
        before = self.events()
        with (
            self.assertRaises(SequentialRunComputerExecutionPersistenceError),
            self.run_storage.write("fixture.computer.foreign_actor") as phase,
        ):
            append = phase.session.events.append_in_current_transaction

            def wrong_actor(**values):
                if values["event_type"] == SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE:
                    values["actor_id"] = "plugin.foreign"
                return append(**values)

            with patch.object(phase.session.events, "append_in_current_transaction", wrong_actor):
                self.settle_in(phase)
        self.assertEqual(self.events(), before)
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
                self.storage.session() as writer,
                self.assertRaises(errors.UniqueViolation) as caught,
                writer.transaction(),
            ):
                writer._connection.execute(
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
