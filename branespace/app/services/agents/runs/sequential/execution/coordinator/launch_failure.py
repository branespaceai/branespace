"""Exact prelaunch closure for a proven ADR-123 worker launch failure."""

from __future__ import annotations

from pathlib import Path

from branespace.app.runtime.agent_worker.recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.prelaunch import (
    SequentialAgentPrelaunchFailureCurrentnessCustody,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveLifecycleSnapshot,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.integrity import (
    SequentialAgentRunTerminalIntegrityFence,
    _mint_sequential_worker_launch_failure_proof,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SequentialAgentRunTerminalizer,
    SequentialTerminalizationResult,
)
from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
    InitializedSequentialAgentSessionClaim,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.services.extensions.runtime.service import RuntimeService

SEQUENTIAL_LAUNCH_FAILURE_TERMINALIZATION_UNAVAILABLE_REASON = (
    "sequential agent launch failure terminalization is unavailable."
)


def terminalize_sequential_agent_worker_launch_failure(
    *,
    app_home: Path,
    claim: InitializedSequentialAgentSessionClaim,
    recipe: AgentRunSequentialWorkerLaunchRecipe,
    cleanup_evidence: object,
    currentness: SequentialAgentPrelaunchFailureCurrentnessCustody,
    recorded_at: str,
) -> SequentialTerminalizationResult:
    """Close an exact zero-Move launch failure through its retained persistence."""

    if not isinstance(app_home, Path):
        raise TypeError("launch failure terminalization requires an app-home path.")
    if type(claim) is not InitializedSequentialAgentSessionClaim:
        raise TypeError("launch failure terminalization requires initialized session custody.")
    if type(recipe) is not AgentRunSequentialWorkerLaunchRecipe:
        raise TypeError("launch failure terminalization requires the exact launch recipe.")
    if type(currentness) is not SequentialAgentPrelaunchFailureCurrentnessCustody:
        raise TypeError("launch failure terminalization requires prelaunch currentness custody.")
    try:
        worker = _mint_sequential_worker_launch_failure_proof(
            claim=claim,
            recipe=recipe,
            cleanup_evidence=cleanup_evidence,
        )
    except TypeError, ValueError:
        return SequentialTerminalizationResult(
            state="unavailable",
            reason_code="worker_launch_proof_invalid",
        )

    try:
        if (
            resolve_home(app_home) != currentness._app_home
            or claim._storage_provider is not currentness._storage_provider
            or claim._history != currentness._history
        ):
            raise ValueError("launch failure persistence differs from its currentness custody.")
        with claim._storage_provider.session() as storage:
            with storage.read_snapshot():
                storage.history.require_current(claim._history)
            transactions = storage.transactions
            runtime_store, events = storage.runtime, storage.events
            terminalizer = SequentialAgentRunTerminalizer(
                runtime_store=runtime_store,
                runtime=RuntimeService(
                    runtime=runtime_store,
                    events=events,
                    transactions=transactions,
                ),
                events=events,
                delegations=storage.sequential_delegations,
                transactions=transactions,
                fence=SequentialAgentRunTerminalIntegrityFence(
                    transactions=transactions,
                    events=events,
                    relations=storage.relations,
                    computer_operations=storage.sequential_computer_operations,
                    computer_approvals=storage.sequential_computer_approvals,
                    currentness=currentness,
                ),
            )
            return terminalizer.terminalize_failure(
                job_id=claim.job.id,
                run_id=claim.run.id,
                delegation_id=claim.delegation.delegation_id,
                expected_delegation_revision=claim.delegation.revision,
                lifecycle_owner=_ZERO_MOVE_LAUNCH_FAILURE_LIFECYCLE,
                worker=worker,
                reason_code="worker_launch_failed",
                recorded_at=recorded_at,
            )
    except Exception:
        return SequentialTerminalizationResult(
            state="unavailable",
            reason_code=SEQUENTIAL_LAUNCH_FAILURE_TERMINALIZATION_UNAVAILABLE_REASON,
        )


class _ZeroMoveLaunchFailureLifecycle:
    __slots__ = ()

    def freeze(self) -> SequentialMoveLifecycleSnapshot:
        return SequentialMoveLifecycleSnapshot(
            callback_attempt_count=0,
            callback_return_count=0,
            records=(),
            poisoned=False,
            outcome_unknown=False,
            cancellation_revoked=False,
        )


_ZERO_MOVE_LAUNCH_FAILURE_LIFECYCLE = _ZeroMoveLaunchFailureLifecycle()
