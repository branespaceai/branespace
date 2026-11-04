"""Aggregate terminalization for one ADR-123 sequential agent Run.

The engine worker and role adapters retain transient content and process
custody.  This module owns only the final, content-free lifecycle transaction:
one outer success trace *or* one failure/cancellation closure, the exact
delegation CAS, and the Run/Job transition.  Unknown commit, readback, effect,
or worker custody is never converted into a terminal fact.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Protocol

from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE,
    SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
    SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE,
    SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
    SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
    SequentialMoveLifecycleSnapshot,
    SequentialMoveRole,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunProviderResult
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_INVOKE_COMMAND,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_SUCCEEDED_REASON,
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload_with_agent_run_initiator,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
    close_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    AgentRunSequentialResponse,
    AgentRunSequentialTerminalClosure,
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
    MoveState,
    Run,
    RunState,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.tools.agent.authority.scopes import (
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition_facts import (
    COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE,
)
from branespace.kernel.domain.tools.agent.execution.operations import TOOL_INVOCATION_MOVE_TYPE
from branespace.kernel.ports.agents.sequential_run_delegations import (
    SequentialRunDelegationCompareAndSetError,
    SequentialRunDelegationStore,
    SequentialRunTerminalCommand,
    SequentialRunTerminalFacts,
    SequentialRunTerminalFactsInvalid,
    SequentialRunTerminalResult,
)
from branespace.kernel.ports.extensions.runtime import RuntimeStore
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.transactions import (
    RollbackVerifyingTransactionManager,
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
    TransactionScope,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService

from .integrity import (
    SequentialTerminalCancellationRequested,
    SequentialTerminalCurrentnessUnavailable,
    SequentialWorkerTerminationEvidence,
)

SEQUENTIAL_RUNTIME_EVENT_SOURCE = "kernel.agent.runtime"
SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE = "kernel.agent.run.sequential.failure_closed"
SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE = "kernel.agent.run.sequential.cancellation_closed"
SEQUENTIAL_TERMINAL_CLOSURE_SCHEMA_ID = "agent.run.sequential.terminal_closure.v1"
SEQUENTIAL_RESPONSE_SCHEMA_ID = "agent.run.sequential.response.v1"

SEQUENTIAL_TERMINALIZATION_UNAVAILABLE_REASON = "sequential agent terminalization is unavailable."
SEQUENTIAL_TERMINALIZATION_OUTCOME_UNKNOWN_REASON = (
    "sequential agent terminalization outcome is unknown."
)

SEQUENTIAL_FAILURE_REASONS = frozenset(
    {
        "agent_result_invalid",
        "worker_launch_failed",
        "worker_failed",
        "worker_protocol_invalid",
        "callback_invalid",
        "binding_or_authority_changed",
        "memory_recall_failed",
        "model_inference_failed",
        "computer_admission_invalid",
        "computer_delegation_expired",
        "computer_delegation_exhausted",
        "computer_operation_approval_denied",
        "computer_operation_approval_expired",
        "computer_resource_unavailable",
        "image_generation_failed",
        "web_search_failed",
    }
)
SEQUENTIAL_CANCELLATION_REASONS = frozenset(
    {"operator_cancelled", "outer_authority_revoked", "host_shutdown"}
)


class SequentialTerminalizationFence(Protocol):
    """Profile currentness and mandatory-fact verifier.

    The concrete coordinator binds this seam to the same storage session as
    the runtime, event, and delegation stores.  It revalidates immutable
    binding/artifact/grant/output-destination currentness, exact per-Move facts
    and relations, and absence of a prepared/approved computer operation.
    Completed computer Moves additionally require exact T1/T2 operation
    provenance and a released common physical-resource reservation.
    """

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
    ) -> None: ...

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
    ) -> None: ...


class SequentialLifecycleFreezer(Protocol):
    def freeze(self) -> SequentialMoveLifecycleSnapshot: ...


class SequentialTerminalEventReader(EventAppender, Protocol):
    def get_event(self, event_id: str) -> Event | None: ...

    def list_events_by_type(
        self,
        *,
        event_types: tuple[str, ...],
        limit: int | None = None,
        invocation_id: str | None = None,
    ) -> tuple[Event, ...]: ...


@dataclass(frozen=True, slots=True, repr=False)
class SequentialTerminalizationResult:
    state: str
    reason_code: str
    response: Mapping[str, Any] | None = None
    terminal_event_id: str | None = None
    delegation_revision: int | None = None


class SequentialAgentRunTerminalizer:
    """CAS-linearized aggregate terminal writer for one live owner."""

    def __init__(
        self,
        *,
        runtime_store: RuntimeStore | None = None,
        runtime: RuntimeService | None = None,
        events: SequentialTerminalEventReader | None = None,
        delegations: SequentialRunDelegationStore | None = None,
        transactions: RollbackVerifyingTransactionManager | None = None,
        fence: SequentialTerminalizationFence | None = None,
        storage=None,
        fence_for_phase=None,
    ) -> None:
        self._storage, self._fence_for_phase = storage, fence_for_phase
        self._storage_phase = None
        if storage is not None:
            from branespace.app.services.agents.runs.function_tools.execution.persistence import (
                RunStorage,
            )

            if (
                type(storage) is not RunStorage
                or not callable(fence_for_phase)
                or any(
                    item is not None
                    for item in (runtime_store, runtime, events, delegations, transactions, fence)
                )
            ):
                raise TypeError("sequential terminalizer storage composition is incomplete.")
            return
        if fence_for_phase is not None:
            raise TypeError("sequential terminalizer phase factory requires its logical owner.")
        self._runtime_store = runtime_store
        self._runtime = runtime
        self._events = events
        self._delegations = delegations
        self._transactions = transactions
        self._fence = fence
        required = (
            getattr(runtime_store, "get_job", None),
            getattr(runtime_store, "get_run", None),
            getattr(runtime_store, "list_moves_for_run", None),
            getattr(events, "append", None),
            getattr(events, "get_event", None),
            getattr(events, "list_events_by_type", None),
            getattr(delegations, "get", None),
            getattr(delegations, "compare_and_set", None),
            getattr(fence, "require_terminalizable_in_current_transaction", None),
            getattr(fence, "require_terminal_readback", None),
        )
        if type(runtime) is not RuntimeService or not all(callable(item) for item in required):
            raise TypeError("sequential terminalizer collaborators are incomplete.")

    @contextmanager
    def _transaction(self, operation):
        if self._storage is None:
            with runtime_currentness_transaction(self._transactions) as scope:
                yield self, scope
            return
        phase = bound = None
        try:
            owner = (
                self._storage.terminal_commit_writer()
                if operation == "run_terminal_commit"
                else self._storage.write(operation)
            )
            with owner as phase:
                session = phase.session
                bound = SequentialAgentRunTerminalizer(
                    runtime_store=session.runtime,
                    runtime=RuntimeService(
                        runtime=session.runtime, events=session.events, transactions=session
                    ),
                    events=session.events,
                    delegations=session.sequential_delegations,
                    transactions=session,
                    fence=self._fence_for_phase(phase),
                )
                bound._storage_phase = phase
                yield bound, phase.scope
        except BaseException:
            # A phase-bound fence may reject before this context has yielded.
            # Its caller has no scope yet, so retain the same rollback proof
            # requirement here instead of misclassifying uncertainty as refusal.
            if phase is not None and bound is None:
                phase.require_rolled_back()
            raise

    def _require_rolled_back(self, scope):
        if self._storage_phase is not None:
            self._storage_phase.require_rolled_back()
        else:
            self._transactions.require_rolled_back(scope)

    def terminalize_success(
        self,
        *,
        job_id: str,
        run_id: str,
        delegation_id: str,
        expected_delegation_revision: int | None,
        lifecycle_owner: SequentialLifecycleFreezer,
        worker: SequentialWorkerTerminationEvidence,
        provider_result: AgentRunProviderResult,
        recorded_at: str,
    ) -> SequentialTerminalizationResult:
        if type(provider_result) is not AgentRunProviderResult:
            return _unavailable("agent_result_invalid")
        if type(worker) is not SequentialWorkerTerminationEvidence or not worker.success_proven:
            return _outcome_unknown()
        snapshot = _freeze_lifecycle(lifecycle_owner)
        if snapshot is None or snapshot.outcome_unknown:
            return _outcome_unknown()
        try:
            _require_success_snapshot(snapshot)
        except _SequentialTerminalStructuralInvalid:
            return _unavailable("worker_protocol_invalid")
        response = _response_payload(
            job_id=job_id,
            run_id=run_id,
            snapshot=snapshot,
            provider_result=provider_result,
        )
        return self._commit_terminal(
            job_id=job_id,
            run_id=run_id,
            delegation_id=delegation_id,
            expected_delegation_revision=expected_delegation_revision,
            snapshot=snapshot,
            worker=worker,
            terminal_kind="completed",
            reason_code="provider handler returned a JSON object.",
            recorded_at=recorded_at,
            response=response,
        )

    def terminalize_failure(
        self,
        *,
        job_id: str,
        run_id: str,
        delegation_id: str,
        expected_delegation_revision: int | None,
        lifecycle_owner: SequentialLifecycleFreezer,
        worker: SequentialWorkerTerminationEvidence,
        reason_code: str,
        recorded_at: str,
    ) -> SequentialTerminalizationResult:
        if reason_code not in SEQUENTIAL_FAILURE_REASONS:
            return _unavailable("terminal_reason_invalid")
        if (
            type(worker) is not SequentialWorkerTerminationEvidence
            or not worker.known_termination_proven
        ):
            return _outcome_unknown()
        snapshot = _freeze_lifecycle(lifecycle_owner)
        if snapshot is None or snapshot.outcome_unknown:
            return _outcome_unknown()
        try:
            _require_known_terminal_snapshot(snapshot, cancellation=False)
        except _SequentialTerminalStructuralInvalid:
            return _unavailable("structural_invalid")
        return self._commit_terminal(
            job_id=job_id,
            run_id=run_id,
            delegation_id=delegation_id,
            expected_delegation_revision=expected_delegation_revision,
            snapshot=snapshot,
            worker=worker,
            terminal_kind="failed",
            reason_code=reason_code,
            recorded_at=recorded_at,
            response=None,
        )

    def terminalize_cancellation(
        self,
        *,
        job_id: str,
        run_id: str,
        delegation_id: str,
        expected_delegation_revision: int,
        lifecycle_owner: SequentialLifecycleFreezer,
        worker: SequentialWorkerTerminationEvidence,
        reason_code: str,
        recorded_at: str,
    ) -> SequentialTerminalizationResult:
        if reason_code not in SEQUENTIAL_CANCELLATION_REASONS:
            return _unavailable("terminal_reason_invalid")
        if (
            type(worker) is not SequentialWorkerTerminationEvidence
            or not worker.known_termination_proven
        ):
            return _outcome_unknown()
        snapshot = _freeze_lifecycle(lifecycle_owner)
        if snapshot is None or snapshot.outcome_unknown:
            return _outcome_unknown()
        try:
            _require_known_terminal_snapshot(snapshot, cancellation=True)
        except _SequentialTerminalStructuralInvalid:
            return _unavailable("structural_invalid")
        return self._commit_terminal(
            job_id=job_id,
            run_id=run_id,
            delegation_id=delegation_id,
            expected_delegation_revision=expected_delegation_revision,
            snapshot=snapshot,
            worker=worker,
            terminal_kind="cancelled",
            reason_code=reason_code,
            recorded_at=recorded_at,
            response=None,
        )

    def _commit_terminal(
        self,
        *,
        job_id: str,
        run_id: str,
        delegation_id: str,
        expected_delegation_revision: int | None,
        snapshot: SequentialMoveLifecycleSnapshot,
        worker: SequentialWorkerTerminationEvidence,
        terminal_kind: str,
        reason_code: str,
        recorded_at: str,
        response: Mapping[str, Any] | None,
    ) -> SequentialTerminalizationResult:
        bound = None
        scope: TransactionScope | None = None
        terminal_event: Event | None = None
        closed: SequentialRunDelegation | None = None
        terminal_job: Job | None = None
        terminal_run: Run | None = None
        try:
            with self._transaction("run_terminal_commit") as (bound, active_scope):
                scope = active_scope
                manager = (bound._transactions if bound._storage_phase is None
                           else bound._storage_phase.session.transactions)
                checkpoint = manager.phase_checkpoint(scope)
                job, run, delegation, moves, metadata = bound._require_running_root(
                    job_id=job_id,
                    run_id=run_id,
                    delegation_id=delegation_id,
                    expected_delegation_revision=expected_delegation_revision,
                    snapshot=snapshot,
                    terminal_kind=terminal_kind,
                )
                worker.require_affinity(
                    job=job,
                    run=run,
                    metadata=metadata,
                    terminal_kind=terminal_kind,
                    reason_code=reason_code,
                )
                bound._fence.require_terminalizable_in_current_transaction(
                    scope=active_scope,
                    job=job,
                    run=run,
                    delegation=delegation,
                    moves=moves,
                    lifecycle=snapshot,
                    terminal_kind=terminal_kind,
                    reason_code=reason_code,
                )
                _require_no_prior_outer_terminal(bound._events, metadata["invocation_id"])
                if terminal_kind == "completed":
                    event_fields = dict(
                        event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                        actor_id=metadata["initiator"]["actor_id"],
                        source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
                        payload=_success_trace_payload(metadata),
                    )
                    terminal_reason = SequentialRunDelegationTerminalReason.RUN_COMPLETED
                    run_state = RunState.COMPLETED
                    job_state = JobState.COMPLETED
                else:
                    event_fields = dict(
                        event_type=(
                            SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE
                            if terminal_kind == "failed"
                            else SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE
                        ),
                        actor_id=metadata["agent_provider_plugin_id"],
                        source=SEQUENTIAL_RUNTIME_EVENT_SOURCE,
                        payload=_closure_payload(
                            metadata=metadata,
                            job_id=job.id,
                            run_id=run.id,
                            delegation=delegation,
                            snapshot=snapshot,
                            terminal_kind=terminal_kind,
                            reason_code=reason_code,
                            recorded_at=recorded_at,
                        ),
                    )
                    terminal_reason = (
                        SequentialRunDelegationTerminalReason.RUN_FAILED
                        if terminal_kind == "failed"
                        else SequentialRunDelegationTerminalReason.RUN_CANCELLED
                    )
                    run_state = RunState.FAILED if terminal_kind == "failed" else RunState.CANCELLED
                    job_state = JobState.FAILED if terminal_kind == "failed" else JobState.CANCELLED
                closed = close_sequential_run_delegation(
                    delegation,
                    terminal_reason=terminal_reason,
                    transitioned_at=recorded_at,
                )
                manager.require_phase_unchanged(scope, checkpoint)
                terminal_event, closed, terminal_run, terminal_job = bound._persist_terminal(
                    scope=active_scope, job=job, run=run, delegation=delegation, closed=closed,
                    run_state=run_state, job_state=job_state, event_fields=event_fields,
                    run_actor=metadata["agent_provider_plugin_id"],
                    job_actor=metadata["initiator"]["actor_id"],
                )
                checkpoint = manager.phase_checkpoint(scope)
                if bound._storage_phase is None:
                    moves = bound._runtime_store.list_moves_for_run(run_id)
                    if (
                        bound._runtime_store.get_job(job_id) != terminal_job
                        or bound._runtime_store.get_run(run_id) != terminal_run
                        or bound._delegations.get(delegation_id) != closed
                        or bound._events.get_event(terminal_event.id) != terminal_event
                    ):
                        raise _SequentialTerminalStructuralInvalid
                _require_moves_equal_snapshot(moves, snapshot)
                bound._fence.require_terminal_readback(
                    scope=scope, job=terminal_job, run=terminal_run, delegation=closed,
                    moves=moves, lifecycle=snapshot, terminal_kind=terminal_kind,
                    reason_code=reason_code, terminal_event=terminal_event,
                )
                manager.require_phase_unchanged(scope, checkpoint)
        except (
            TransactionOutcomeUnknownError, TransactionCommittedCleanupError, SequentialTerminalCurrentnessUnavailable,
        ):
            return _outcome_unknown()
        except SequentialTerminalCancellationRequested:
            try:
                bound._require_rolled_back(scope)
            except Exception:
                return _outcome_unknown()
            return _unavailable("cancellation_requested")
        except SequentialRunDelegationCompareAndSetError:
            return self._classify_cas_loss(
                job_id=job_id,
                run_id=run_id,
                delegation_id=delegation_id,
            )
        except (_SequentialTerminalStructuralInvalid, SequentialRunTerminalFactsInvalid):
            return _unavailable("structural_invalid")
        except Exception:
            if scope is None or bound is None:
                return _unavailable()
            try:
                bound._require_rolled_back(scope)
            except Exception:
                return _outcome_unknown()
            return _unavailable()
        if any(value is None for value in (terminal_event, closed, terminal_job, terminal_run)):
            return _outcome_unknown()
        return SequentialTerminalizationResult(
            state=("succeeded" if terminal_kind == "completed" else terminal_kind),
            reason_code=reason_code,
            response=response,
            terminal_event_id=terminal_event.id,
            delegation_revision=closed.revision,
        )

    def _persist_terminal(self, *, scope, job, run, delegation, closed, run_state,
                          job_state, event_fields, run_actor, job_actor):
        phase = self._storage_phase
        if phase is not None:
            phase.owner.require_phase(phase, scope=scope)
            command = SequentialRunTerminalCommand(phase.owner.history, job, run, delegation,
                closed, run_state, job_state, event_fields["event_type"], event_fields["actor_id"],
                event_fields["source"], event_fields["payload"], run_actor, job_actor)
            result = phase.session.apply_sequential_terminal(command, scope=scope)
            if type(result) is not SequentialRunTerminalResult or result.command is not command:
                raise TransactionOutcomeUnknownError("Fixed terminal result differs from its command.")
            return result.event, result.delegation, result.run, result.job
        event = self._events.append(**event_fields)
        closed = self._delegations.compare_and_set(scope=scope,
            expected_revision=delegation.revision, expected_state=delegation.state,
            replacement=closed)
        run = self._runtime.transition_run_in_current_transaction(
            scope=scope, run_id=run.id, state=run_state, actor_id=run_actor)
        job = self._runtime.transition_job_in_current_transaction(
            scope=scope, job_id=job.id, state=job_state, actor_id=job_actor)
        return event, closed, run, job

    def _require_running_root(
        self,
        *,
        job_id: str,
        run_id: str,
        delegation_id: str,
        expected_delegation_revision: int | None,
        snapshot: SequentialMoveLifecycleSnapshot,
        terminal_kind: str,
    ) -> tuple[Job, Run, SequentialRunDelegation, tuple[Move, ...], Mapping[str, Any]]:
        if (expected_delegation_revision is not None
                and (type(expected_delegation_revision) is not int or expected_delegation_revision < 1)
                or terminal_kind == "cancelled" and expected_delegation_revision is None):
            raise _SequentialTerminalStructuralInvalid
        if self._storage_phase is None:
            job = self._runtime_store.get_job(job_id)
            run = self._runtime_store.get_run(run_id)
            delegation = self._delegations.get(delegation_id)
            moves = self._runtime_store.list_moves_for_run(run_id)
        else:
            phase = self._storage_phase
            phase.require(scope=phase.scope)
            facts = phase.session.prepare_sequential_terminal(
                job_id=job_id, run_id=run_id, delegation_id=delegation_id,
                expected_move_count=len(snapshot.records), scope=phase.scope,
            )
            if type(facts) is not SequentialRunTerminalFacts or facts.history != phase.owner.history:
                raise _SequentialTerminalStructuralInvalid
            job, run, delegation, moves = facts.job, facts.run, facts.delegation, facts.moves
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
            or delegation.delegation_id != delegation_id
            or expected_delegation_revision is not None and delegation.revision != expected_delegation_revision
            or delegation.active_operation_id is not None
        ):
            raise _SequentialTerminalStructuralInvalid
        if terminal_kind == "cancelled":
            if delegation.state is not SequentialRunDelegationState.REVOKED:
                raise _SequentialTerminalStructuralInvalid
        elif delegation.state not in {
            SequentialRunDelegationState.ACTIVE,
            SequentialRunDelegationState.EXHAUSTED,
            SequentialRunDelegationState.EXPIRED,
        }:
            raise _SequentialTerminalStructuralInvalid
        metadata = validate_sequential_agent_run_job_metadata(job.payload)
        if (
            metadata["delegation_id"] != delegation_id
            or metadata["delegation_scope_digest"] != delegation.delegation_scope_digest
            or metadata["invocation_id"] != delegation.scope.invocation_id
            or metadata["binding_digest"] != delegation.scope.payload["agent_binding_digest"]
            or metadata["plan_commitment"] != delegation.scope.payload["plan_commitment"]
        ):
            raise _SequentialTerminalStructuralInvalid
        _require_moves_equal_snapshot(moves, snapshot)
        move_types = _SEQUENTIAL_MOVE_TYPES
        if metadata["execution_profile"] in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES:
            move_types = move_types | {TOOL_INVOCATION_MOVE_TYPE}
        if metadata["execution_profile"] in {
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
            INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
            UNIFIED_FUNCTION_TOOLS_PROFILE,
        }:
            move_types = move_types | {COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE}
        if any(move.move_type not in move_types for move in moves):
            raise _SequentialTerminalStructuralInvalid
        return job, run, delegation, moves, metadata

    def _classify_cas_loss(
        self,
        *,
        job_id: str,
        run_id: str,
        delegation_id: str,
    ) -> SequentialTerminalizationResult:
        try:
            with self._transaction("run_terminal_cas_readback") as (bound, _scope):
                job = bound._runtime_store.get_job(job_id)
                run = bound._runtime_store.get_run(run_id)
                delegation = bound._delegations.get(delegation_id)
        except Exception:
            return _outcome_unknown()
        if not all(
            (type(job) is Job, type(run) is Run, type(delegation) is SequentialRunDelegation)
        ):
            return _unavailable("structural_invalid")
        assert job is not None and run is not None and delegation is not None
        if (
            delegation.state is SequentialRunDelegationState.CLOSED
            and job.state in {JobState.COMPLETED, JobState.FAILED, JobState.CANCELLED}
            and run.state.value == job.state.value
        ):
            return _unavailable("already_terminal")
        if delegation.state is SequentialRunDelegationState.REVOKED:
            return _unavailable("cancellation_in_progress")
        if delegation.state is SequentialRunDelegationState.QUARANTINED:
            return _outcome_unknown()
        return _unavailable("delegation_revision_changed")


_SEQUENTIAL_MOVE_TYPES = frozenset(
    {
        SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE,
        SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
        SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE,
        SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
        SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
    }
)


class _SequentialTerminalStructuralInvalid(RuntimeError):
    pass


def _freeze_lifecycle(
    owner: SequentialLifecycleFreezer,
) -> SequentialMoveLifecycleSnapshot | None:
    freeze = getattr(owner, "freeze", None)
    if not callable(freeze):
        return None
    try:
        snapshot = freeze()
    except Exception:
        return None
    return snapshot if type(snapshot) is SequentialMoveLifecycleSnapshot else None


def _require_success_snapshot(snapshot: SequentialMoveLifecycleSnapshot) -> None:
    _require_known_terminal_snapshot(snapshot, cancellation=False)
    if snapshot.poisoned or snapshot.cancellation_revoked or snapshot.failed_tail is not None:
        raise _SequentialTerminalStructuralInvalid


def _require_known_terminal_snapshot(
    snapshot: SequentialMoveLifecycleSnapshot,
    *,
    cancellation: bool,
) -> None:
    records = snapshot.records
    unrecorded_attempt_count = snapshot.callback_attempt_count - len(records)
    if (
        snapshot.outcome_unknown
        or unrecorded_attempt_count not in {0, 1}
        or (
            unrecorded_attempt_count == 1
            and (not snapshot.poisoned or snapshot.callback_return_count != len(records))
        )
        or snapshot.callback_return_count > snapshot.callback_attempt_count
        or bool(snapshot.cancellation_revoked) is not cancellation
    ):
        raise _SequentialTerminalStructuralInvalid
    failed_indexes = [
        index for index, record in enumerate(records) if record.move.state is MoveState.FAILED
    ]
    if (
        len(failed_indexes) > 1
        or (failed_indexes and failed_indexes[0] != len(records) - 1)
        or (unrecorded_attempt_count and failed_indexes)
    ):
        raise _SequentialTerminalStructuralInvalid
    for sequence, record in enumerate(records, start=1):
        if (
            record.callback_ordinal != sequence
            or record.move.sequence != sequence
            or record.move.state not in {MoveState.COMPLETED, MoveState.FAILED}
            or record.terminal is None
            or (
                record.role
                in {
                    SequentialMoveRole.COMPUTER_EXECUTION,
                    SequentialMoveRole.COMPUTER_ARTIFACT_ACQUISITION,
                }
                and record.move.state is not MoveState.COMPLETED
            )
            or (record.move.state is MoveState.COMPLETED and record.terminal.relation_id is None)
            or (record.move.state is MoveState.FAILED and record.terminal.relation_id is not None)
        ):
            raise _SequentialTerminalStructuralInvalid
    if unrecorded_attempt_count:
        # A callback can fail safely before T1 after admission has incremented
        # its process-local attempt ordinal.  It has no Move or effect, every
        # prior callback returned, and the poisoned owner cannot retry.
        valid_return_counts = {len(records)}
    elif failed_indexes:
        valid_return_counts = {len(records) - 1, len(records)}
    else:
        valid_return_counts = {len(records)}
        if (
            records
            and records[-1].move.state is MoveState.COMPLETED
            and (snapshot.poisoned or snapshot.cancellation_revoked)
        ):
            valid_return_counts.add(len(records) - 1)
    if snapshot.callback_return_count not in valid_return_counts:
        raise _SequentialTerminalStructuralInvalid


def _require_moves_equal_snapshot(
    moves: tuple[Move, ...],
    snapshot: SequentialMoveLifecycleSnapshot,
) -> None:
    if len(moves) != len(snapshot.records):
        raise _SequentialTerminalStructuralInvalid
    for expected_sequence, (move, record) in enumerate(
        zip(moves, snapshot.records, strict=True),
        start=1,
    ):
        if move != record.move or move.sequence != expected_sequence:
            raise _SequentialTerminalStructuralInvalid


def _response_payload(
    *,
    job_id: str,
    run_id: str,
    snapshot: SequentialMoveLifecycleSnapshot,
    provider_result: AgentRunProviderResult,
) -> Mapping[str, Any]:
    final_move_id = None if not snapshot.records else snapshot.records[-1].move.id
    return AgentRunSequentialResponse(
        {
            "schema_id": SEQUENTIAL_RESPONSE_SCHEMA_ID,
            "schema_version": 1,
            "job_id": job_id,
            "run_id": run_id,
            "move_count": len(snapshot.records),
            "final_move_id": final_move_id,
            "output": provider_result.payload["output"],
        }
    ).payload


def _success_trace_payload(metadata: Mapping[str, Any]) -> Mapping[str, Any]:
    initiator = metadata["initiator"]
    return capability_invocation_trace_payload_with_agent_run_initiator(
        invocation_id=metadata["invocation_id"],
        command_name=AGENT_RUN_INVOKE_COMMAND,
        command_origin=initiator["command_origin"],
        initiator=initiator,
        capability_name=AGENT_RUN_CAPABILITY_NAME,
        requested_provider_id=metadata["agent_provider_id"],
        selected_provider_id=metadata["agent_provider_id"],
        selected_provider_plugin_id=metadata["agent_provider_plugin_id"],
        selected_capability_name=AGENT_RUN_CAPABILITY_NAME,
        selected_risk_class="high",
        invocation_state="succeeded",
        invocation_reason=CAPABILITY_INVOCATION_SUCCEEDED_REASON,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )


def _closure_payload(
    *,
    metadata: Mapping[str, Any],
    job_id: str,
    run_id: str,
    delegation: SequentialRunDelegation,
    snapshot: SequentialMoveLifecycleSnapshot,
    terminal_kind: str,
    reason_code: str,
    recorded_at: str,
) -> Mapping[str, Any]:
    failed = snapshot.failed_tail
    failed_record = None
    if failed is not None:
        failed_record = next(record for record in snapshot.records if record.move == failed)
    terminal_ids = () if failed_record is None else failed_record.terminal.terminal_event_ids
    tail_type = None if failed is None else failed.move_type
    if tail_type not in {
        None,
        SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE,
        SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
        SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
        SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
    }:
        raise _SequentialTerminalStructuralInvalid
    native_tool_tail = tail_type in {
        SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
        SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
    }
    return AgentRunSequentialTerminalClosure(
        {
            "schema_id": SEQUENTIAL_TERMINAL_CLOSURE_SCHEMA_ID,
            "schema_version": 1,
            "terminal_kind": terminal_kind,
            "invocation_id": metadata["invocation_id"],
            "job_id": job_id,
            "run_id": run_id,
            "initiator": metadata["initiator"],
            "agent_provider_id": metadata["agent_provider_id"],
            "agent_provider_plugin_id": metadata["agent_provider_plugin_id"],
            "execution_profile": metadata["execution_profile"],
            "binding_digest": metadata["binding_digest"],
            "authority_scope_digest": metadata["authority_scope_digest"],
            "delegation_id": delegation.delegation_id,
            "delegation_scope_digest": delegation.delegation_scope_digest,
            "delegation_revision_before_close": delegation.revision,
            "completed_prefix_count": snapshot.completed_move_count,
            "tail_move_id": None if failed is None else failed.id,
            "tail_move_sequence": None if failed is None else failed.sequence,
            "tail_move_type": tail_type,
            "tail_intent_event_id": (
                None if failed_record is None else failed_record.intent.intent_event_id
            ),
            "tail_terminal_event_id": (
                None if native_tool_tail or not terminal_ids else terminal_ids[0]
            ),
            "tail_trace_event_id": (
                terminal_ids[0]
                if native_tool_tail and terminal_ids
                else (terminal_ids[1] if len(terminal_ids) > 1 else None)
            ),
            "tail_relation_id": None,
            "reason_code": reason_code,
            "worker_termination_proven": True,
            "outer_trace_recorded": False,
            "payload_persisted": False,
            "response_data_persisted": False,
            "recorded_at": recorded_at,
        }
    ).payload


def _require_no_prior_outer_terminal(
    events: SequentialTerminalEventReader,
    invocation_id: str,
) -> None:
    candidates = events.list_events_by_type(
        event_types=(
            CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE,
            SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE,
        ),
        invocation_id=invocation_id,
        limit=1,
    )
    if candidates:
        raise _SequentialTerminalStructuralInvalid


def _unavailable(
    reason_code: str = SEQUENTIAL_TERMINALIZATION_UNAVAILABLE_REASON,
) -> SequentialTerminalizationResult:
    return SequentialTerminalizationResult(state="unavailable", reason_code=reason_code)


def _outcome_unknown() -> SequentialTerminalizationResult:
    return SequentialTerminalizationResult(
        state="outcome_unknown",
        reason_code=SEQUENTIAL_TERMINALIZATION_OUTCOME_UNKNOWN_REASON,
    )
