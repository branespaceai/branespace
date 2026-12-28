"""Selected cancellation evidence from actual initialization and T1 persistence."""

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from threading import Event, Thread, get_ident
from types import MethodType, SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.sequential.execution.currentness.computer import (
    SequentialComputerCurrentnessProof,
)
from branespace.app.services.agents.tools.preparation.observations import PreparationObservations
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE,
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
)
from branespace.kernel.ports.computer.computer_executions import ComputerExecutionPersistenceError
from tests.integration.agents.runs.sequential.storage.computer_operation_fixture import (
    SelectedComputerOperationFixture,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native import fixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.extensions.catalog_graph import write_graph_fixture
from tests.support.substrate.home import initialized_home


class SelectedComputerCancellationContract(SelectedComputerOperationFixture):
    def quarantine_owner(self):
        return PreparationObservations(
            provider=self.storage, history=self.history, require_local=lambda: None
        )

    def prompt_quarantine(self, owner):
        with owner.stage() as stage:
            return self.quarantine_in_session(stage.session)

    def quarantine_in_session(self, session, *, observe=True):
        calls = []
        previous = sys.getprofile()
        self.quarantine_dialect = type(session.transactions).__module__.split(".")[2]
        if self.quarantine_dialect == "sqlite":
            from branespace.data_layer.sqlite.computer_executions.evidence import (
                _SQLiteComputerExecutionEvidence,
            )

            reader_type = _SQLiteComputerExecutionEvidence
        else:
            reader_type = type(session.computer_quarantine)
        self.quarantine_reader_type = reader_type
        if not hasattr(self, "quarantine_read_code"):
            self.quarantine_read_code = reader_type._raise_for_orphan_operation_projection.__code__
        proof = session.observe_prompt_reads(dependency=None) if observe else None

        def profile(frame, event, argument):
            if event == "call" and frame.f_code is self.quarantine_read_code:
                calls.append(True)
            if previous is not None:
                previous(frame, event, argument)

        sys.setprofile(profile)
        try:
            result = session.computer_quarantine.list_quarantining_physical_resource_lock_ids()
        finally:
            sys.setprofile(previous)
        return result, len(calls), proof is not None

    def assert_warm_quarantine(self, owner, expected):
        result, reads, proved = self.prompt_quarantine(owner)
        self.assertEqual(result, expected)
        if self.quarantine_dialect in {"sqlite", "oracle"}:
            self.assertTrue(proved, "selected fixture must supply the complete counter proof")
            self.assertEqual(reads, 0)
        else:
            # Conservative native adapters may reconstruct instead of admitting reuse.
            self.assertIn(reads, (0, 1))
            if reads == 0:
                self.assertTrue(proved)

    def test_quarantine_unlocked_writer_keeps_ordinary_fresh_reads(self):
        from branespace.data_layer.common.transactions.observations import (
            fixed_writer_reads_excluded,
        )

        self.reserve()
        expected = (self.lock_id,)
        with (
            self.storage.phase_session(expected_history=self.history) as owner,
            owner.admitted_transaction() as (session, _, _),
        ):
            self.assertIsNone(getattr(session, "_prompt_observations", None))
            excluded = fixed_writer_reads_excluded(session)
            first = self.quarantine_in_session(session, observe=False)
            second = self.quarantine_in_session(session, observe=False)
            self.assertEqual(first[:2], (expected, 1))
            self.assertEqual(second[0], expected)
            if not excluded:
                self.assertEqual(second[1], 1)
            else:
                self.assertIn(second[1], (0, 1))

    def test_prompt_quarantine_duplicate_terminal_never_reuses_released_lock(self):
        self.reserve()
        self.settle()
        terminal = next(
            event
            for event in self.events()
            if event.event_type == SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE
            and event.payload.get("operation_id") == self.operation_id
        )
        with self.quarantine_owner() as owner:
            self.assertEqual(self.prompt_quarantine(owner)[:2], ((), 1))
            self.assert_warm_quarantine(owner, ())
            self.append_fact(terminal.event_type, terminal.payload)
            self.assertEqual(self.prompt_quarantine(owner)[:2], ((self.lock_id,), 1))

    def test_prompt_quarantine_terminal_orphan_cannot_reuse_empty_inventory(self):
        from tests.support.computer.persistence import facts
        from tests.support.computer.persistence.scenarios import ComputerExecutionScenario

        with self.storage.session() as session:
            scenario = ComputerExecutionScenario()
            scenario.assertEqual = self.assertEqual
            scenario.store, scenario.transactions, scenario.events = (
                session.computer_executions,
                session,
                session.events,
            )
            prepared = scenario._prepare(facts._prepared_challenge(931))
            approved = scenario._approve(prepared, now=facts.ONE_MINUTE_LATER)
            _, _, operation, intent = scenario._record_intent(
                approved,
                authority_id=facts._uuid(931001),
                operation_id=facts._uuid(931002),
                recorded_at=facts.ONE_MINUTE_LATER,
            )
            terminal, _ = scenario._terminalize(
                operation, intent, recorded_at=facts.TWO_MINUTES_LATER
            )
        self.assertEqual(terminal.state.value, "terminal_recorded")
        with self.quarantine_owner() as owner:
            self.assertEqual(self.prompt_quarantine(owner)[:2], ((), 1))
            self.assert_warm_quarantine(owner, ())
            with self.storage.session() as writer, writer.transaction():
                unrelated = writer.events.append(
                    event_type="fixture.quarantine.unrelated",
                    source="fixture",
                    actor_id=None,
                    payload={},
                )
                table = (
                    "[__core__].computer_execution_operations"
                    if self.quarantine_dialect == "sqlserver"
                    else "computer_execution_operations"
                )
                # Keep the event FK valid while removing this terminal projection's
                # canonical intent. State alone must not exempt it from inspection.
                write_graph_fixture(
                    writer,
                    f"UPDATE {table} SET intent_event_id=? WHERE operation_id=?",
                    (unrelated.id, terminal.operation_id),
                )
            with self.assertRaises(ComputerExecutionPersistenceError):
                self.prompt_quarantine(owner)

    def arrange_cancellation(self):
        self.arrange_operations()
        self.history = self.run_storage.history
        self.run_id = self.claim.run.id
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
        current = delegation or self.delegation()
        with (
            self.storage.phase_session(expected_history=self.history) as owner,
            owner.admitted_read() as (session, _),
        ):
            return SequentialComputerCurrentnessProof._cancellation_quarantine_snapshot(
                self.view,
                storage_session=session,
                delegation=current,
                run_id=self.run_id,
                operation_id=self.operation_id,
            )

    def exclude(self, operation):
        with self.storage.session(readonly=True) as reader, reader.read_snapshot():
            quarantine = reader.computer_quarantine
            return quarantine.list_quarantining_physical_resource_lock_ids_excluding_exact_run_operation(
                operation=operation
            )

    def append_fact(self, event_type, payload, *, source=SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE):
        with self.storage.session() as writer, writer.transaction():
            return writer.events.append(
                event_type=event_type,
                actor_id=self.claim.binding.payload["agent_provider_plugin_id"],
                source=source,
                payload=payload,
            )

    def test_application_snapshot_excludes_only_exact_active_operation_without_mutation(self):
        self.reserve()
        before = self.events()
        operation, reservation = self.operation(), self.reservation()
        self.assertEqual(self.snapshot(), ())
        self.assertEqual(self.operation(), operation)
        self.assertEqual(self.reservation(), reservation)
        self.assertEqual(self.events(), before)
        self.assertEqual(
            self.quarantine(),
            (self.lock_id,),
        )

    def test_foreign_source_terminal_evidence_blocks_application_snapshot(self):
        self.reserve()
        self.append_fact(
            SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
            {"operation_id": self.operation_id},
            source="foreign-source",
        )
        with self.assertRaisesRegex(ValueError, "terminal evidence"):
            self.snapshot()

    def test_missing_operation_projection_cannot_be_excluded(self):
        self.reserve()
        operation = self.operation()
        with self.storage.session() as writer, writer.transaction():
            writer._connection.execute("DELETE FROM agent_run_sequential_computer_operations")
        with self.assertRaisesRegex(ValueError, "projection"):
            self.snapshot()
        with self.assertRaises(ComputerExecutionPersistenceError):
            self.exclude(operation)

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

    def test_malformed_other_canonical_intent_fails_closed(self):
        self.reserve()
        self.append_fact(SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE, {})
        with self.assertRaises(ComputerExecutionPersistenceError):
            self.snapshot()


class SQLiteSelectedComputerCancellationTests(
    SelectedComputerCancellationContract, unittest.TestCase
):
    def setUp(self):
        self.home = initialized_home(self.enterContext(tempfile.TemporaryDirectory()))
        self.storage = self.enterContext(select_core_storage(self.home)).conversation_storage()
        self.arrange_cancellation()


class PostgreSQLSelectedComputerCancellationTests(
    SelectedComputerCancellationContract, fixture.PostgreSQLRestoreFixture
):
    def setUp(self):
        from tests.integration.relevance.storage.fixture import select_initialized_native_provider

        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        self.storage = select_initialized_native_provider(
            self,
            self.provider(),
            engine="postgresql",
            identity=self.identity,
        )
        self.arrange_cancellation()

    def test_native_snapshot_never_opens_sqlite(self):
        self.reserve()
        with patch.object(sqlite3, "connect", side_effect=AssertionError("SQLite fallback")):
            self.assertEqual(self.snapshot(), ())

    def test_concurrent_settlement_does_not_mix_snapshot_generations(self):
        self.reserve()
        delegation = self.delegation()
        with self.run_storage.read("fixture.capture.operation_type") as phase:
            operations_type = type(phase.session.sequential_computer_operations)
        original = operations_type.get_operation
        observed, settled = Event(), Event()
        results, failures = [], []

        def get_operation(reader, operation_id):
            operation = original(reader, operation_id)
            if get_ident() == snapshot_thread.ident and not observed.is_set():
                observed.set()
                if not settled.wait(10):
                    raise AssertionError("concurrent settlement did not complete")
            return operation

        def read_snapshot():
            try:
                results.append(self.snapshot(delegation=delegation))
            except BaseException as error:
                failures.append(error)
            finally:
                observed.set()

        snapshot_thread = Thread(target=read_snapshot)
        with patch.object(operations_type, "get_operation", get_operation):
            snapshot_thread.start()
            try:
                self.assertTrue(observed.wait(10), "snapshot did not observe the operation")
                if failures:
                    raise failures[0]
                self.settle()
            finally:
                settled.set()
                snapshot_thread.join(10)
        self.assertFalse(snapshot_thread.is_alive())
        if failures:
            raise failures[0]
        self.assertEqual(results, [()])
        self.assertEqual(self.operation().state.value, "terminal_recorded")
        self.assertIsNone(self.reservation())
        with self.assertRaisesRegex(ValueError, "lineage"):
            self.snapshot()

    def test_foreign_transaction_participant_cannot_exclude_operation(self):
        self.reserve()
        operation = self.operation()
        with self.run_storage.read("fixture.capture.foreign_participant") as other:
            foreign = other.session.transactions
        with self.run_storage.read("fixture.inspect.quarantine") as phase:
            quarantine = phase.session.computer_quarantine
            with (
                patch.object(quarantine, "_transactions", foreign),
                self.assertRaises(ComputerExecutionPersistenceError),
            ):
                quarantine.list_quarantining_physical_resource_lock_ids_excluding_exact_run_operation(
                    operation=operation
                )


class _NativeCancellationSetup:
    def setUp(self):
        fixture = self.fixture_type()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        self.storage = fixture.provider()
        self.arrange_cancellation()


class MySQLSelectedComputerCancellationTests(
    SelectedComputerCancellationContract,
    _NativeCancellationSetup,
    MySQLRestoreFixture,
):
    fixture_type = MySQLRestoreFixture


class OracleSelectedComputerCancellationTests(
    SelectedComputerCancellationContract,
    _NativeCancellationSetup,
    OracleRestoreFixture,
):
    fixture_type = OracleRestoreFixture


class SQLServerSelectedComputerCancellationTests(
    SelectedComputerCancellationContract,
    _NativeCancellationSetup,
    SQLServerRestoreFixture,
):
    fixture_type = SQLServerRestoreFixture
