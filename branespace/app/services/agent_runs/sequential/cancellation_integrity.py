"""Exact cancellation-currentness fence for the ADR-123 Sub-goal-1 slice."""

from __future__ import annotations

from typing import Protocol

from branespace.app.services.agent_runs.sequential.currentness import (
    SequentialAgentExecutionCurrentnessCustody,
)
from branespace.app.services.agent_runs.sequential.currentness_contracts import (
    SequentialExecutionCurrentnessResult,
    SequentialExecutionCurrentnessState,
    SequentialExecutionLifecycleCurrentnessPhase,
)
from branespace.kernel.domain.agents.sequential_run_delegations import (
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    SequentialRunDelegation,
    SequentialRunDelegationState,
)
from branespace.kernel.domain.agents.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import Job, JobState, Run, RunState
from branespace.kernel.ports.transactions import TransactionScope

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


class SequentialCancellationIntegrityError(RuntimeError):
    """Cancellation cannot safely mutate the exact Sub-goal-1 aggregate."""


class SequentialCancellationCurrentnessUnavailable(RuntimeError):
    """Cancellation currentness could not be classified without uncertainty."""


class SequentialCancellationTransactionVerifier(Protocol):
    """Verifier for the exact transaction that owns delegation revocation."""

    def require_active(self, scope: TransactionScope | None) -> None: ...


class SequentialAgentRunCancellationIntegrityFence:
    """Fail-closed cancellation fence over one exact execution custody.

    Sub-goal 1 has no computer callback or approval implementation.  Its
    invalidation hook is consequently a verified no-op: both cancellation
    barriers prove that no allowance was reserved and no operation is active.
    """

    __slots__ = ("_currentness", "_transactions")

    def __init__(
        self,
        *,
        transactions: SequentialCancellationTransactionVerifier,
        currentness: SequentialAgentExecutionCurrentnessCustody,
    ) -> None:
        if (
            not callable(getattr(transactions, "require_active", None))
            or type(currentness) is not SequentialAgentExecutionCurrentnessCustody
        ):
            raise TypeError("sequential cancellation integrity collaborators are incomplete.")
        self._transactions = transactions
        self._currentness = currentness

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

        self._transactions.require_active(scope)
        _require_subgoal1_root_without_computer_operation(job, run, delegation)
        try:
            result = self._currentness.inspect_lifecycle_currentness(
                phase=SequentialExecutionLifecycleCurrentnessPhase.CANCELLATION_TRANSACTION,
                job=job,
                run=run,
                delegation=delegation,
            )
        except Exception:
            raise SequentialCancellationCurrentnessUnavailable(
                "sequential cancellation currentness is unavailable."
            ) from None
        _require_cancellation_currentness_result(result, reason_code=reason_code)
        _require_subgoal1_root_without_computer_operation(job, run, delegation)

    def invalidate_pending_computer_approval_in_transaction(
        self,
        *,
        scope: TransactionScope,
        job: Job,
        run: Run,
        delegation: SequentialRunDelegation,
        reason: str,
    ) -> None:
        """Verify the closed Sub-goal-1 absence invariant without mutating it."""

        self._transactions.require_active(scope)
        if reason != "run_cancelled":
            raise SequentialCancellationIntegrityError(
                "computer approval invalidation reason is invalid."
            )
        _require_subgoal1_root_without_computer_operation(job, run, delegation)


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


def _require_subgoal1_root_without_computer_operation(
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
        or delegation.allowance_reserved != 0
        or delegation.next_allowance_ordinal != 1
        or delegation.active_operation_id is not None
    ):
        raise SequentialCancellationIntegrityError(
            "Sub-goal-1 cancellation root or computer absence invariant changed."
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
            "Sub-goal-1 cancellation lineage changed."
        ) from None
