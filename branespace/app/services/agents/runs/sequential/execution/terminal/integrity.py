"""Concrete aggregate terminal integrity fence for ADR-123."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, NoReturn, Protocol

from branespace.app.runtime.agent_worker.recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
)
from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerBootstrapSession,
    _require_agent_run_sequential_worker_clean_termination_evidence,
    _require_agent_run_sequential_worker_launch_cleanup_evidence,
    _require_agent_run_sequential_worker_termination_evidence,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SequentialExecutionCurrentnessResult,
    SequentialExecutionCurrentnessState,
    SequentialExecutionLifecycleCurrentnessPhase,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.currentness import (
    SequentialAgentExecutionCurrentnessCustody,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.prelaunch import (
    WORKER_LAUNCH_FAILED_REASON_CODE,
    SequentialAgentPrelaunchFailureCurrentnessCustody,
)
from branespace.app.services.agents.runs.sequential.execution.host.session_contracts import (
    SequentialAgentHostCallbacksFreezeProof,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE,
    SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE,
    SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
    SequentialMoveLifecycleSnapshot,
    SequentialMoveRecord,
    SequentialMoveRole,
)
from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
    InitializedSequentialAgentSessionClaim,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_facts import (
    SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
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
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.memory.memory_operations import MEMORY_RECALL_CAPABILITY_NAME
from branespace.kernel.domain.models.model_invocations import MODEL_INVOCATION_STARTED_EVENT_TYPE
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.json_values import detached_value
from branespace.kernel.domain.tools.agent.execution.operations import TOOL_INVOCATION_MOVE_TYPE
from branespace.kernel.ports.agents.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalReader,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope

from .acquisition_integrity import require_acquisition_fact_inventory, require_acquisition_facts
from .delegation_integrity import (
    final_sequential_delegation_revision_is_consistent,
)
from .fact_integrity import (
    _NATIVE_TOOL_SPECS,
    SequentialMoveFactEvidence,
    SequentialTerminalIntegrityComputerOperations,
    SequentialTerminalIntegrityError,
    SequentialTerminalIntegrityEvents,
    SequentialTerminalIntegrityRelations,
    _require_computer_facts,
    _require_memory_facts,
    _require_model_facts,
    _require_move_metadata,
    _require_native_tool_facts,
)
from .fact_inventory import terminal_fact_inventory

_WORKER_TERMINATION_PROOF_SEAL = object()

if TYPE_CHECKING:
    from branespace.app.services.agents.runs.function_tools.execution.currentness import (
        FunctionToolRunCurrentness,
    )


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


class SequentialTerminalCancellationRequested(RuntimeError):
    """The owning writer observed a request that must enter cancellation."""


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
        computer_approvals: SequentialComputerOperationApprovalReader,
        currentness: (
            SequentialAgentExecutionCurrentnessCustody
            | SequentialAgentPrelaunchFailureCurrentnessCustody
            | FunctionToolRunCurrentness
        ),
        storage_phase=None,
    ) -> None:
        from branespace.app.services.agents.runs.function_tools.execution.currentness import (
            FunctionToolRunCurrentness,
        )
        from branespace.app.services.agents.runs.function_tools.execution.terminal_facts import (
            FunctionToolTerminalFacts,
        )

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
            FunctionToolRunCurrentness,
        } or any(not callable(getattr(owner, name, None)) for owner, name in required):
            raise TypeError("sequential terminal integrity collaborators are incomplete.")
        self._transactions = transactions
        self._events = events
        self._relations = relations
        self._computer_operations = computer_operations
        self._computer_approvals = computer_approvals
        self._currentness = currentness
        self._storage_phase = storage_phase
        self._validated_prefix = None
        self._function_tools = (
            FunctionToolTerminalFacts(
                currentness=currentness,
                transactions=transactions,
                events=events,
                relations=relations,
                storage_phase=storage_phase,
            )
            if type(currentness) is FunctionToolRunCurrentness
            else None
        )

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
        self._validated_prefix = None
        if self._storage_phase is not None:
            self._storage_phase.require(scope=scope)
        if (terminal_kind != "cancelled" and self._function_tools is not None
                and self._currentness._turn_cancellation_requested(storage_phase=self._storage_phase)):
            raise SequentialTerminalCancellationRequested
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
            storage_phase=self._storage_phase,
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
            verified_tool_move_ids=self._require_function_tools(
                metadata, delegation, moves, lifecycle
            ),
        )
        if self._storage_phase is not None:
            self._validated_prefix = scope, detached_value(
                (metadata, moves, lifecycle, terminal_kind, reason_code)
            )

    def require_terminal_readback(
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
        terminal_event: Event,
    ) -> None:
        """Validate provisional terminal facts in the already admitted writer.

        Current authority was checked before its fixed writes. Re-observing
        authority here would duplicate the same transaction's admission.
        """
        self._transactions.require_active(scope)
        if self._storage_phase is not None:
            self._storage_phase.require(scope=scope)
        metadata = _require_root(job, run, delegation, terminal_kind, before_close=False)
        if self._storage_phase is not None:
            proof, self._validated_prefix = self._validated_prefix, None
            if (proof is None or proof[0] is not scope or type(terminal_event) is not Event
                    or proof[1] != (metadata, moves, lifecycle, terminal_kind, reason_code)):
                raise SequentialTerminalIntegrityError("terminal receipt lost its validated prefix.")
            # The fixed command changes only terminal roots. Its native results
            # are exact; this writer's already proven Move history is unchanged.
            return
        if (
            type(terminal_event) is not Event
            or self._events.get_event(terminal_event.id) != terminal_event
        ):
            raise SequentialTerminalIntegrityError("terminal event readback changed.")
        _require_no_pending_computer_approval(self._computer_approvals, run_id=run.id)
        _require_lifecycle_facts(
            events=self._events,
            relations=self._relations,
            computer_operations=self._computer_operations,
            metadata=metadata,
            delegation=delegation,
            moves=moves,
            lifecycle=lifecycle,
            verified_tool_move_ids=self._require_function_tools(
                metadata, delegation, moves, lifecycle
            ),
        )

    def _require_function_tools(self, metadata, delegation, moves, lifecycle):
        if self._function_tools is None:
            return frozenset()
        try:
            return self._function_tools.require(
                metadata=metadata, delegation=delegation, moves=moves, lifecycle=lifecycle
            )
        except Exception as exc:
            raise SequentialTerminalIntegrityError(
                "function-tool terminal facts are unproven."
            ) from exc


def _require_no_pending_computer_approval(
    approvals: SequentialComputerOperationApprovalReader,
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
        | FunctionToolRunCurrentness
    ),
    *,
    scope: TransactionScope | None,
    phase: SequentialExecutionLifecycleCurrentnessPhase,
    job: Job,
    run: Run,
    delegation: SequentialRunDelegation,
    terminal_kind: str,
    reason_code: str,
    storage_phase=None,
) -> None:
    from branespace.app.services.agents.runs.function_tools.execution.currentness import (
        FunctionToolRunCurrentness,
    )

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
            storage_phase=storage_phase,
        )
    else:
        if type(currentness) not in {
            SequentialAgentExecutionCurrentnessCustody,
            FunctionToolRunCurrentness,
        }:
            raise SequentialTerminalIntegrityError(
                "terminal lifecycle lacks exact worker currentness custody."
            )
        result = currentness.inspect_lifecycle_currentness(
            phase=phase,
            job=job,
            run=run,
            delegation=delegation,
            **(
                {"transaction_scope": scope, "storage_phase": storage_phase}
                if storage_phase is not None
                or (
                    type(currentness) is FunctionToolRunCurrentness
                    and currentness._selected is not None
                )
                else {}
            ),
        )
    if type(result) is not SequentialExecutionCurrentnessResult:
        raise SequentialTerminalIntegrityError("terminal currentness result is malformed.")
    if result.state is SequentialExecutionCurrentnessState.UNAVAILABLE:
        raise SequentialTerminalCurrentnessUnavailable
    expected_states = {SequentialExecutionCurrentnessState.READY}
    if terminal_kind == "cancelled" and reason_code == "outer_authority_revoked":
        expected_states = {SequentialExecutionCurrentnessState.DENIED}
    elif terminal_kind == "failed" and reason_code == "binding_or_authority_changed":
        # A later reapproval cannot erase the owner's already known fatal denial.
        expected_states.add(SequentialExecutionCurrentnessState.DENIED)
    if not any(result.state is expected for expected in expected_states):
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


def _require_lifecycle_facts(
    *,
    events: SequentialTerminalIntegrityEvents,
    relations: SequentialTerminalIntegrityRelations,
    computer_operations: SequentialTerminalIntegrityComputerOperations,
    metadata: Mapping[str, Any],
    delegation: SequentialRunDelegation,
    moves: tuple[Move, ...],
    lifecycle: SequentialMoveLifecycleSnapshot,
    verified_tool_move_ids: frozenset[str] = frozenset(),
) -> None:
    if len(moves) != len(lifecycle.records):
        raise SequentialTerminalIntegrityError("Move prefix cardinality changed.")
    all_events = terminal_fact_inventory(
        events, records=lifecycle.records, invocation_id=metadata["invocation_id"]
    )
    by_id = {event.id: event for event in all_events}
    if len(by_id) != len(all_events):
        raise SequentialTerminalIntegrityError("fact event identifiers are not unique.")
    evidence = tuple(
        _evidence_from_record(record, events=all_events)
        for record in lifecycle.records
        if record.role is not SequentialMoveRole.TOOL_INVOCATION
    )
    _require_outer_fact_cardinality(
        all_events,
        evidence=evidence,
        invocation_id=metadata["invocation_id"],
    )
    seen_ids: set[str] = set()
    memory_count = 0
    computer_count = 0
    facts_by_move = {item.move.id: item for item in evidence}
    if {
        move.id for move in moves if move.move_type == TOOL_INVOCATION_MOVE_TYPE
    } != verified_tool_move_ids:
        raise SequentialTerminalIntegrityError("Tool Move inventory is unproven.")
    for expected_sequence, (move, record) in enumerate(
        zip(moves, lifecycle.records, strict=True),
        start=1,
    ):
        if move != record.move or move.sequence != expected_sequence:
            raise SequentialTerminalIntegrityError("Move prefix is not canonical.")
        if record.role is SequentialMoveRole.TOOL_INVOCATION:
            if (
                metadata["execution_profile"] not in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
                or move.id not in verified_tool_move_ids
            ):
                raise SequentialTerminalIntegrityError("Tool Move is not admitted by this profile.")
            continue
        facts = facts_by_move[move.id]
        move_metadata = _require_move_metadata(
            move,
            metadata,
            delegation,
            prior_computer_move_count=computer_count,
        )
        ids = tuple(
            item
            for item in (
                facts.selection_event_id,
                facts.intent_event_id,
                facts.started_event_id,
                facts.terminal_event_id,
                facts.trace_event_id,
                facts.relation_id,
            )
            if item is not None
        )
        if seen_ids.intersection(ids) or len(ids) != len(set(ids)):
            raise SequentialTerminalIntegrityError("Move fact identifiers are reused.")
        seen_ids.update(ids)
        if record.role is SequentialMoveRole.MEMORY_RECALL:
            memory_count += 1
            _require_memory_facts(facts, by_id=by_id, relations=relations, metadata=metadata)
        elif record.role is SequentialMoveRole.MODEL_INFERENCE:
            _require_model_facts(
                facts,
                by_id=by_id,
                all_events=all_events,
                relations=relations,
                metadata=metadata,
                move_metadata=move_metadata,
                earlier_moves=moves[: expected_sequence - 1],
                expected_job_id=delegation.scope.job_id,
            )
        elif record.role is SequentialMoveRole.COMPUTER_ARTIFACT_ACQUISITION:
            require_acquisition_facts(
                facts,
                by_id=by_id,
                relations=relations,
                metadata=metadata,
                move_metadata=move_metadata,
                expected_job_id=delegation.scope.job_id,
            )
        elif record.role is SequentialMoveRole.COMPUTER_EXECUTION:
            _require_computer_facts(
                facts,
                by_id=by_id,
                relations=relations,
                metadata=metadata,
                move_metadata=move_metadata,
                delegation=delegation,
                operations=computer_operations,
            )
            computer_count += 1
        elif record.role in {
            SequentialMoveRole.IMAGE_GENERATION,
            SequentialMoveRole.WEB_SEARCH,
        }:
            _require_native_tool_facts(
                facts,
                by_id=by_id,
                relations=relations,
                metadata=metadata,
                move_metadata=move_metadata,
                expected_job_id=delegation.scope.job_id,
            )
        else:
            raise SequentialTerminalIntegrityError("Move role is not admitted by this profile.")
    if memory_count > 1 or (metadata["binding"]["memory_mode"] == "disabled" and memory_count):
        raise SequentialTerminalIntegrityError("Memory Recall Move cardinality is invalid.")
    _require_final_delegation_revision(delegation, completed_computer_count=computer_count)


def _evidence_from_record(
    record: SequentialMoveRecord,
    *,
    events: tuple[Event, ...],
) -> SequentialMoveFactEvidence:
    if type(record) is not SequentialMoveRecord or record.terminal is None:
        raise SequentialTerminalIntegrityError("terminal Move lacks lifecycle evidence.")
    terminal_ids = record.terminal.terminal_event_ids
    selection_id = (
        record.intent.supporting_event_ids[0] if record.intent.supporting_event_ids else None
    )
    started_id = None
    if record.role is SequentialMoveRole.MODEL_INFERENCE:
        intent = next((item for item in events if item.id == record.intent.intent_event_id), None)
        child_id = None if intent is None else intent.payload.get("child_model_invocation_id")
        started = tuple(
            item
            for item in events
            if item.event_type == MODEL_INVOCATION_STARTED_EVENT_TYPE
            and item.payload.get("invocation_id") == child_id
        )
        if len(started) > 1:
            raise SequentialTerminalIntegrityError("model started fact is duplicated.")
        started_id = None if not started else started[0].id
    native_tool = record.role in {
        SequentialMoveRole.IMAGE_GENERATION,
        SequentialMoveRole.WEB_SEARCH,
    }
    return SequentialMoveFactEvidence(
        move=record.move,
        selection_event_id=selection_id,
        intent_event_id=record.intent.intent_event_id,
        started_event_id=started_id,
        terminal_event_id=(None if native_tool or not terminal_ids else terminal_ids[0]),
        trace_event_id=(
            terminal_ids[0]
            if native_tool and terminal_ids
            else (terminal_ids[1] if len(terminal_ids) > 1 else None)
        ),
        relation_id=record.terminal.relation_id,
    )


def _require_outer_fact_cardinality(
    events: tuple[Event, ...],
    *,
    evidence: tuple[SequentialMoveFactEvidence, ...],
    invocation_id: str,
) -> None:
    require_acquisition_fact_inventory(events, evidence=evidence, invocation_id=invocation_id)
    expected_memory = {
        item.intent_event_id
        for item in evidence
        if item.move.move_type == SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE
    } | {
        item.terminal_event_id
        for item in evidence
        if item.move.move_type == SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE
        and item.terminal_event_id is not None
    }
    actual_memory = {
        item.id
        for item in events
        if item.event_type
        in {
            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
        }
        and item.payload.get("parent_operation_id") == invocation_id
        and item.payload.get("capability_name") == MEMORY_RECALL_CAPABILITY_NAME
    }
    expected_model = {
        fact_id
        for item in evidence
        if item.move.move_type == SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE
        for fact_id in (item.selection_event_id, item.intent_event_id)
        if fact_id is not None
    }
    actual_model = {
        item.id
        for item in events
        if item.event_type
        in {
            SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
            AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
        }
        and item.payload.get("invocation_id") == invocation_id
    }
    expected_computer = {
        fact_id
        for item in evidence
        if item.move.move_type == SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE
        for fact_id in (item.intent_event_id, item.terminal_event_id)
        if fact_id is not None
    }
    actual_computer = {
        item.id
        for item in events
        if item.event_type
        in {
            SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
            SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
        }
        and item.payload.get("invocation_id") == invocation_id
    }
    native_move_ids = {
        item.move.id for item in evidence if item.move.move_type in _NATIVE_TOOL_SPECS
    }
    expected_native_intents = {
        item.intent_event_id for item in evidence if item.move.move_type in _NATIVE_TOOL_SPECS
    }
    actual_native_intents = {
        item.id
        for item in events
        if item.event_type == SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE
        and item.payload.get("invocation_id") == invocation_id
    }
    expected_native_traces = {
        item.trace_event_id
        for item in evidence
        if item.move.move_type in _NATIVE_TOOL_SPECS and item.trace_event_id is not None
    }
    actual_native_traces = {
        item.id
        for item in events
        if item.event_type == CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
        and item.payload.get("invocation_id") in native_move_ids
    }
    if (
        actual_memory != expected_memory
        or actual_model != expected_model
        or actual_computer != expected_computer
        or actual_native_intents != expected_native_intents
        or actual_native_traces != expected_native_traces
    ):
        raise SequentialTerminalIntegrityError("outer Move fact cardinality is invalid.")


def _require_final_delegation_revision(
    delegation: SequentialRunDelegation,
    *,
    completed_computer_count: int,
) -> None:
    if not final_sequential_delegation_revision_is_consistent(
        delegation,
        completed_computer_count=completed_computer_count,
    ):
        raise SequentialTerminalIntegrityError("delegation revision history is inconsistent.")
