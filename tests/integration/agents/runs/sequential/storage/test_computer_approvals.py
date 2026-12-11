"""Real per-operation ceremony and atomic approval custody on selected stores."""

import importlib
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    reserve_sequential_run_delegation_operation,
    revoke_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApproval,
    SequentialComputerOperationApprovalState,
    approve_sequential_computer_operation_approval,
)
from branespace.kernel.domain.extensions.runtime import JobState, RunState
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalActiveError,
    SequentialComputerOperationApprovalPersistenceError,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.agents.runs.sequential.computer import (
    test_operation_approval_ceremony as ceremony,
)
from tests.integration.agents.runs.sequential.computer import (
    test_operation_approval_sqlite_projection as records,
)
from tests.integration.substrate.restore.native import fixture


class _SelectedCeremonyAliases:
    _cases = ceremony.SequentialComputerOperationApprovalCeremonyTests
    test_ceremony_consumes = (
        _cases.test_t0_parks_content_free_then_t1_consumes_with_same_reservation
    )
    test_denial_and_expiry = _cases.test_exact_denial_and_expiry_create_no_t1_facts
    test_absent_presenter = _cases.test_explicit_absent_presenter_fails_before_t0
    test_expiry_before_dispatch = (
        _cases.test_approved_custody_expiry_before_t1_terminalizes_without_facts
    )
    test_cancellation_during_review = _cases.test_cancellation_wins_while_callback_is_parked
    test_process_quarantine = _cases.test_process_quarantine_rejects_before_t0


class SelectedApprovalContract:
    _cases = ceremony.SequentialComputerOperationApprovalCeremonyTests
    _records = records.SequentialComputerOperationApprovalSQLiteTests
    _ceremony = _cases._ceremony
    _assert_no_t1_facts = _cases._assert_no_t1_facts
    _read_approval = _cases._read_approval
    _read_delegation = _cases._read_delegation
    parameter_marker = "?"

    def arrange(self):
        with self.storage.session() as writer:
            transactions = writer.transactions
            delegations = writer.sequential_delegations
            self.delegation = self.active = records._delegation()
            runtime = RuntimeService(
                runtime=writer.runtime, events=writer.events, transactions=transactions
            )
            payload = {
                "schema_id": "agent.run.sequential.job_metadata.v1",
                "invocation_id": self.active.scope.invocation_id,
                "delegation_id": self.active.delegation_id,
                "delegation_scope_digest": self.active.delegation_scope_digest,
                "plan_commitment": records._PLAN_COMMITMENT,
            }
            runtime_module = importlib.import_module(type(writer.runtime).__module__)
            with (
                writer.transaction() as scope,
                patch.object(
                    runtime_module,
                    "uuid",
                    SimpleNamespace(
                        uuid4=Mock(
                            side_effect=(
                                UUID(self.active.scope.job_id),
                                UUID(self.active.scope.run_id),
                            )
                        )
                    ),
                ),
            ):
                self.history = writer.history.require_current(None, scope=scope)
                job = runtime.create_job_in_current_transaction(
                    scope=scope,
                    job_type="agent.run.v1",
                    payload=payload,
                    actor_id="local.node.operator",
                )
                runtime.transition_job_in_current_transaction(
                    scope=scope,
                    job_id=job.id,
                    state=JobState.RUNNING,
                    actor_id="local.node.operator",
                )
                run = runtime.create_run_in_current_transaction(
                    scope=scope, job_id=job.id, actor_id="local.node.operator"
                )
                runtime.transition_run_in_current_transaction(
                    scope=scope,
                    run_id=run.id,
                    state=RunState.RUNNING,
                    actor_id="local.node.operator",
                )
                delegations.create(scope=scope, delegation=self.active)
        self.run_storage = self.enterContext(closing(RunStorage(self.storage, self.history)))

    def _count(self, table):
        assert table in {
            "moves",
            "agent_run_sequential_computer_operations",
            "computer_execution_physical_resource_reservations",
            "agent_run_sequential_computer_operation_approvals",
        }
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            row = session._connection.execute(f"SELECT COUNT(*) AS total FROM {table}").fetchone()
            return row["total"]

    def prepared(self, ordinal=1):
        return records._prepared(self.active, ordinal=ordinal)[1]

    def approve(self):
        prepared = self.prepared()
        approved = approve_sequential_computer_operation_approval(
            prepared,
            approval_id=prepared.approval_id,
            approval_plan_commitment=prepared.payload["approval_plan_commitment"],
            presenter_nonce=prepared.payload["presenter_nonce"],
            transitioned_at="2026-07-26T12:02:00Z",
        )
        with self.run_storage.write("fixture.approval.record") as phase:
            scope = phase.scope
            phase.session.sequential_computer_approvals.create_prepared(
                scope=scope, approval=prepared
            )
            phase.session.sequential_computer_approvals.compare_and_set(
                scope=scope,
                expected=prepared,
                replacement=approved,
            )
        return approved

    def test_atomic_consumption_rollback(self):
        approved = self.approve()
        reserved = reserve_sequential_run_delegation_operation(
            self.active,
            expected_revision=self.active.revision,
            operation_id=approved.payload["operation_id"],
            transitioned_at="2026-07-26T12:03:00Z",
        )

        def consume(phase):
            consumed = phase.session.sequential_computer_approvals.consume_in_current_transaction(
                scope=phase.scope,
                expected=approved,
                transitioned_at="2026-07-26T12:03:00Z",
            )
            persisted = phase.session.sequential_delegations.compare_and_set(
                scope=phase.scope,
                expected_revision=self.active.revision,
                expected_state=self.active.state,
                replacement=reserved,
            )
            return consumed, persisted

        with (
            self.assertRaisesRegex(RuntimeError, "prove rollback"),
            self.run_storage.write("fixture.approval.rollback") as phase,
        ):
            consume(phase)
            raise RuntimeError("prove rollback")
        self.assertEqual(self._read_approval(approved.approval_id), approved)
        self.assertEqual(self._read_delegation(), self.active)
        with self.run_storage.write("fixture.approval.consume") as phase:
            consumed, persisted = consume(phase)
            self.assertIsNone(
                phase.session.sequential_computer_approvals.get_nonterminal_for_run(
                    self.active.scope.run_id,
                )
            )
        self.assertIs(consumed.state, SequentialComputerOperationApprovalState.CONSUMED)
        self.assertEqual(persisted, reserved)

    def test_restart_preserves_content_free_record_without_live_custody(self):
        approved = self.approve()
        with self.storage.session(readonly=True) as other, other.read_snapshot():
            self.assertEqual(
                other.sequential_computer_approvals.get_by_id(approved.approval_id), approved
            )
            self.assertEqual(
                other.sequential_delegations.get(self.active.delegation_id), self.active
            )
        self.assertNotIn("request", approved.payload)
        self.assertNotIn(records._TOKEN, repr(approved.payload))
        self._assert_no_t1_facts()

    def test_only_one_nonterminal_approval_can_be_prepared(self):
        prepared = self.prepared()
        with self.run_storage.write("fixture.approval.record") as phase:
            scope = phase.scope
            phase.session.sequential_computer_approvals.create_prepared(
                scope=scope, approval=prepared
            )
        with (
            self.assertRaises(SequentialComputerOperationApprovalActiveError),
            self.run_storage.write("fixture.approval.record") as phase,
        ):
            scope = phase.scope
            phase.session.sequential_computer_approvals.create_prepared(
                scope=scope, approval=self.prepared(2)
            )
        self.assertEqual(self._count("agent_run_sequential_computer_operation_approvals"), 1)

    def test_delegation_revision_change_prevents_consumption(self):
        approved = self.approve()
        with self.run_storage.write("fixture.approval.record") as phase:
            scope = phase.scope
            phase.session.sequential_delegations.compare_and_set(
                scope=scope,
                expected_revision=self.active.revision,
                expected_state=self.active.state,
                replacement=revoke_sequential_run_delegation(
                    self.active, transitioned_at="2026-07-26T12:03:00Z"
                ),
            )
        with (
            self.assertRaises(SequentialComputerOperationApprovalPersistenceError),
            self.run_storage.write("fixture.approval.record") as phase,
        ):
            scope = phase.scope
            phase.session.sequential_computer_approvals.consume_in_current_transaction(
                scope=scope, expected=approved, transitioned_at="2026-07-26T12:03:01Z"
            )
        self.assertEqual(self._read_approval(approved.approval_id), approved)

    def test_stopped_run_cannot_prepare_or_consume(self):
        prepared = self.prepared()
        approved = self.approve()
        with self.run_storage.write("fixture.approval.record") as phase:
            scope = phase.scope
            phase.session.runtime_commands.transition_run_in_current_transaction(
                scope=scope,
                run_id=self.active.scope.run_id,
                state=RunState.FAILED,
                actor_id="local.node.operator",
            )
        for action in (
            lambda scope: phase.session.sequential_computer_approvals.create_prepared(
                scope=scope, approval=prepared
            ),
            lambda scope: (
                phase.session.sequential_computer_approvals.consume_in_current_transaction(
                    scope=scope, expected=approved, transitioned_at="2026-07-26T12:03:00Z"
                )
            ),
        ):
            with (
                self.assertRaises(SequentialComputerOperationApprovalPersistenceError),
                self.run_storage.write("fixture.approval.record") as phase,
            ):
                scope = phase.scope
                action(scope)
        self.assertEqual(self._read_approval(approved.approval_id), approved)

    def test_foreign_transaction_scope_cannot_consume(self):
        approved = self.approve()
        with self.run_storage.write("fixture.approval.foreign_scope") as other:
            foreign_scope = other.scope
        with (
            self.run_storage.write("fixture.approval.local_scope") as phase,
            self.assertRaises(TransactionScopeError),
        ):
            phase.session.sequential_computer_approvals.consume_in_current_transaction(
                scope=foreign_scope, expected=approved, transitioned_at="2026-07-26T12:03:00Z"
            )

    def test_competing_writers_cannot_consume_the_same_approval(self):
        approved = self.approve()

        def consume():
            try:
                with self.storage.session() as session, session.transaction() as scope:
                    session.sequential_computer_approvals.consume_in_current_transaction(
                        scope=scope, expected=approved, transitioned_at="2026-07-26T12:03:00Z"
                    )
                return True
            except SequentialComputerOperationApprovalPersistenceError:
                return False

        with ThreadPoolExecutor(max_workers=2) as workers:
            self.assertEqual(sorted(workers.map(lambda _: consume(), range(2))), [False, True])
        self.assertIs(
            self._read_approval(approved.approval_id).state,
            SequentialComputerOperationApprovalState.CONSUMED,
        )

    def test_durable_reservation_overrides_stale_process_gate(self):
        with self.storage.session() as other, other.transaction():
            marker = self.parameter_marker
            other._connection.execute(
                "INSERT INTO computer_execution_physical_resource_reservations "
                "(physical_resource_lock_id, operation_schema_id, operation_id, reserved_at) "
                f"VALUES ({', '.join([marker] * 4)})",
                (
                    ceremony._DIGEST_1,
                    "computer.execute.operation_record.v1",
                    ceremony._id(301),
                    "2026-07-26T12:00:30Z",
                ),
            )
        gate = ceremony._ProcessGate(quarantined=False)
        presenter = ceremony._Presenter(True)
        with self.assertRaises(ceremony.SequentialComputerOperationApprovalUnavailable):
            self._request_approval(presenter, gate=gate)
        self.assertEqual(gate.inspections, 2)
        self.assertIsNone(presenter.packet)
        self.assertEqual(self._count("agent_run_sequential_computer_operation_approvals"), 0)
        self.assertEqual(self._count("computer_execution_physical_resource_reservations"), 1)
        self.assertEqual(self._count("agent_run_sequential_computer_operations"), 0)
        self.assertEqual(self._count("moves"), 0)
        self.assertEqual(self._read_delegation(), self.active)

    def test_lost_prepare_commit_acknowledgement_returns_no_custody(self):
        self._lost_commit_acknowledgement(1, SequentialComputerOperationApprovalState.PREPARED)

    def test_lost_approval_commit_acknowledgement_returns_no_custody(self):
        self._lost_commit_acknowledgement(2, SequentialComputerOperationApprovalState.APPROVED)

    def _lost_commit_acknowledgement(self, target, persisted_state):
        original = RunStorage.write
        transactions = 0

        @contextmanager
        def lost_acknowledgement(owner, operation):
            nonlocal transactions
            if owner is self.run_storage:
                transactions += 1
            with original(owner, operation) as phase:
                yield phase
            # The actual database commit succeeded; its acknowledgement is lost.
            if owner is self.run_storage and transactions == target:
                raise TransactionCommitOutcomeUnknownError("synthetic lost acknowledgement")

        presenter = ceremony._Presenter(True)
        with (
            patch.object(RunStorage, "write", lost_acknowledgement),
            self.assertRaises(ceremony.SequentialComputerOperationApprovalOutcomeUnknown),
        ):
            self._request_approval(presenter)
        self.assertEqual(transactions, target)
        self.assertEqual(presenter.packet is not None, target == 2)
        with self.storage.session(readonly=True) as other, other.read_snapshot():
            record = other.sequential_computer_approvals.get_by_id(ceremony._id(200))
            self.assertIs(record.state, persisted_state)
        self._assert_no_t1_facts()

    def _request_approval(self, presenter, *, gate=None):
        return self._ceremony(
            presenter=presenter,
            clock=ceremony._Clock("2026-07-26T12:01:00Z", "2026-07-26T12:02:00Z"),
            gate=gate,
        ).approve_operation(
            delegation=self.active,
            preparation=ceremony._Preparation(ceremony._id(101)),
            request=ceremony._request(),
            callback_ordinal=1,
            predicate_ordinal=1,
        )

    def test_valid_record_cannot_substitute_immutable_worker_identity(self):
        prepared = self.prepared()
        payload = dict(prepared.payload, worker_generation_id=str(uuid4()))
        replacement = approve_sequential_computer_operation_approval(
            SequentialComputerOperationApproval.from_payload(payload),
            approval_id=prepared.approval_id,
            approval_plan_commitment=prepared.payload["approval_plan_commitment"],
            presenter_nonce=prepared.payload["presenter_nonce"],
            transitioned_at="2026-07-26T12:02:00Z",
        )
        with self.run_storage.write("fixture.approval.record") as phase:
            scope = phase.scope
            phase.session.sequential_computer_approvals.create_prepared(
                scope=scope, approval=prepared
            )
        with (
            self.assertRaises(SequentialComputerOperationApprovalPersistenceError),
            self.run_storage.write("fixture.approval.record") as phase,
        ):
            scope = phase.scope
            phase.session.sequential_computer_approvals.compare_and_set(
                scope=scope,
                expected=prepared,
                replacement=replacement,
            )
        self.assertEqual(self._read_approval(prepared.approval_id), prepared)
        self._assert_no_t1_facts()


class SQLiteSelectedComputerApprovalTests(SelectedApprovalContract, unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = self.enterContext(select_core_storage(self.home)).conversation_storage()
        self.arrange()


class PostgreSQLSelectedComputerApprovalTests(
    _SelectedCeremonyAliases,
    SelectedApprovalContract,
    fixture.PostgreSQLRestoreFixture,
):
    parameter_marker = "%s"

    def setUp(self):
        super().setUp()
        self.storage = self.provider()
        self.arrange()

    def test_native_ceremony_never_opens_sqlite(self):
        with patch.object(sqlite3, "connect", side_effect=AssertionError("SQLite fallback")):
            self.test_ceremony_consumes()

    def test_foreign_history_cannot_prepare(self):
        identity = replace(self.history.identity, history_id=str(uuid4()))
        foreign = replace(self.history, identity=identity, history_id=identity.history_id)
        with (
            self.assertRaises(CoreStorageUnavailable),
            self.run_storage.write("fixture.approval.foreign_history") as phase,
            patch.object(phase.session.sequential_computer_approvals, "_expected_history", foreign),
        ):
            phase.session.sequential_computer_approvals.create_prepared(
                scope=phase.scope,
                approval=self.prepared(),
            )

    def test_foreign_delegation_participant_cannot_prepare(self):
        with self.run_storage.read("fixture.capture.foreign_participant") as other:
            foreign = other.session.sequential_delegations
        with (
            self.assertRaises(TransactionScopeError),
            self.run_storage.write("fixture.approval.foreign_participant") as phase,
            patch.object(phase.session.sequential_computer_approvals, "_delegations", foreign),
        ):
            phase.session.sequential_computer_approvals.create_prepared(
                scope=phase.scope,
                approval=self.prepared(),
            )

    def test_foreign_read_participant_preserves_persistence_error_contract(self):
        approved = self.approve()
        with self.run_storage.read("fixture.capture.foreign_participant") as other:
            foreign = other.session.transactions
        with (
            self.run_storage.read("fixture.approval.foreign_participant") as phase,
            patch.object(phase.session.sequential_computer_approvals, "_transactions", foreign),
            self.assertRaises(SequentialComputerOperationApprovalPersistenceError),
        ):
            phase.session.sequential_computer_approvals.get_by_id(approved.approval_id)

    def test_canonical_intent_blocks_prepare_after_operation_and_reservation_loss(self):
        from psycopg import sql

        from tests.integration.agents.runs.sequential.computer import (
            test_operation_sqlite_projection as run_evidence,
        )

        # Existing effect-free producer supplies valid canonical evidence. Only
        # its Job projection survives in the deliberately damaged native copy.
        evidence = run_evidence._SequentialRunComputerOperationSQLiteFixture()
        evidence.assertEqual = self.assertEqual
        evidence.setUp()
        self.addCleanup(evidence.tearDown)
        setup = evidence._initialize_sequential_fixture(
            physical_resource_lock_id=ceremony._DIGEST_1, identity=1800
        )
        evidence._record_run_intent(setup)
        with self.storage.session() as other, other.transaction():
            for event in evidence.events.list_events():
                with patch(
                    "branespace.data_layer.postgresql.substrate.events.uuid.uuid4",
                    return_value=UUID(event.id),
                ):
                    other.events.append(
                        event_type=event.event_type,
                        actor_id=event.actor_id,
                        source=event.source,
                        payload=event.payload,
                    )
            for row in evidence.connection.execute("SELECT * FROM jobs"):
                other._connection.execute(
                    sql.SQL("INSERT INTO jobs ({}) VALUES ({})").format(
                        sql.SQL(",").join(map(sql.Identifier, row.keys())),
                        sql.SQL(",").join(sql.Placeholder() for _ in row),
                    ),
                    tuple(row),
                )
        with self.run_storage.read("fixture.inspect.quarantine") as phase:
            self.assertEqual(
                phase.session.computer_quarantine.list_quarantining_physical_resource_lock_ids(),
                (ceremony._DIGEST_1,),
            )
        presenter = ceremony._Presenter(True)
        with self.assertRaises(ceremony.SequentialComputerOperationApprovalUnavailable):
            self._request_approval(presenter, gate=ceremony._ProcessGate(quarantined=False))
        self.assertIsNone(presenter.packet)
        self.assertIsNone(self._read_approval(ceremony._id(200)))
        self._assert_no_t1_facts()
