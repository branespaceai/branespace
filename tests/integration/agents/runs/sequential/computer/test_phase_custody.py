"""Real selected-owner phases for approval custody, with no presenter lease."""

import unittest
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.approval import (
    SequentialComputerOperationApprovalCeremony,
    SequentialComputerOperationApprovalOwnerIdentity,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    reserve_sequential_run_delegation_operation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalInvalidationCode,
    SequentialComputerOperationApprovalState,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.agents.runs.sequential.computer import (
    test_operation_approval_ceremony as fixtures,
)


class LogicalComputerApprovalPhaseTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SequentialComputerOperationApprovalCeremonyTests()
        with patch.object(fixtures, "initialize_database", side_effect=initialize_selected_core):
            self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.fixture.connection.close()
        self.selected = self.enterContext(select_core_storage(self.fixture.app_home))
        self.provider = self.selected.conversation_storage()
        reader = self.provider.preparation_reader()
        try:
            history = reader.observe_current().history
        finally:
            reader.close()
        self.storage = RunStorage(self.provider, history)
        self.addCleanup(self.storage.close)
        self.owner = self.provider.connection_owner

    def _ceremony(self):
        delegation = self.fixture.delegation

        def present(packet):
            self.assertIsNone(self.storage._phase)
            self.assertEqual(self.owner.state().active, 0)
            with self.storage.read("fixture_presenter_probe") as phase:
                row = phase.session.sequential_computer_approvals.get_by_id(
                    packet.plan.payload["approval_id"]
                )
                self.assertIs(row.state, SequentialComputerOperationApprovalState.PREPARED)
            self.assertEqual(self.owner.state().active, 0)

        return SequentialComputerOperationApprovalCeremony(
            identity=SequentialComputerOperationApprovalOwnerIdentity(
                invocation_id=delegation.scope.invocation_id,
                job_id=delegation.scope.job_id, run_id=delegation.scope.run_id,
                delegation_id=delegation.delegation_id, worker_generation_id=fixtures._id(13),
            ),
            storage=self.storage, process_gates=fixtures._ProcessGate(),
            presenter=fixtures._Presenter(True, on_present=present),
            timestamp_now=fixtures._Clock("2026-07-26T12:01:00Z", "2026-07-26T12:02:00Z"),
            new_uuid=lambda: fixtures._id(200), nonce_entropy=lambda count: b"a" * count,
        )

    def _approved(self):
        return self._ceremony().approve_operation(
            delegation=self.fixture.delegation, preparation=fixtures._Preparation(fixtures._id(101)),
            request=fixtures._request(), callback_ordinal=1, predicate_ordinal=1,
        )

    def test_presenter_has_no_lease_and_t1_consumes_with_its_exact_phase(self):
        custody = self._approved()
        self.assertEqual(self.owner.state().active, 0)
        delegation = self.fixture.delegation
        reserved = reserve_sequential_run_delegation_operation(
            delegation, expected_revision=delegation.revision, operation_id=custody.operation_id,
            transitioned_at="2026-07-26T12:03:00Z",
        )
        with self.storage.write("fixture_computer_t1") as phase:
            consumed = custody.consume_in_current_transaction(
                scope=phase.scope, storage_phase=phase,
                preparation=fixtures._Preparation(custody.operation_id), delegation=delegation,
                request=fixtures._request(), transitioned_at="2026-07-26T12:03:00Z",
            )
            phase.session.sequential_delegations.compare_and_set(
                scope=phase.scope, expected_revision=delegation.revision,
                expected_state=delegation.state, replacement=reserved,
            )
        self.assertIs(consumed.state, SequentialComputerOperationApprovalState.CONSUMED)
        self.assertEqual(self.owner.state().active, 0)
        with self.storage.read("fixture_computer_t1_readback") as phase:
            custody.require_consumed_readback(storage_phase=phase)
        with self.assertRaises(TransactionScopeError):
            custody.require_consumed_readback(storage_phase=phase)
        self.assertEqual(self.owner.state().active, 0)

    def test_foreign_phase_cannot_consume_and_invalidation_owns_fresh_phases(self):
        custody = self._approved()
        foreign = RunStorage(self.provider, self.storage.history)
        self.addCleanup(foreign.close)
        with foreign.write("fixture_foreign_t1") as phase, self.assertRaises(TransactionScopeError):
            custody.consume_in_current_transaction(
                scope=phase.scope, storage_phase=phase,
                preparation=fixtures._Preparation(custody.operation_id),
                delegation=self.fixture.delegation, request=fixtures._request(),
                transitioned_at="2026-07-26T12:03:00Z",
            )
        terminal = custody.invalidate_before_t1(
            invalidation_code=SequentialComputerOperationApprovalInvalidationCode.BINDING_CHANGED,
            transitioned_at="2026-07-26T12:03:00Z",
        )
        self.assertIs(terminal.state, SequentialComputerOperationApprovalState.INVALIDATED)
        self.assertEqual(self.owner.state().active, 0)
        with self.storage.read("fixture_invalidation_readback") as phase:
            self.assertEqual(
                phase.session.sequential_computer_approvals.get_by_id(custody.approval_id), terminal
            )

    def test_computer_participants_retire_before_reborrow(self):
        from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.contracts import (
            SequentialComputerCallbackPersistence,
        )

        logical = SequentialComputerCallbackPersistence(storage=self.storage)
        for name in ("transactions", "delegations", "approvals"):
            self.assertFalse(hasattr(logical, name))
        with self.assertRaises(TypeError):
            SequentialComputerCallbackPersistence(storage=self.provider)
        with self.storage.read("fixture_capture_ports") as phase:
            previous = logical.for_phase(phase)
            for name in ("read", "write", "for_phase", "transactions"):
                self.assertFalse(hasattr(previous, name))
            self.assertEqual(
                previous.delegations.get(self.fixture.delegation.delegation_id),
                self.fixture.delegation,
            )
        with self.storage.read("fixture_new_ports") as phase:
            current = logical.for_phase(phase)
            self.assertEqual(
                current.delegations.get(self.fixture.delegation.delegation_id),
                self.fixture.delegation,
            )
            with self.assertRaises(TransactionScopeError):
                previous.delegations.get(self.fixture.delegation.delegation_id)

    def test_readback_failure_after_invalidation_preserves_unknown_without_retry(self):
        from contextlib import contextmanager

        from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.errors import (
            SequentialComputerOperationApprovalOutcomeUnknown,
        )

        custody = self._approved()
        original = RunStorage.read

        @contextmanager
        def failed_read(owner, operation):
            with original(owner, operation) as phase:
                yield phase
            raise RuntimeError("synthetic post-snapshot failure")

        with (
            patch.object(RunStorage, "read", new=failed_read),
            self.assertRaises(SequentialComputerOperationApprovalOutcomeUnknown),
        ):
            custody.invalidate_before_t1(
                invalidation_code=SequentialComputerOperationApprovalInvalidationCode.BINDING_CHANGED,
                transitioned_at="2026-07-26T12:03:00Z",
            )
        self.assertEqual(self.owner.state().active, 0)
        with self.storage.read("fixture_post_failure_inspection") as phase:
            current = phase.session.sequential_computer_approvals.get_by_id(custody.approval_id)
            self.assertIs(current.state, SequentialComputerOperationApprovalState.INVALIDATED)
