from __future__ import annotations

import unittest
from contextlib import closing
from threading import Event as ThreadEvent
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.approval import (
    SequentialComputerOperationApprovalCancelled,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation import (
    SequentialCancellationResult,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.live_cancellation import (
    _SequentialAgentRunLiveCancellationControl,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpCancellationCommand,
)
from branespace.app.services.agents.runs.sequential.http.commands.metadata import (
    SequentialHttpDurableMetadataEvidence,
    SequentialHttpDurableMetadataState,
)
from branespace.app.services.agents.runs.sequential.http.owner.live_execution import (
    _ProductionSequentialHttpLiveRunControl,
    _TerminalSettlement,
)
from branespace.app.services.agents.runs.sequential.http.owner.production_owner import (
    SequentialHttpConsumedRunIdentity,
)
from branespace.data_layer.sqlite.agents.delegations import (
    SQLiteSequentialComputerOperationApprovalStore,
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AGENT_RUN_SEQUENTIAL_COMMAND_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION,
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialCommandResultState,
    AgentRunSequentialObservationLaneState,
    parse_agent_run_sequential_command_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    revoke_sequential_run_delegation,
)
from tests.integration.agents.runs.sequential.computer import (
    test_web_operation_approval as approval_cases,
)


class SequentialWebComputerOperationLiveCancellationTests(unittest.TestCase):
    setUp = approval_cases.SequentialWebComputerOperationApprovalTests.setUp
    tearDown = approval_cases.SequentialWebComputerOperationApprovalTests.tearDown
    _ceremony = approval_cases.SequentialWebComputerOperationApprovalTests._ceremony
    _insert_run_root = approval_cases.SequentialWebComputerOperationApprovalTests._insert_run_root
    _join = approval_cases.SequentialWebComputerOperationApprovalTests._join
    _preparation = approval_cases.SequentialWebComputerOperationApprovalTests._preparation
    _presenter = approval_cases.SequentialWebComputerOperationApprovalTests._presenter
    _read_approval = approval_cases.SequentialWebComputerOperationApprovalTests._read_approval
    _wait_for_packet = approval_cases.SequentialWebComputerOperationApprovalTests._wait_for_packet

    def test_live_control_notifies_pending_cancellation_before_terminal_wait(self) -> None:
        presenter = self._presenter()
        settlement = _TerminalSettlement()
        control = object.__new__(_SequentialAgentRunLiveCancellationControl)
        control._app_home = self.app_home
        control._delegation = self.delegation
        control._host_session = SimpleNamespace(
            host_generation_id=approval_cases._id(4),
            worker_generation_id=approval_cases._id(13),
            prior_effect_or_commit_uncertainty_recorded=lambda: False,
        )
        result_states: list[AgentRunSequentialCommandResultState] = []
        finished = ThreadEvent()

        class _CancelledClassifier:
            def classify_cancellation(classifier_self, *, value, purpose):
                del classifier_self, value
                return SequentialHttpDurableMetadataEvidence(
                    namespace=AgentRunSequentialCommandNamespace.CANCELLATION,
                    purpose=purpose,
                    state=SequentialHttpDurableMetadataState.CANCELLED,
                    challenge_id=None,
                    invocation_id=self.delegation.scope.invocation_id,
                    job_id=self.delegation.scope.job_id,
                    run_id=self.delegation.scope.run_id,
                    delegation_id=self.delegation.delegation_id,
                    resource_quarantined=False,
                    observation_lane_state=AgentRunSequentialObservationLaneState.DISABLED,
                )

        composite = _ProductionSequentialHttpLiveRunControl(
            app_home=self.app_home,
            verified_authority_scope=f"app_home:{self.app_home}",
            identity=SequentialHttpConsumedRunIdentity(
                challenge_id=self.delegation.scope.challenge_id,
                invocation_id=self.delegation.scope.invocation_id,
                job_id=self.delegation.scope.job_id,
                run_id=self.delegation.scope.run_id,
                delegation_id=self.delegation.delegation_id,
                memory_mode="disabled",
            ),
            control=control,
            presenter=presenter,
            metadata_classifier=_CancelledClassifier(),
            settlement=settlement,
        )

        def cancel_durably(**kwargs) -> SequentialCancellationResult:
            self.assertEqual(kwargs["reason_code"], "operator_cancelled")
            self.assertEqual(
                kwargs["expected_delegation_revision"],
                self.delegation.revision,
            )
            self._wait_for_packet(presenter)
            with closing(connect_existing_database(database_path(self.app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                approvals = SQLiteSequentialComputerOperationApprovalStore(
                    connection,
                    transactions=transactions,
                )
                delegations = SQLiteSequentialRunDelegationStore(
                    connection,
                    transactions=transactions,
                )
                with transactions.transaction() as scope:
                    invalidated = approvals.invalidate_for_cancellation_in_current_transaction(
                        scope=scope,
                        run_id=self.delegation.scope.run_id,
                        transitioned_at="2026-07-26T12:01:30Z",
                    )
                    current = delegations.get(self.delegation.delegation_id)
                    assert current is not None
                    revoked = revoke_sequential_run_delegation(
                        current,
                        transitioned_at="2026-07-26T12:01:30Z",
                    )
                    delegations.compare_and_set(
                        scope=scope,
                        expected_revision=current.revision,
                        expected_state=current.state,
                        replacement=revoked,
                    )
            self.assertIsNotNone(invalidated)
            return SequentialCancellationResult(
                state="revoked",
                reason_code="operator_cancelled",
                delegation_revision=revoked.revision,
            )

        def cancel_from_http() -> None:
            result = composite.cancel(
                SequentialHttpCancellationCommand(
                    job_id=self.delegation.scope.job_id,
                    run_id=self.delegation.scope.run_id,
                    expected_delegation_revision=self.delegation.revision,
                )
            )
            result_states.append(result.state)
            finished.set()

        with patch.object(
            _SequentialAgentRunLiveCancellationControl,
            "cancel",
            side_effect=cancel_durably,
        ):
            thread = Thread(target=cancel_from_http)
            thread.start()
            with self.assertRaises(SequentialComputerOperationApprovalCancelled):
                self._ceremony(
                    presenter,
                    timestamps=approval_cases._TimestampSequence(
                        "2026-07-26T12:01:00Z",
                        "2026-07-26T12:01:30Z",
                    ),
                ).approve_operation(
                    delegation=self.delegation,
                    preparation=self._preparation(approval_cases._id(105)),
                    request=approval_cases._request(),
                    callback_ordinal=1,
                    predicate_ordinal=1,
                )
            self.assertFalse(finished.is_set())
            settlement.publish(_cancelled_start_result(self.delegation))
            self._join(thread)

        self.assertEqual(result_states, [AgentRunSequentialCommandResultState.CANCELLED])


def _cancelled_start_result(delegation: SequentialRunDelegation):
    return parse_agent_run_sequential_command_result(
        {
            "schema_id": AGENT_RUN_SEQUENTIAL_COMMAND_RESULT_SCHEMA_ID,
            "schema_version": AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION,
            "state": "cancelled",
            "lifecycle_present": True,
            "challenge_id": delegation.scope.challenge_id,
            "invocation_id": delegation.scope.invocation_id,
            "job_id": delegation.scope.job_id,
            "run_id": delegation.scope.run_id,
            "delegation_id": delegation.delegation_id,
            "reason_code": "operator_cancelled",
            "duplicate_state": None,
            "resource_quarantined": False,
            "response": None,
            "observation_lane_state": "disabled",
        },
        command_namespace=AgentRunSequentialCommandNamespace.START,
    )
