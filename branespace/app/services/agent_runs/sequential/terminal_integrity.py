"""Concrete aggregate terminal integrity fence for ADR-123."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, NoReturn, Protocol

from branespace.app.runtime.agent_run_worker import (
    AgentRunSequentialWorkerBootstrapSession,
    _require_agent_run_sequential_worker_clean_termination_evidence,
    _require_agent_run_sequential_worker_launch_cleanup_evidence,
    _require_agent_run_sequential_worker_termination_evidence,
)
from branespace.app.runtime.agent_run_worker_recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
)
from branespace.app.services.agent_runs.sequential.currentness import (
    SequentialAgentExecutionCurrentnessCustody,
)
from branespace.app.services.agent_runs.sequential.currentness_contracts import (
    SequentialExecutionCurrentnessResult,
    SequentialExecutionCurrentnessState,
    SequentialExecutionLifecycleCurrentnessPhase,
)
from branespace.app.services.agent_runs.sequential.currentness_prelaunch import (
    WORKER_LAUNCH_FAILED_REASON_CODE,
    SequentialAgentPrelaunchFailureCurrentnessCustody,
)
from branespace.app.services.agent_runs.sequential.host_session_contracts import (
    SequentialAgentHostCallbacksFreezeProof,
)
from branespace.app.services.agent_runs.sequential.lifecycle_types import (
    SequentialMoveLifecycleSnapshot,
)
from branespace.app.services.agent_runs.sequential.session_initialization import (
    InitializedSequentialAgentSessionClaim,
)
from branespace.app.services.agent_runs.sequential.terminal_fact_integrity import (
    SequentialTerminalIntegrityComputerOperations,
    SequentialTerminalIntegrityError,
    SequentialTerminalIntegrityEvents,
    SequentialTerminalIntegrityRelations,
    _require_lifecycle_facts,
)
from branespace.kernel.domain.agents.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
)
from branespace.kernel.domain.agents.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    Move,
    Run,
    RunState,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalStore,
)
from branespace.kernel.ports.transactions import TransactionScope

_WORKER_TERMINATION_PROOF_SEAL = object()


class SequentialWorkerTerminationEvidence:
    """Guarded aggregate proof over runtime reap and callback freeze custody."""

    __slots__ = (
        "_authority_scope_digest",
        "_binding_digest",
        "_clean",
        "_exact_pid",
        "_forced",
        "_kind",
        "_launch_nonce",
        "_normal_exit",
        "_provider_id",
        "_provider_plugin_id",
        "_run_id",
        "_session_id",
        "_worker_generation_id",
    )

    def __init__(
        self,
        *,
        kind: str,
        exact_pid: int | None,
        worker_generation_id: str | None,
        launch_nonce: str | None,
        provider_id: str,
        provider_plugin_id: str,
        run_id: str,
        session_id: str | None,
        binding_digest: str,
        authority_scope_digest: str,
        normal_exit: bool,
        forced: bool,
        clean: bool,
        _seal: object,
    ) -> None:
        if _seal is not _WORKER_TERMINATION_PROOF_SEAL:
            raise TypeError("worker termination proof requires live process custody.")
        for name, value in (
            ("_kind", kind),
            ("_exact_pid", exact_pid),
            ("_worker_generation_id", worker_generation_id),
            ("_launch_nonce", launch_nonce),
            ("_provider_id", provider_id),
            ("_provider_plugin_id", provider_plugin_id),
            ("_run_id", run_id),
            ("_session_id", session_id),
            ("_binding_digest", binding_digest),
            ("_authority_scope_digest", authority_scope_digest),
            ("_normal_exit", normal_exit),
            ("_forced", forced),
            ("_clean", clean),
        ):
            object.__setattr__(self, name, value)

    @property
    def success_proven(self) -> bool:
        return self._kind == "clean" and self._clean and self._normal_exit and not self._forced

    @property
    def known_termination_proven(self) -> bool:
        return self._kind in {"clean", "terminated", "launch_cleanup"}

    def require_affinity(
        self,
        *,
        job: Job,
        run: Run,
        metadata: Mapping[str, Any],
        terminal_kind: str,
        reason_code: str,
    ) -> None:
        if (
            run.job_id != job.id
            or self._run_id != run.id
            or self._provider_id != metadata["agent_provider_id"]
            or self._provider_plugin_id != metadata["agent_provider_plugin_id"]
            or self._binding_digest != metadata["binding_digest"]
            or self._authority_scope_digest != metadata["authority_scope_digest"]
        ):
            raise SequentialTerminalIntegrityError("worker termination affinity changed.")
        if reason_code == "worker_launch_failed":
            if self._kind != "launch_cleanup":
                raise SequentialTerminalIntegrityError("launch failure proof was substituted.")
            return
        if self._kind == "launch_cleanup" or self._exact_pid is None:
            raise SequentialTerminalIntegrityError("worker termination proof was substituted.")
        if (
            self._worker_generation_id is None
            or self._session_id is None
            or self._launch_nonce is None
            or (terminal_kind == "completed" and not self.success_proven)
        ):
            raise SequentialTerminalIntegrityError("worker termination affinity is incomplete.")

    def __repr__(self) -> str:
        return "<sequential worker termination proof>"

    def __copy__(self) -> NoReturn:
        raise TypeError("worker termination proof is noncopyable.")

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError("worker termination proof is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("worker termination proof is nonserializable.")

    def __setattr__(self, name: str, value: object) -> NoReturn:
        del name, value
        raise TypeError("worker termination proof is immutable.")


class SequentialTerminalCurrentnessUnavailable(RuntimeError):
    """The exact terminal currentness result could not be established."""


def _mint_clean_sequential_worker_termination_proof(
    *,
    session: AgentRunSequentialWorkerBootstrapSession,
    runtime_evidence: object,
    callbacks: SequentialAgentHostCallbacksFreezeProof,
) -> SequentialWorkerTerminationEvidence:
    evidence = _require_agent_run_sequential_worker_clean_termination_evidence(
        session,
        runtime_evidence,
    )
    _require_callback_affinity(callbacks, evidence)
    return _termination_proof(
        kind="clean",
        evidence=evidence,
        callbacks=callbacks,
        normal_exit=True,
        forced=False,
        clean=True,
    )


def _mint_known_sequential_worker_termination_proof(
    *,
    session: AgentRunSequentialWorkerBootstrapSession,
    runtime_evidence: object,
    callbacks: SequentialAgentHostCallbacksFreezeProof,
) -> SequentialWorkerTerminationEvidence:
    evidence = _require_agent_run_sequential_worker_termination_evidence(
        session,
        runtime_evidence,
    )
    _require_callback_affinity(callbacks, evidence)
    return _termination_proof(
        kind="terminated",
        evidence=evidence,
        callbacks=callbacks,
        normal_exit=evidence.normal_exit,
        forced=evidence.forced_termination,
        clean=False,
    )


def _mint_sequential_worker_launch_failure_proof(
    *,
    claim: InitializedSequentialAgentSessionClaim,
    recipe: AgentRunSequentialWorkerLaunchRecipe,
    cleanup_evidence: object,
) -> SequentialWorkerTerminationEvidence:
    if type(claim) is not InitializedSequentialAgentSessionClaim:
        raise TypeError("worker launch cleanup requires initialized session custody.")
    if type(recipe) is not AgentRunSequentialWorkerLaunchRecipe:
        raise TypeError("worker launch cleanup requires the exact launch recipe.")
    evidence = _require_agent_run_sequential_worker_launch_cleanup_evidence(
        recipe,
        cleanup_evidence,
    )
    run = claim.run
    binding = claim.binding.payload
    metadata = validate_sequential_agent_run_job_metadata(claim.job.payload)
    _require_launch_recipe_binding_affinity(recipe=recipe, binding=binding)
    if metadata["binding"] != binding:
        raise ValueError("worker launch recipe and initialized binding differ.")
    return SequentialWorkerTerminationEvidence(
        kind="launch_cleanup",
        exact_pid=evidence.exact_pid,
        worker_generation_id=None,
        launch_nonce=evidence.launch_nonce,
        provider_id=evidence.provider_id,
        provider_plugin_id=evidence.provider_plugin_id,
        run_id=run.id,
        session_id=None,
        binding_digest=metadata["binding_digest"],
        authority_scope_digest=metadata["authority_scope_digest"],
        normal_exit=evidence.normal_exit,
        forced=evidence.forced_termination,
        clean=False,
        _seal=_WORKER_TERMINATION_PROOF_SEAL,
    )


def _require_launch_recipe_binding_affinity(
    *,
    recipe: AgentRunSequentialWorkerLaunchRecipe,
    binding: Mapping[str, Any],
) -> None:
    steward_plugin_id, contract_id, contract_digest = recipe.contract_sidecar_identity
    if (
        recipe.provider_id != binding["agent_provider_id"]
        or recipe.provider_plugin_id != binding["agent_provider_plugin_id"]
        or recipe.activated_manifest_digest != binding["agent_manifest_digest"]
        or recipe.runtime_artifact_revision != binding["agent_runtime_artifact_revision"]
        or recipe.execution_profile != binding["execution_profile"]
        or recipe.facet_id != binding["agent_worker_handler_facet_id"]
        or steward_plugin_id != binding["agent_contract_steward_plugin_id"]
        or contract_id != binding["agent_contract_id"]
        or contract_digest != binding["agent_contract_digest"]
        or steward_plugin_id != binding["agent_runtime_sidecar_steward_plugin_id"]
        or contract_id != binding["agent_runtime_sidecar_contract_id"]
        or contract_digest != binding["agent_runtime_sidecar_contract_digest"]
    ):
        raise ValueError("worker launch recipe does not match the initialized binding.")


def _require_callback_affinity(
    callbacks: SequentialAgentHostCallbacksFreezeProof,
    evidence: Any,
) -> None:
    if (
        type(callbacks) is not SequentialAgentHostCallbacksFreezeProof
        or evidence.run_id != callbacks.run_id
        or evidence.session_id != callbacks.session_id
        or evidence.worker_generation_id != callbacks.worker_generation_id
        or callbacks.callbacks_frozen is not True
        or callbacks.no_active_callback is not True
    ):
        raise ValueError("worker and callback termination affinities differ.")


def _termination_proof(
    *,
    kind: str,
    evidence: Any,
    callbacks: SequentialAgentHostCallbacksFreezeProof,
    normal_exit: bool,
    forced: bool,
    clean: bool,
) -> SequentialWorkerTerminationEvidence:
    return SequentialWorkerTerminationEvidence(
        kind=kind,
        exact_pid=evidence.exact_pid,
        worker_generation_id=evidence.worker_generation_id,
        launch_nonce=evidence.launch_nonce,
        provider_id=evidence.provider_id,
        provider_plugin_id=evidence.provider_plugin_id,
        run_id=evidence.run_id,
        session_id=evidence.session_id,
        binding_digest=callbacks.binding_digest,
        authority_scope_digest=callbacks.authority_scope_digest,
        normal_exit=normal_exit,
        forced=forced,
        clean=clean,
        _seal=_WORKER_TERMINATION_PROOF_SEAL,
    )


class SequentialTerminalTransactionVerifier(Protocol):
    def require_active(self, scope: TransactionScope | None) -> None: ...


class SequentialAgentRunTerminalIntegrityFence:
    """Production fence over exact same-connection metadata read ports."""

    def __init__(
        self,
        *,
        transactions: SequentialTerminalTransactionVerifier,
        events: SequentialTerminalIntegrityEvents,
        relations: SequentialTerminalIntegrityRelations,
        computer_operations: SequentialTerminalIntegrityComputerOperations,
        computer_approvals: SequentialComputerOperationApprovalStore,
        currentness: (
            SequentialAgentExecutionCurrentnessCustody
            | SequentialAgentPrelaunchFailureCurrentnessCustody
        ),
    ) -> None:
        currentness_method = (
            "inspect_worker_launch_failure_currentness"
            if type(currentness) is SequentialAgentPrelaunchFailureCurrentnessCustody
            else "inspect_lifecycle_currentness"
        )
        required = (
            (transactions, "require_active"),
            (events, "get_event"),
            (events, "list_events_by_type"),
            (relations, "get_relation"),
            (relations, "list_relations_for_target_by_types"),
            (computer_operations, "get_operation"),
            (computer_operations, "get_physical_resource_reservation"),
            (computer_approvals, "get_nonterminal_for_run"),
            (currentness, currentness_method),
        )
        if type(currentness) not in {
            SequentialAgentExecutionCurrentnessCustody,
            SequentialAgentPrelaunchFailureCurrentnessCustody,
        } or any(not callable(getattr(owner, name, None)) for owner, name in required):
            raise TypeError("sequential terminal integrity collaborators are incomplete.")
        self._transactions = transactions
        self._events = events
        self._relations = relations
        self._computer_operations = computer_operations
        self._computer_approvals = computer_approvals
        self._currentness = currentness

    def require_terminalizable_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        job: Job,
        run: Run,
        delegation: SequentialRunDelegation,
        moves: tuple[Move, ...],
        lifecycle: SequentialMoveLifecycleSnapshot,
        terminal_kind: str,
        reason_code: str,
    ) -> None:
        self._transactions.require_active(scope)
        metadata = _require_root(job, run, delegation, terminal_kind, before_close=True)
        _require_currentness(
            self._currentness,
            scope=scope,
            phase=SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_TRANSACTION,
            job=job,
            run=run,
            delegation=delegation,
            terminal_kind=terminal_kind,
            reason_code=reason_code,
        )
        _require_no_pending_computer_approval(self._computer_approvals, run_id=run.id)
        _require_lifecycle_facts(
            events=self._events,
            relations=self._relations,
            computer_operations=self._computer_operations,
            metadata=metadata,
            delegation=delegation,
            moves=moves,
            lifecycle=lifecycle,
        )

    def require_terminal_readback(
        self,
        *,
        job: Job,
        run: Run,
        delegation: SequentialRunDelegation,
        moves: tuple[Move, ...],
        lifecycle: SequentialMoveLifecycleSnapshot,
        terminal_kind: str,
        reason_code: str,
        terminal_event: Event,
    ) -> None:
        metadata = _require_root(job, run, delegation, terminal_kind, before_close=False)
        if (
            type(terminal_event) is not Event
            or self._events.get_event(terminal_event.id) != terminal_event
        ):
            raise SequentialTerminalIntegrityError("terminal event readback changed.")
        _require_currentness(
            self._currentness,
            scope=None,
            phase=SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_READBACK,
            job=job,
            run=run,
            delegation=delegation,
            terminal_kind=terminal_kind,
            reason_code=reason_code,
        )
        _require_no_pending_computer_approval(self._computer_approvals, run_id=run.id)
        _require_lifecycle_facts(
            events=self._events,
            relations=self._relations,
            computer_operations=self._computer_operations,
            metadata=metadata,
            delegation=delegation,
            moves=moves,
            lifecycle=lifecycle,
        )


def _require_no_pending_computer_approval(
    approvals: SequentialComputerOperationApprovalStore,
    *,
    run_id: str,
) -> None:
    try:
        pending = approvals.get_nonterminal_for_run(run_id)
    except Exception as exc:
        raise SequentialTerminalIntegrityError("pending computer approval is unavailable.") from exc
    if pending is not None:
        raise SequentialTerminalIntegrityError("terminal Run retains a pending computer approval.")


def _require_currentness(
    currentness: (
        SequentialAgentExecutionCurrentnessCustody
        | SequentialAgentPrelaunchFailureCurrentnessCustody
    ),
    *,
    scope: TransactionScope | None,
    phase: SequentialExecutionLifecycleCurrentnessPhase,
    job: Job,
    run: Run,
    delegation: SequentialRunDelegation,
    terminal_kind: str,
    reason_code: str,
) -> None:
    del scope
    if reason_code == WORKER_LAUNCH_FAILED_REASON_CODE:
        if type(currentness) is not SequentialAgentPrelaunchFailureCurrentnessCustody:
            raise SequentialTerminalIntegrityError(
                "worker launch failure lacks exact prelaunch currentness custody."
            )
        result = currentness.inspect_worker_launch_failure_currentness(
            phase=phase,
            reason_code=reason_code,
            job=job,
            run=run,
            delegation=delegation,
        )
    else:
        if type(currentness) is not SequentialAgentExecutionCurrentnessCustody:
            raise SequentialTerminalIntegrityError(
                "terminal lifecycle lacks exact worker currentness custody."
            )
        result = currentness.inspect_lifecycle_currentness(
            phase=phase,
            job=job,
            run=run,
            delegation=delegation,
        )
    if type(result) is not SequentialExecutionCurrentnessResult:
        raise SequentialTerminalIntegrityError("terminal currentness result is malformed.")
    if result.state is SequentialExecutionCurrentnessState.UNAVAILABLE:
        raise SequentialTerminalCurrentnessUnavailable
    expected_state = (
        SequentialExecutionCurrentnessState.DENIED
        if reason_code == "binding_or_authority_changed"
        or (terminal_kind == "cancelled" and reason_code == "outer_authority_revoked")
        else SequentialExecutionCurrentnessState.READY
    )
    if result.state is not expected_state:
        raise SequentialTerminalIntegrityError(
            "binding, authority, output, or approval currentness is unproven."
        )


def _require_root(
    job: Job,
    run: Run,
    delegation: SequentialRunDelegation,
    terminal_kind: str,
    *,
    before_close: bool,
) -> Mapping[str, Any]:
    if (
        type(job) is not Job
        or type(run) is not Run
        or type(delegation) is not SequentialRunDelegation
        or job.job_type != SEQUENTIAL_AGENT_RUN_JOB_TYPE
        or run.job_id != job.id
        or delegation.scope.job_id != job.id
        or delegation.scope.run_id != run.id
    ):
        raise SequentialTerminalIntegrityError("terminal root is inconsistent.")
    metadata = validate_sequential_agent_run_job_metadata(job.payload)
    binding = metadata["binding"]
    scope = delegation.scope.payload
    if (
        metadata["delegation_id"] != delegation.delegation_id
        or metadata["delegation_scope_digest"] != delegation.delegation_scope_digest
        or metadata["invocation_id"] != scope["invocation_id"]
        or metadata["binding_digest"] != scope["agent_binding_digest"]
        or metadata["plan_commitment"] != scope["plan_commitment"]
        or binding["computer_output_flow_id"] != scope["computer_output_flow_id"]
        or binding["computer_binding"]["physical_resource_lock_id"]
        != scope["physical_resource_lock_id"]
    ):
        raise SequentialTerminalIntegrityError("terminal lineage is inconsistent.")
    if before_close:
        allowed = (
            {SequentialRunDelegationState.REVOKED}
            if terminal_kind == "cancelled"
            else {
                SequentialRunDelegationState.ACTIVE,
                SequentialRunDelegationState.EXHAUSTED,
                SequentialRunDelegationState.EXPIRED,
            }
        )
        if (job.state, run.state) != (
            JobState.RUNNING,
            RunState.RUNNING,
        ) or delegation.state not in allowed:
            raise SequentialTerminalIntegrityError("terminal root is not live.")
        return metadata
    states = {
        "completed": (JobState.COMPLETED, RunState.COMPLETED),
        "failed": (JobState.FAILED, RunState.FAILED),
        "cancelled": (JobState.CANCELLED, RunState.CANCELLED),
    }
    reasons = {
        "completed": SequentialRunDelegationTerminalReason.RUN_COMPLETED,
        "failed": SequentialRunDelegationTerminalReason.RUN_FAILED,
        "cancelled": SequentialRunDelegationTerminalReason.RUN_CANCELLED,
    }
    if (
        (job.state, run.state) != states.get(terminal_kind)
        or delegation.state is not SequentialRunDelegationState.CLOSED
        or delegation.terminal_reason is not reasons.get(terminal_kind)
        or delegation.active_operation_id is not None
    ):
        raise SequentialTerminalIntegrityError("terminal root readback is inconsistent.")
    return metadata
