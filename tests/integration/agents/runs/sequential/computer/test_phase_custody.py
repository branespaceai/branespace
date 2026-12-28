"""Real selected-owner phases for approval custody, with no presenter lease."""

import unittest
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.approval import (
    SequentialComputerOperationApprovalCeremony,
    SequentialComputerOperationApprovalOwnerIdentity,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalInvalidationCode,
    SequentialComputerOperationApprovalState,
)
from tests.integration.agents.runs.sequential.computer import (
    test_operation_approval_ceremony as fixtures,
)


class LogicalComputerApprovalPhaseTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SequentialComputerOperationApprovalCeremonyTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.storage = self.fixture.run_storage
        self.provider = self.storage.provider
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
                job_id=delegation.scope.job_id,
                run_id=delegation.scope.run_id,
                delegation_id=delegation.delegation_id,
                worker_generation_id=fixtures._id(13),
            ),
            storage=self.storage,
            process_gates=fixtures._ProcessGate(),
            presenter=fixtures._Presenter(True, on_present=present),
            timestamp_now=fixtures._Clock("2026-07-26T12:01:00Z", "2026-07-26T12:02:00Z"),
            new_uuid=lambda: fixtures._id(200),
            nonce_entropy=lambda count: b"a" * count,
        )

    def _approved(self):
        return self._ceremony().approve_operation(
            delegation=self.fixture.delegation,
            preparation=fixtures._Preparation(fixtures._id(101)),
            request=fixtures._request(),
            callback_ordinal=1,
            predicate_ordinal=1,
        )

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
