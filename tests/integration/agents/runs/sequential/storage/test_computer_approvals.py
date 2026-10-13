"""Real per-operation ceremony and atomic approval custody on selected stores."""

import importlib
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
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


class SelectedApprovalContract:
    _cases = ceremony.SequentialComputerOperationApprovalCeremonyTests
    _records = records.SequentialComputerOperationApprovalSQLiteTests
    _ceremony = _cases._ceremony
    _assert_no_t1_facts = _cases._assert_no_t1_facts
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
    test_atomic_consumption_rollback = (
        _records.test_t1_consumption_and_delegation_reservation_share_one_transaction
    )

    def arrange(self):
        self.writer = self.enterContext(self.storage.session())
        self.connection, self.transactions = self.writer._connection, self.writer.transactions
        self.approvals = self.writer.sequential_computer_approvals
        self.delegations = self.writer.sequential_delegations
        self.delegation = self.active = records._delegation()
        self.runtime = RuntimeService(
            runtime=self.writer.runtime, events=self.writer.events, transactions=self.transactions
        )
        payload = {
            "schema_id": "agent.run.sequential.job_metadata.v1",
            "invocation_id": self.active.scope.invocation_id,
            "delegation_id": self.active.delegation_id,
            "delegation_scope_digest": self.active.delegation_scope_digest,
            "plan_commitment": records._PLAN_COMMITMENT,
        }
        runtime_module = importlib.import_module(type(self.writer.runtime).__module__)
        with (
            self.writer.transaction() as scope,
            patch.object(
                runtime_module,
                "uuid",
                SimpleNamespace(
                    uuid4=Mock(
                        side_effect=(UUID(self.active.scope.job_id), UUID(self.active.scope.run_id))
                    )
                ),
            ),
        ):
            self.history = self.writer.history.require_current(None, scope=scope)
            job = self.runtime.create_job_in_current_transaction(
                scope=scope,
                job_type="agent.run.v1",
                payload=payload,
                actor_id="local.node.operator",
            )
            self.runtime.transition_job_in_current_transaction(
                scope=scope, job_id=job.id, state=JobState.RUNNING, actor_id="local.node.operator"
            )
            run = self.runtime.create_run_in_current_transaction(
                scope=scope, job_id=job.id, actor_id="local.node.operator"
            )
            self.runtime.transition_run_in_current_transaction(
                scope=scope, run_id=run.id, state=RunState.RUNNING, actor_id="local.node.operator"
            )
            self.delegations.create(scope=scope, delegation=self.active)

    def _count(self, table):
        assert table in {
            "moves",
            "agent_run_sequential_computer_operations",
            "computer_execution_physical_resource_reservations",
            "agent_run_sequential_computer_operation_approvals",
        }
        row = self.connection.execute(f"SELECT COUNT(*) AS total FROM {table}").fetchone()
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
        with self.writer.transaction() as scope:
            self.approvals.create_prepared(scope=scope, approval=prepared)
            self.approvals.compare_and_set(scope=scope, expected=prepared, replacement=approved)
        return approved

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
        with self.writer.transaction() as scope:
            self.approvals.create_prepared(scope=scope, approval=prepared)
        with (
            self.assertRaises(SequentialComputerOperationApprovalActiveError),
            self.writer.transaction() as scope,
        ):
            self.approvals.create_prepared(scope=scope, approval=self.prepared(2))
        self.assertEqual(self._count("agent_run_sequential_computer_operation_approvals"), 1)

    def test_delegation_revision_change_prevents_consumption(self):
        approved = self.approve()
        with self.writer.transaction() as scope:
            self.delegations.compare_and_set(
                scope=scope,
                expected_revision=self.active.revision,
                expected_state=self.active.state,
                replacement=revoke_sequential_run_delegation(
                    self.active, transitioned_at="2026-07-26T12:03:00Z"
                ),
            )
        with (
            self.assertRaises(SequentialComputerOperationApprovalPersistenceError),
            self.writer.transaction() as scope,
        ):
            self.approvals.consume_in_current_transaction(
                scope=scope, expected=approved, transitioned_at="2026-07-26T12:03:01Z"
            )
        self.assertEqual(self.approvals.get_by_id(approved.approval_id), approved)

    def test_stopped_run_cannot_prepare_or_consume(self):
        prepared = self.prepared()
        approved = self.approve()
        with self.writer.transaction() as scope:
            self.runtime.transition_run_in_current_transaction(
                scope=scope,
                run_id=self.active.scope.run_id,
                state=RunState.FAILED,
                actor_id="local.node.operator",
            )
        for action in (
            lambda scope: self.approvals.create_prepared(scope=scope, approval=prepared),
            lambda scope: self.approvals.consume_in_current_transaction(
                scope=scope, expected=approved, transitioned_at="2026-07-26T12:03:00Z"
            ),
        ):
            with (
                self.assertRaises(SequentialComputerOperationApprovalPersistenceError),
                self.writer.transaction() as scope,
            ):
                action(scope)
        self.assertEqual(self.approvals.get_by_id(approved.approval_id), approved)

    def test_foreign_transaction_scope_cannot_consume(self):
        approved = self.approve()
        with (
            self.storage.session() as other,
            other.transaction() as scope,
            self.assertRaises(TransactionScopeError),
        ):
            self.approvals.consume_in_current_transaction(
                scope=scope, expected=approved, transitioned_at="2026-07-26T12:03:00Z"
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
            self.approvals.get_by_id(approved.approval_id).state,
            SequentialComputerOperationApprovalState.CONSUMED,
        )

    def test_durable_reservation_overrides_stale_process_gate(self):
        with self.storage.session() as other, other.transaction():
            marker = "?" if isinstance(other._connection, sqlite3.Connection) else "%s"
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
        self.assertEqual(self.delegations.get(self.active.delegation_id), self.active)

    def test_lost_prepare_commit_acknowledgement_returns_no_custody(self):
        self._lost_commit_acknowledgement(1, SequentialComputerOperationApprovalState.PREPARED)

    def test_lost_approval_commit_acknowledgement_returns_no_custody(self):
        self._lost_commit_acknowledgement(2, SequentialComputerOperationApprovalState.APPROVED)

    def _lost_commit_acknowledgement(self, target, persisted_state):
        original = self.transactions.transaction
        transactions = 0

        @contextmanager
        def lost_acknowledgement():
            nonlocal transactions
            transactions += 1
            with original() as scope:
                yield scope
            # The actual database commit succeeded; its acknowledgement is lost.
            if transactions == target:
                raise TransactionCommitOutcomeUnknownError("synthetic lost acknowledgement")

        presenter = ceremony._Presenter(True)
        with (
            patch.object(self.transactions, "transaction", lost_acknowledgement),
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
        with self.writer.transaction() as scope:
            self.approvals.create_prepared(scope=scope, approval=prepared)
        with (
            self.assertRaises(SequentialComputerOperationApprovalPersistenceError),
            self.writer.transaction() as scope,
        ):
            self.approvals.compare_and_set(scope=scope, expected=prepared, replacement=replacement)
        self.assertEqual(self.approvals.get_by_id(prepared.approval_id), prepared)
        self._assert_no_t1_facts()


class SQLiteSelectedComputerApprovalTests(SelectedApprovalContract, unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = select_core_storage(self.home).conversation_storage()
        self.arrange()


class PostgreSQLSelectedComputerApprovalTests(
    SelectedApprovalContract, fixture.PostgreSQLRestoreFixture
):
    def setUp(self):
        super().setUp()
        self.storage = self.provider()
        self.arrange()

    def test_native_ceremony_never_opens_sqlite(self):
        with patch.object(sqlite3, "connect", side_effect=AssertionError("SQLite fallback")):
            self.test_ceremony_consumes()

    def test_foreign_history_cannot_prepare(self):
        identity = replace(self.history.identity, history_id=str(uuid4()))
        self.approvals._expected_history = replace(
            self.history, identity=identity, history_id=identity.history_id
        )
        with self.assertRaises(CoreStorageUnavailable), self.writer.transaction() as scope:
            self.approvals.create_prepared(scope=scope, approval=self.prepared())

    def test_foreign_delegation_participant_cannot_prepare(self):
        with (
            self.storage.session() as other,
            patch.object(self.approvals, "_delegations", other.sequential_delegations),
            self.assertRaises(TransactionScopeError),
            self.writer.transaction() as scope,
        ):
            self.approvals.create_prepared(scope=scope, approval=self.prepared())

    def test_foreign_read_participant_preserves_persistence_error_contract(self):
        approved = self.approve()
        with (
            self.storage.session() as other,
            patch.object(self.approvals, "_transactions", other.transactions),
            self.assertRaises(SequentialComputerOperationApprovalPersistenceError),
        ):
            self.approvals.get_by_id(approved.approval_id)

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
        self.assertEqual(
            self.writer.computer_quarantine.list_quarantining_physical_resource_lock_ids(),
            (ceremony._DIGEST_1,),
        )
        presenter = ceremony._Presenter(True)
        with self.assertRaises(ceremony.SequentialComputerOperationApprovalUnavailable):
            self._request_approval(presenter, gate=ceremony._ProcessGate(quarantined=False))
        self.assertIsNone(presenter.packet)
        self.assertIsNone(self.approvals.get_by_id(ceremony._id(200)))
        self._assert_no_t1_facts()
