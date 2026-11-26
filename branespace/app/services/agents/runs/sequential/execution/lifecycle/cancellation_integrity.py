"""Exact cancellation-currentness fence for the ADR-123 sequential profile."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SequentialExecutionCurrentnessResult,
    SequentialExecutionCurrentnessState,
    SequentialExecutionLifecycleCurrentnessPhase,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.currentness import (
    SequentialAgentExecutionCurrentnessCustody,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    SequentialRunDelegation,
    SequentialRunDelegationState,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApproval,
    SequentialComputerOperationApprovalInvalidationCode,
    SequentialComputerOperationApprovalState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import Job, JobState, Run, RunState
from branespace.kernel.ports.agents.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalStore,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope

_CANCELLATION_REASONS = frozenset(
    {"operator_cancelled", "outer_authority_revoked", "host_shutdown"}
)
_LIVE_DELEGATION_STATES = frozenset(
    {
        SequentialRunDelegationState.ACTIVE,
        SequentialRunDelegationState.EXHAUSTED,
        SequentialRunDelegationState.EXPIRED,
    }
)


if TYPE_CHECKING:
    from branespace.app.services.agents.runs.function_tools.execution.currentness import (
        FunctionToolRunCurrentness,
    )


class SequentialCancellationIntegrityError(RuntimeError):
    """Cancellation cannot safely mutate the exact sequential aggregate."""


class SequentialCancellationCurrentnessUnavailable(RuntimeError):
    """Cancellation currentness could not be classified without uncertainty."""


class SequentialCancellationTransactionVerifier(Protocol):
    """Verifier for the exact transaction that owns delegation revocation."""

    def require_active(self, scope: TransactionScope | None) -> None: ...


class SequentialAgentRunCancellationIntegrityFence:
    """Fail-closed cancellation fence over one exact execution custody.

    Computer allowance reservations and a currently admitted operation are
    valid members of the aggregate.  Cancellation serializes against their
    current delegation revision; an admitted operation may subsequently reach
    its one known T2 while preserving ``revoked``.

    A prepared or approved per-operation request is invalidated in the same
    transaction, before the delegation revocation CAS.  A consumed approval
    is already terminal and belongs to the active-operation path instead.
    """

    __slots__ = ("_approvals", "_currentness", "_transactions", "_storage_phase")

    def __init__(
        self,
        *,
        transactions: SequentialCancellationTransactionVerifier,
        currentness: SequentialAgentExecutionCurrentnessCustody | FunctionToolRunCurrentness,
        approvals: SequentialComputerOperationApprovalStore,
        storage_phase,
    ) -> None:
        from branespace.app.services.agents.runs.function_tools.execution.currentness import (
            FunctionToolRunCurrentness,
        )

        from .live_cancellation import (
            _FunctionToolLiveCancellationCurrentness,
        )

        if (
            not callable(getattr(transactions, "require_active", None))
            or type(currentness)
            not in {
                SequentialAgentExecutionCurrentnessCustody,
                FunctionToolRunCurrentness,
                _FunctionToolLiveCancellationCurrentness,
            }
            or not callable(getattr(approvals, "get_nonterminal_for_run", None))
            or not callable(
                getattr(
                    approvals,
                    "invalidate_for_cancellation_in_current_transaction",
                    None,
                )
            )
        ):
            raise TypeError("sequential cancellation integrity collaborators are incomplete.")
        storage_phase.require()
        self._transactions = transactions
        self._currentness = currentness
        self._approvals = approvals
        self._storage_phase = storage_phase

    def require_cancellation_current_in_transaction(
        self,
        *,
        scope: TransactionScope,
        job: Job,
        run: Run,
        delegation: SequentialRunDelegation,
        reason_code: str,
    ) -> None:
        """Admit only the exact currentness state implied by the reason."""

        result = self._inspect_currentness(scope, job, run, delegation)
        _require_cancellation_currentness_result(result, reason_code=reason_code)
        _require_live_sequential_root(job, run, delegation)

    def require_requested_cancellation_current_in_transaction(
        self,
        *,
        scope,
        job,
        run,
        delegation,
    ) -> str:
        """Select the original Run owner's reason inside the revocation writer."""
        from branespace.app.services.agents.runs.function_tools.execution.currentness import (
            FunctionToolRunCurrentness,
        )

        self._transactions.require_active(scope)
        self._storage_phase.require(scope=scope)
        if type(
            self._currentness
        ) is not FunctionToolRunCurrentness or not self._currentness._turn_cancellation_requested(
            storage_phase=self._storage_phase
        ):
            raise SequentialCancellationIntegrityError("exact turn cancellation is unproven.")
        live = self._currentness
        if not live._lineage.matches(
            captured_job=live._job,
            captured_run=live._run,
            captured_delegation=live._delegation,
            binding=live._binding,
            authority_scope=live._authority,
            job=job,
            run=run,
            delegation=delegation,
        ):
            raise SequentialCancellationIntegrityError("cancellation invocation changed.")
        result = self._inspect_currentness(scope, job, run, delegation)
        if type(result) is not SequentialExecutionCurrentnessResult:
            raise SequentialCancellationIntegrityError(
                "cancellation currentness result is malformed."
            )
        reason = (
            "outer_authority_revoked"
            if result.state is SequentialExecutionCurrentnessState.DENIED
            else "operator_cancelled"
        )
        _require_cancellation_currentness_result(result, reason_code=reason)
        _require_live_sequential_root(job, run, delegation)
        return reason

    def _inspect_currentness(self, scope, job, run, delegation):
        self._transactions.require_active(scope)
        self._storage_phase.require(scope=scope)
        _require_live_sequential_root(job, run, delegation)
        try:
            result = self._currentness.inspect_lifecycle_currentness(
                phase=SequentialExecutionLifecycleCurrentnessPhase.CANCELLATION_TRANSACTION,
                job=job,
                run=run,
                delegation=delegation,
                transaction_scope=scope,
                storage_phase=self._storage_phase,
            )
        except Exception:
            raise SequentialCancellationCurrentnessUnavailable(
                "sequential cancellation currentness is unavailable."
            ) from None
        return result

    def invalidate_pending_computer_approval_in_transaction(
        self,
        *,
        scope: TransactionScope,
        job: Job,
        run: Run,
        delegation: SequentialRunDelegation,
        worker_generation_id: str,
        next_callback_ordinal: int,
        reason: str,
        transitioned_at: str,
    ) -> None:
        """Invalidate one exact nonterminal T0 approval before revocation."""

        self._transactions.require_active(scope)
        self._storage_phase.require(scope=scope)
        if reason != "run_cancelled":
            raise SequentialCancellationIntegrityError(
                "computer approval invalidation reason is invalid."
            )
        if (
            type(worker_generation_id) is not str
            or not worker_generation_id
            or type(next_callback_ordinal) is not int
            or next_callback_ordinal < 1
        ):
            raise SequentialCancellationIntegrityError(
                "computer approval cancellation lineage is invalid."
            )
        _require_live_sequential_root(job, run, delegation)
        pending = self._approvals.get_nonterminal_for_run(run.id)
        if pending is not None and not _pending_approval_matches_root(
            pending,
            job=job,
            run=run,
            delegation=delegation,
            worker_generation_id=worker_generation_id,
            next_callback_ordinal=next_callback_ordinal,
        ):
            raise SequentialCancellationIntegrityError(
                "pending computer approval lineage is invalid."
            )
        invalidated = self._approvals.invalidate_for_cancellation_in_current_transaction(
            scope=scope,
            run_id=run.id,
            transitioned_at=transitioned_at,
        )
        if pending is None:
            if invalidated is not None:
                raise SequentialCancellationIntegrityError(
                    "computer approval invalidation created a record."
                )
        elif (
            type(invalidated) is not SequentialComputerOperationApproval
            or invalidated.approval_id != pending.approval_id
            or invalidated.state is not SequentialComputerOperationApprovalState.INVALIDATED
            or invalidated.invalidation_code
            is not SequentialComputerOperationApprovalInvalidationCode.RUN_CANCELLED
            or invalidated.payload["state_changed_at"] != transitioned_at
        ):
            raise SequentialCancellationIntegrityError(
                "computer approval cancellation invalidation is unproven."
            )
        if self._approvals.get_nonterminal_for_run(run.id) is not None:
            raise SequentialCancellationIntegrityError(
                "pending computer approval survived cancellation invalidation."
            )


def _require_cancellation_currentness_result(
    result: object,
    *,
    reason_code: str,
) -> None:
    if reason_code not in _CANCELLATION_REASONS:
        raise SequentialCancellationIntegrityError("cancellation reason is invalid.")
    if type(result) is not SequentialExecutionCurrentnessResult:
        raise SequentialCancellationIntegrityError("cancellation currentness result is malformed.")
    if result.state is SequentialExecutionCurrentnessState.UNAVAILABLE:
        raise SequentialCancellationCurrentnessUnavailable(
            "sequential cancellation currentness is unavailable."
        )
    expected = (
        SequentialExecutionCurrentnessState.DENIED
        if reason_code == "outer_authority_revoked"
        else SequentialExecutionCurrentnessState.READY
    )
    if result.state is not expected:
        raise SequentialCancellationIntegrityError(
            "cancellation binding or authority currentness is unproven."
        )


def _require_live_sequential_root(
    job: Job,
    run: Run,
    delegation: SequentialRunDelegation,
) -> None:
    if (
        type(job) is not Job
        or type(run) is not Run
        or type(delegation) is not SequentialRunDelegation
        or job.job_type != SEQUENTIAL_AGENT_RUN_JOB_TYPE
        or job.state is not JobState.RUNNING
        or run.job_id != job.id
        or run.state is not RunState.RUNNING
        or delegation.scope.job_id != job.id
        or delegation.scope.run_id != run.id
        or delegation.state not in _LIVE_DELEGATION_STATES
    ):
        raise SequentialCancellationIntegrityError(
            "sequential cancellation root is no longer live."
        )
    try:
        metadata = validate_sequential_agent_run_job_metadata(job.payload)
        binding = metadata["binding"]
        durable_scope = delegation.scope.payload
        if (
            metadata["delegation_id"] != delegation.delegation_id
            or metadata["delegation_scope_digest"] != delegation.delegation_scope_digest
            or metadata["invocation_id"] != durable_scope["invocation_id"]
            or metadata["binding_digest"] != durable_scope["agent_binding_digest"]
            or metadata["plan_commitment"] != durable_scope["plan_commitment"]
            or binding["computer_output_flow_id"] != SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID
            or durable_scope["computer_output_flow_id"] != SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID
        ):
            raise ValueError
    except Exception:
        raise SequentialCancellationIntegrityError(
            "sequential cancellation lineage changed."
        ) from None


def _pending_approval_matches_root(
    approval: SequentialComputerOperationApproval,
    *,
    job: Job,
    run: Run,
    delegation: SequentialRunDelegation,
    worker_generation_id: str,
    next_callback_ordinal: int,
) -> bool:
    if type(approval) is not SequentialComputerOperationApproval or approval.state not in {
        SequentialComputerOperationApprovalState.PREPARED,
        SequentialComputerOperationApprovalState.APPROVED,
    }:
        return False
    payload = approval.payload
    scope = delegation.scope.payload
    return (
        delegation.state is SequentialRunDelegationState.ACTIVE
        and payload["invocation_id"] == scope["invocation_id"]
        and payload["job_id"] == job.id
        and payload["run_id"] == run.id
        and payload["delegation_id"] == delegation.delegation_id
        and payload["expected_delegation_revision"] == delegation.revision
        and payload["prospective_allowance_ordinal"] == delegation.next_allowance_ordinal
        and payload["worker_generation_id"] == worker_generation_id
        and payload["callback_ordinal"] == next_callback_ordinal
        and delegation.active_operation_id is None
    )
