from __future__ import annotations

import unittest
from contextlib import closing, contextmanager
from dataclasses import replace
from unittest.mock import patch

from branespace.app.services.agent_runs.sequential import cancellation as cancellation_module
from branespace.app.services.agent_runs.sequential.cancellation import (
    SequentialAgentRunCancellationCoordinator,
)
from branespace.app.services.agent_runs.sequential.cancellation_integrity import (
    SequentialAgentRunCancellationIntegrityFence,
    SequentialCancellationCurrentnessUnavailable,
    SequentialCancellationIntegrityError,
)
from branespace.app.services.agent_runs.sequential.currentness import (
    SequentialAgentExecutionCurrentnessCustody,
)
from branespace.app.services.agent_runs.sequential.currentness_contracts import (
    SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
)
from branespace.data_layer.sqlite.agent_run_delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential_run_delegations import (
    SequentialRunDelegationState,
)
from branespace.kernel.ports.transactions import TransactionScope, TransactionScopeError
from tests.integration.agents.runs.test_sequential_agent_currentness import (
    _currentness_harness,
)


class SequentialAgentCancellationCurrentnessTests(unittest.TestCase):
    def test_exact_fence_is_reason_gated_transaction_bound_and_computer_free(
        self,
    ) -> None:
        with (
            _currentness_harness() as harness,
            closing(connect_existing_database(database_path(harness.app_home))) as connection,
        ):
            transactions = SQLiteUnitOfWork(connection)
            delegations = SQLiteSequentialRunDelegationStore(
                connection,
                transactions=transactions,
            )
            fence = SequentialAgentRunCancellationIntegrityFence(
                transactions=transactions,
                currentness=harness.custody,
            )

            before = delegations.get(harness.claim.delegation.delegation_id)
            with transactions.transaction() as scope:
                fence.require_cancellation_current_in_transaction(
                    scope=scope,
                    job=harness.claim.job,
                    run=harness.claim.run,
                    delegation=harness.claim.delegation,
                    reason_code="operator_cancelled",
                )
                fence.invalidate_pending_computer_approval_in_transaction(
                    scope=scope,
                    job=harness.claim.job,
                    run=harness.claim.run,
                    delegation=harness.claim.delegation,
                    reason="run_cancelled",
                )
                self.assertEqual(
                    delegations.get(harness.claim.delegation.delegation_id),
                    before,
                )
            self.assertEqual(
                delegations.get(harness.claim.delegation.delegation_id),
                before,
            )

            with patch.object(
                SequentialAgentExecutionCurrentnessCustody,
                "inspect_lifecycle_currentness",
                return_value=SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
            ):
                with transactions.transaction() as scope:
                    fence.require_cancellation_current_in_transaction(
                        scope=scope,
                        job=harness.claim.job,
                        run=harness.claim.run,
                        delegation=harness.claim.delegation,
                        reason_code="outer_authority_revoked",
                    )
                with (
                    self.assertRaises(SequentialCancellationIntegrityError),
                    transactions.transaction() as scope,
                ):
                    fence.require_cancellation_current_in_transaction(
                        scope=scope,
                        job=harness.claim.job,
                        run=harness.claim.run,
                        delegation=harness.claim.delegation,
                        reason_code="host_shutdown",
                    )

            with (
                patch.object(
                    SequentialAgentExecutionCurrentnessCustody,
                    "inspect_lifecycle_currentness",
                    return_value=SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
                ),
                self.assertRaises(SequentialCancellationCurrentnessUnavailable),
                transactions.transaction() as scope,
            ):
                fence.require_cancellation_current_in_transaction(
                    scope=scope,
                    job=harness.claim.job,
                    run=harness.claim.run,
                    delegation=harness.claim.delegation,
                    reason_code="operator_cancelled",
                )

            with self.assertRaises(TransactionScopeError):
                fence.require_cancellation_current_in_transaction(
                    scope=TransactionScope(),
                    job=harness.claim.job,
                    run=harness.claim.run,
                    delegation=harness.claim.delegation,
                    reason_code="operator_cancelled",
                )

            computer_active = replace(
                harness.claim.delegation,
                state=SequentialRunDelegationState.EXHAUSTED,
                allowance_reserved=1,
                next_allowance_ordinal=2,
                active_operation_id="20000000-0000-4000-8000-000000000001",
            )
            with (
                self.assertRaises(SequentialCancellationIntegrityError),
                transactions.transaction() as scope,
            ):
                fence.invalidate_pending_computer_approval_in_transaction(
                    scope=scope,
                    job=harness.claim.job,
                    run=harness.claim.run,
                    delegation=computer_active,
                    reason="run_cancelled",
                )

    def test_currentness_unavailable_rolls_back_as_outcome_unknown(self) -> None:
        with (
            _currentness_harness() as harness,
            closing(connect_existing_database(database_path(harness.app_home))) as connection,
        ):
            transactions = SQLiteUnitOfWork(connection)
            delegations = SQLiteSequentialRunDelegationStore(
                connection,
                transactions=transactions,
            )
            fence = _UnavailableFence()
            owner = _CancellationOwner(host_generation_id=harness.custody.host_generation_id)
            with (
                patch.object(
                    cancellation_module,
                    "AgentRunSequentialWorkerBootstrapSession",
                    _WorkerSession,
                ),
                patch.object(
                    cancellation_module,
                    "SequentialAgentRunTerminalizer",
                    _Terminalizer,
                ),
            ):
                coordinator = SequentialAgentRunCancellationCoordinator(
                    runtime_store=SQLiteRuntimeStore(connection),
                    delegations=delegations,
                    transactions=transactions,
                    fence=fence,
                    terminalizer=_Terminalizer(),  # type: ignore[arg-type]
                )
                result = coordinator.begin_cancellation(
                    job_id=harness.claim.job.id,
                    run_id=harness.claim.run.id,
                    delegation_id=harness.claim.delegation.delegation_id,
                    expected_delegation_revision=1,
                    owner=owner,  # type: ignore[arg-type]
                    reason_code="operator_cancelled",
                    revoked_at="2026-08-01T12:00:03Z",
                    closed_at="2026-08-01T12:00:04Z",
                )

            self.assertEqual(result.state, "outcome_unknown")
            self.assertEqual(fence.reason_code, "operator_cancelled")
            self.assertFalse(fence.invalidate_called)
            self.assertEqual(owner.signal_count, 0)
            self.assertEqual(
                delegations.get(harness.claim.delegation.delegation_id),
                harness.claim.delegation,
            )


class _WorkerSession:
    pass


class _Terminalizer:
    pass


class _UnavailableFence:
    def __init__(self) -> None:
        self.reason_code: str | None = None
        self.invalidate_called = False

    def require_cancellation_current_in_transaction(self, **values: object) -> None:
        reason_code = values.get("reason_code")
        self.reason_code = reason_code if type(reason_code) is str else None
        raise SequentialCancellationCurrentnessUnavailable

    def invalidate_pending_computer_approval_in_transaction(
        self,
        **_values: object,
    ) -> None:
        self.invalidate_called = True


class _CancellationOwner:
    def __init__(self, *, host_generation_id: str) -> None:
        self.host_generation_id = host_generation_id
        self.worker_session = _WorkerSession()
        self.signal_count = 0

    @contextmanager
    def cancellation_delivery_window(self):
        yield None

    def freeze(self) -> object:
        return object()

    def revoke_callbacks_for_cancellation(self) -> None:
        self.signal_count += 1

    def terminate_and_reap_worker(self, *, reason_code: str) -> object:
        del reason_code
        self.signal_count += 1
        return object()

    def cancellation_freeze_proof(self) -> None:
        return None

    def relevant_effect_outcomes_are_known(self) -> bool:
        return True


if __name__ == "__main__":
    unittest.main()
