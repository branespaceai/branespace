"""Revision-CAS cancellation for the ADR-123 sequential agent profile."""

from __future__ import annotations

from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from threading import Lock
from typing import Any, NoReturn, Protocol

from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerBootstrapSession,
    _require_agent_run_sequential_worker_termination_evidence,
)
from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)
from branespace.app.services.agents.runs.sequential.execution.host.session_contracts import (
    SequentialAgentHostCallbacksFreezeProof,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.computer_scope_integrity import (
    job_metadata_matches_immutable_delegation_scope,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.integrity import (
    _mint_known_sequential_worker_termination_proof,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SequentialAgentRunTerminalizer,
    SequentialLifecycleFreezer,
    SequentialTerminalizationResult,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
    revoke_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import Job, JobState, Move, Run, RunState
from branespace.kernel.ports.agents.sequential_run_delegations import (
    SequentialRunDelegationCompareAndSetError,
    SequentialRunDelegationStore,
)
from branespace.kernel.ports.extensions.runtime import RuntimeStore
from branespace.kernel.ports.substrate.transactions import (
    RollbackVerifyingTransactionManager,
    TransactionOutcomeUnknownError,
    TransactionScope,
)

from .cancellation_integrity import (
    SequentialCancellationCurrentnessUnavailable,
)

SEQUENTIAL_CANCELLATION_UNAVAILABLE_REASON = "sequential agent cancellation is unavailable."
SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON = "sequential agent cancellation outcome is unknown."
_REVOCATION_CUSTODY_SEAL = object()


class SequentialCancellationFence(Protocol):
    """Atomic approval invalidation and process-currentness seam."""

    def require_cancellation_current_in_transaction(
        self,
        *,
        scope: TransactionScope,
        job: Job,
        run: Run,
        delegation: SequentialRunDelegation,
        reason_code: str,
    ) -> None: ...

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
    ) -> None: ...


class SequentialCancellationOwner(SequentialLifecycleFreezer, Protocol):
    """Exact live owner; a fresh process cannot implement this protocol."""

    @property
    def host_generation_id(self) -> str: ...

    @property
    def worker_session(self) -> AgentRunSequentialWorkerBootstrapSession: ...

    def cancellation_delivery_window(self) -> AbstractContextManager[None]: ...

    def revoke_callbacks_for_cancellation(
        self,
        *,
        active_computer_operation_id: str | None = None,
    ) -> None: ...

    def terminate_and_reap_worker(
        self,
        *,
        reason_code: str,
    ) -> object: ...

    def cancellation_freeze_proof(self) -> SequentialAgentHostCallbacksFreezeProof | None: ...

    def prior_effect_or_commit_uncertainty_recorded(self) -> bool: ...

    def relevant_effect_outcomes_are_known(self) -> bool: ...


@dataclass(frozen=True, slots=True)
class SequentialCancellationResult:
    state: str
    reason_code: str
    delegation_revision: int | None = None
    terminalization: SequentialTerminalizationResult | None = None
    revocation_custody: SequentialCancellationRevocationCustody | None = field(
        default=None,
        repr=False,
        compare=False,
    )


class SequentialCancellationRevocationCustody:
    """One-use cross-thread handoff from revocation winner to Run owner."""

    __slots__ = (
        "_claimed",
        "_closed_at",
        "_delegation_id",
        "_job_id",
        "_lock",
        "_owner",
        "_reason_code",
        "_revoked_revision",
        "_runtime_evidence",
        "_run_id",
        "_worker_session",
    )

    def __init__(
        self,
        *,
        job_id: str,
        run_id: str,
        delegation_id: str,
        revoked_revision: int,
        owner: SequentialCancellationOwner,
        worker_session: AgentRunSequentialWorkerBootstrapSession,
        runtime_evidence: object,
        reason_code: str,
        closed_at: str,
        _seal: object,
    ) -> None:
        if _seal is not _REVOCATION_CUSTODY_SEAL:
            raise TypeError("cancellation revocation custody requires a CAS winner.")
        self._job_id = job_id
        self._run_id = run_id
        self._delegation_id = delegation_id
        self._revoked_revision = revoked_revision
        self._owner = owner
        self._worker_session = worker_session
        self._runtime_evidence = runtime_evidence
        self._reason_code = reason_code
        self._closed_at = closed_at
        self._lock = Lock()
        self._claimed = False

    def _peek(self) -> tuple[Any, ...] | None:
        with self._lock:
            if self._claimed:
                return None
            return self._parts()

    def _claim(self) -> tuple[Any, ...]:
        with self._lock:
            if self._claimed:
                raise RuntimeError("cancellation revocation custody was already claimed.")
            self._claimed = True
            return self._parts()

    def _parts(self) -> tuple[Any, ...]:
        return (
            self._job_id,
            self._run_id,
            self._delegation_id,
            self._revoked_revision,
            self._owner,
            self._worker_session,
            self._runtime_evidence,
            self._reason_code,
            self._closed_at,
        )

    def __repr__(self) -> str:
        return "<sequential cancellation revocation custody>"

    def __copy__(self) -> NoReturn:
        raise TypeError("cancellation revocation custody is noncopyable.")

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError("cancellation revocation custody is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("cancellation revocation custody is nonserializable.")


class SequentialAgentRunCancellationCoordinator:
    """One-shot cancellation winner; CAS losers never signal a worker/provider."""

    def __init__(
        self,
        *,
        runtime_store: RuntimeStore | None = None,
        delegations: SequentialRunDelegationStore | None = None,
        transactions: RollbackVerifyingTransactionManager | None = None,
        fence: SequentialCancellationFence | None = None,
        storage=None,
        fence_for_phase=None,
        terminalizer: SequentialAgentRunTerminalizer | None,
    ) -> None:
        self._runtime_store = runtime_store
        self._delegations = delegations
        self._transactions = transactions
        self._fence = fence
        self._terminalizer = terminalizer
        self._storage, self._fence_for_phase = storage, fence_for_phase
        required = (
            getattr(runtime_store, "get_job", None),
            getattr(runtime_store, "get_run", None),
            getattr(runtime_store, "list_moves_for_run", None),
            getattr(delegations, "get", None),
            getattr(delegations, "compare_and_set", None),
            getattr(fence, "require_cancellation_current_in_transaction", None),
            getattr(fence, "invalidate_pending_computer_approval_in_transaction", None),
        )
        if storage is not None:
            if (
                any(
                    value is not None for value in (runtime_store, delegations, transactions, fence)
                )
                or not callable(fence_for_phase)
                or not all(
                    callable(getattr(storage, name, None))
                    for name in ("read", "write", "require_phase")
                )
                or terminalizer is not None
                and not callable(getattr(terminalizer, "terminalize_cancellation", None))
            ):
                raise TypeError("sequential cancellation collaborators are incomplete.")
        elif (
            terminalizer is not None
            and not isinstance(terminalizer, SequentialAgentRunTerminalizer)
        ) or not all(callable(item) for item in required):
            raise TypeError("sequential cancellation collaborators are incomplete.")

    def cancel(
        self,
        *,
        job_id: str,
        run_id: str,
        delegation_id: str,
        expected_delegation_revision: int,
        owner: SequentialCancellationOwner,
        reason_code: str,
        revoked_at: str,
        closed_at: str,
    ) -> SequentialCancellationResult:
        begun = self.begin_cancellation(
            job_id=job_id,
            run_id=run_id,
            delegation_id=delegation_id,
            expected_delegation_revision=expected_delegation_revision,
            owner=owner,
            reason_code=reason_code,
            revoked_at=revoked_at,
            closed_at=closed_at,
        )
        if begun.revocation_custody is None:
            return begun
        return self.finish_cancellation(begun.revocation_custody)

    def begin_cancellation(
        self,
        *,
        job_id: str,
        run_id: str,
        delegation_id: str,
        expected_delegation_revision: int,
        owner: SequentialCancellationOwner,
        reason_code: str,
        revoked_at: str,
        closed_at: str,
    ) -> SequentialCancellationResult:
        if reason_code not in {
            "operator_cancelled",
            "outer_authority_revoked",
            "host_shutdown",
        }:
            return _unavailable("terminal_reason_invalid")
        if type(expected_delegation_revision) is not int or expected_delegation_revision < 1:
            return _unavailable("delegation_revision_invalid")
        if not _owner_is_structurally_complete(owner):
            return _outcome_unknown()

        scope: TransactionScope | None = None
        revoked: SequentialRunDelegation | None = None
        worker_session: AgentRunSequentialWorkerBootstrapSession | None = None
        runtime_evidence: object | None = None
        storage_phase = None
        try:
            worker_session = owner.worker_session
            if type(worker_session) is not AgentRunSequentialWorkerBootstrapSession:
                raise _CancellationStructuralInvalid
            window = owner.cancellation_delivery_window()
            if not all(callable(getattr(window, name, None)) for name in ("__enter__", "__exit__")):
                raise _CancellationStructuralInvalid
            # This is the same short linearizer used by the pump's final
            # callback-delivery window.  No provider effect runs under it.
            with plugin_runtime_callback_gate(), window:
                with self._write_storage() as (storage_phase, active_scope):
                    scope = active_scope
                    _, delegations = self._stores(storage_phase)
                    fence = (
                        self._fence
                        if storage_phase is None
                        else self._fence_for_phase(storage_phase)
                    )
                    job, run, delegation, next_callback_ordinal = self._require_cancellable_root(
                        job_id=job_id,
                        run_id=run_id,
                        delegation_id=delegation_id,
                        expected_revision=expected_delegation_revision,
                        owner=owner,
                        storage_phase=storage_phase,
                    )
                    fence.require_cancellation_current_in_transaction(
                        scope=active_scope,
                        job=job,
                        run=run,
                        delegation=delegation,
                        reason_code=reason_code,
                    )
                    fence.invalidate_pending_computer_approval_in_transaction(
                        scope=active_scope,
                        job=job,
                        run=run,
                        delegation=delegation,
                        worker_generation_id=worker_session.worker_generation_id,
                        next_callback_ordinal=next_callback_ordinal,
                        reason="run_cancelled",
                        transitioned_at=revoked_at,
                    )
                    revoked = revoke_sequential_run_delegation(
                        delegation,
                        transitioned_at=revoked_at,
                    )
                    revoked = delegations.compare_and_set(
                        scope=active_scope,
                        expected_revision=expected_delegation_revision,
                        expected_state=delegation.state,
                        replacement=revoked,
                    )
                with self._read_storage("cancellation.readback") as read_phase:
                    _, delegations = self._stores(read_phase)
                    if revoked is None or delegations.get(delegation_id) != revoked:
                        return _outcome_unknown()
                # Only the durable revocation winner reaches process-local calls.
                owner.revoke_callbacks_for_cancellation(
                    active_computer_operation_id=revoked.active_operation_id,
                )
                runtime_evidence = owner.terminate_and_reap_worker(reason_code=reason_code)
                _require_agent_run_sequential_worker_termination_evidence(
                    worker_session,
                    runtime_evidence,
                )
        except TransactionOutcomeUnknownError:
            return _outcome_unknown()
        except SequentialCancellationCurrentnessUnavailable:
            if scope is None:
                return _outcome_unknown()
            try:
                self._require_rolled_back(scope, storage_phase)
            except Exception:
                return _outcome_unknown()
            return _outcome_unknown()
        except SequentialRunDelegationCompareAndSetError:
            return self._classify_without_signal(
                job_id=job_id,
                run_id=run_id,
                delegation_id=delegation_id,
                owner=owner,
            )
        except _CancellationStructuralInvalid:
            return self._classify_without_signal(
                job_id=job_id,
                run_id=run_id,
                delegation_id=delegation_id,
                owner=owner,
            )
        except Exception:
            if scope is None:
                return _unavailable()
            try:
                self._require_rolled_back(scope, storage_phase)
            except Exception:
                return _outcome_unknown()
            return _unavailable()

        if revoked is None or worker_session is None or runtime_evidence is None:
            return _outcome_unknown()
        custody = SequentialCancellationRevocationCustody(
            job_id=job_id,
            run_id=run_id,
            delegation_id=delegation_id,
            revoked_revision=revoked.revision,
            owner=owner,
            worker_session=worker_session,
            runtime_evidence=runtime_evidence,
            reason_code=reason_code,
            closed_at=closed_at,
            _seal=_REVOCATION_CUSTODY_SEAL,
        )
        return SequentialCancellationResult(
            state="revoked",
            reason_code=reason_code,
            delegation_revision=revoked.revision,
            revocation_custody=custody,
        )

    def finish_cancellation(
        self,
        custody: SequentialCancellationRevocationCustody,
    ) -> SequentialCancellationResult:
        if type(custody) is not SequentialCancellationRevocationCustody:
            return _unavailable("revocation_custody_invalid")
        parts = custody._peek()
        if parts is None:
            return _outcome_unknown()
        (
            job_id,
            run_id,
            delegation_id,
            revoked_revision,
            owner,
            worker_session,
            runtime_evidence,
            reason_code,
            closed_at,
        ) = parts
        if self._terminalizer is None:
            # A foreign-thread revocation owner hands this exact custody back
            # to the Run thread, which owns terminal evidence and publication.
            return _continuation_required(custody, revision=revoked_revision)
        try:
            effects_known = owner.relevant_effect_outcomes_are_known()
        except Exception:
            return _continuation_required(custody, revision=revoked_revision)
        if type(effects_known) is not bool:
            return _outcome_unknown(revision=revoked_revision)
        if not effects_known:
            return _continuation_required(custody, revision=revoked_revision)
        try:
            callbacks = owner.cancellation_freeze_proof()
            if callbacks is None:
                return _continuation_required(custody, revision=revoked_revision)
            worker = _mint_known_sequential_worker_termination_proof(
                session=worker_session,
                runtime_evidence=runtime_evidence,
                callbacks=callbacks,
            )
        except Exception:
            return _outcome_unknown(revision=revoked_revision)
        try:
            (
                job_id,
                run_id,
                delegation_id,
                revoked_revision,
                owner,
                claimed_worker_session,
                claimed_runtime_evidence,
                reason_code,
                closed_at,
            ) = custody._claim()
        except Exception:
            return _outcome_unknown()
        try:
            with self._read_storage("cancellation.finish") as storage_phase:
                _, delegations = self._stores(storage_phase)
                delegation = delegations.get(delegation_id)
        except Exception:
            return _outcome_unknown(revision=revoked_revision)
        if type(delegation) is not SequentialRunDelegation:
            return self._classify_without_signal(
                job_id=job_id,
                run_id=run_id,
                delegation_id=delegation_id,
                owner=owner,
            )
        exact_post_revocation_t2 = (
            delegation.state is SequentialRunDelegationState.REVOKED
            and delegation.revision == revoked_revision + 1
            and delegation.active_operation_id is None
        )
        if not (
            delegation.state is SequentialRunDelegationState.REVOKED
            and (delegation.revision == revoked_revision or exact_post_revocation_t2)
        ):
            return self._classify_without_signal(
                job_id=job_id,
                run_id=run_id,
                delegation_id=delegation_id,
                owner=owner,
            )
        terminal_revision = delegation.revision
        terminal_recorded_at = max(closed_at, delegation.state_changed_at)
        if (
            claimed_worker_session is not worker_session
            or claimed_runtime_evidence is not runtime_evidence
            or not worker.known_termination_proven
        ):
            return _outcome_unknown(revision=terminal_revision)

        terminal = self._terminalizer.terminalize_cancellation(
            job_id=job_id,
            run_id=run_id,
            delegation_id=delegation_id,
            expected_delegation_revision=terminal_revision,
            lifecycle_owner=owner,
            worker=worker,
            reason_code=reason_code,
            recorded_at=terminal_recorded_at,
        )
        if terminal.state == "cancelled":
            return SequentialCancellationResult(
                state="cancelled",
                reason_code=reason_code,
                delegation_revision=terminal.delegation_revision,
                terminalization=terminal,
            )
        if terminal.state == "outcome_unknown":
            return _outcome_unknown(revision=terminal_revision, terminalization=terminal)
        return SequentialCancellationResult(
            state="cancellation_in_progress",
            reason_code=terminal.reason_code,
            delegation_revision=terminal_revision,
            terminalization=terminal,
        )

    @contextmanager
    def _read_storage(self, operation):
        if self._storage is None:
            yield None
        else:
            with self._storage.read(operation) as storage_phase:
                yield storage_phase

    @contextmanager
    def _write_storage(self):
        if self._storage is None:
            with runtime_currentness_transaction(self._transactions) as scope:
                yield None, scope
        else:
            with self._storage.write("cancellation.revoke") as storage_phase:
                yield storage_phase, storage_phase.scope

    def _stores(self, storage_phase):
        if self._storage is None:
            if storage_phase is not None:
                raise _CancellationStructuralInvalid
            return self._runtime_store, self._delegations
        self._storage.require_phase(storage_phase)
        session = storage_phase.session
        return session.runtime, session.sequential_delegations

    def _require_rolled_back(self, scope, storage_phase):
        if self._storage is None:
            self._transactions.require_rolled_back(scope)
        elif storage_phase is None:
            raise TransactionOutcomeUnknownError("Cancellation rollback is unproven.")
        else:
            storage_phase.require_rolled_back()

    def _require_cancellable_root(
        self,
        *,
        job_id: str,
        run_id: str,
        delegation_id: str,
        expected_revision: int,
        owner: SequentialCancellationOwner,
        storage_phase=None,
    ) -> tuple[Job, Run, SequentialRunDelegation, int]:
        runtime_store, delegations = self._stores(storage_phase)
        job = runtime_store.get_job(job_id)
        run = runtime_store.get_run(run_id)
        delegation = delegations.get(delegation_id)
        moves = runtime_store.list_moves_for_run(run_id)
        if (
            type(job) is not Job
            or type(run) is not Run
            or type(delegation) is not SequentialRunDelegation
            or job.id != job_id
            or job.job_type != SEQUENTIAL_AGENT_RUN_JOB_TYPE
            or job.state is not JobState.RUNNING
            or run.id != run_id
            or run.job_id != job.id
            or run.state is not RunState.RUNNING
            or delegation.scope.job_id != job.id
            or delegation.scope.run_id != run.id
            or delegation.delegation_id != delegation_id
            or delegation.revision != expected_revision
            or delegation.state
            not in {
                SequentialRunDelegationState.ACTIVE,
                SequentialRunDelegationState.EXHAUSTED,
                SequentialRunDelegationState.EXPIRED,
            }
            or type(moves) is not tuple
            or any(
                type(move) is not Move
                or move.run_id != run_id
                or move.sequence != expected_sequence
                for expected_sequence, move in enumerate(moves, start=1)
            )
        ):
            raise _CancellationStructuralInvalid
        metadata = validate_sequential_agent_run_job_metadata(job.payload)
        if (
            not job_metadata_matches_immutable_delegation_scope(
                metadata=metadata,
                delegation=delegation,
            )
            or metadata["binding"]["host_generation_id"] != owner.host_generation_id
        ):
            raise _CancellationStructuralInvalid
        return job, run, delegation, len(moves) + 1

    def _classify_without_signal(
        self,
        *,
        job_id: str,
        run_id: str,
        delegation_id: str,
        owner: SequentialCancellationOwner,
    ) -> SequentialCancellationResult:
        try:
            with self._read_storage("cancellation.classify") as storage_phase:
                runtime_store, delegations = self._stores(storage_phase)
                job = runtime_store.get_job(job_id)
                run = runtime_store.get_run(run_id)
                delegation = delegations.get(delegation_id)
        except Exception:
            return _unavailable()
        if not all(
            (type(job) is Job, type(run) is Run, type(delegation) is SequentialRunDelegation)
        ):
            return _unavailable("structural_invalid")
        assert job is not None and run is not None and delegation is not None
        if (
            job.id != job_id
            or job.job_type != SEQUENTIAL_AGENT_RUN_JOB_TYPE
            or run.id != run_id
            or run.job_id != job.id
            or delegation.scope.job_id != job.id
            or delegation.scope.run_id != run.id
            or delegation.delegation_id != delegation_id
        ):
            return _unavailable("structural_invalid")
        try:
            metadata = validate_sequential_agent_run_job_metadata(job.payload)
        except Exception:
            return _unavailable("structural_invalid")
        if not job_metadata_matches_immutable_delegation_scope(
            metadata=metadata,
            delegation=delegation,
        ):
            return _unavailable("structural_invalid")
        if _canonical_terminal_root(job=job, run=run, delegation=delegation):
            return SequentialCancellationResult(
                state="already_terminal",
                reason_code="already_terminal",
                delegation_revision=delegation.revision,
            )
        if job.state is not JobState.RUNNING or run.state is not RunState.RUNNING:
            return _unavailable("structural_invalid")
        if delegation.state is SequentialRunDelegationState.QUARANTINED:
            return _outcome_unknown(revision=delegation.revision)
        if delegation.state not in {
            SequentialRunDelegationState.ACTIVE,
            SequentialRunDelegationState.EXHAUSTED,
            SequentialRunDelegationState.EXPIRED,
            SequentialRunDelegationState.REVOKED,
        }:
            return _unavailable("structural_invalid")
        try:
            current_owner = metadata["binding"]["host_generation_id"] == owner.host_generation_id
        except Exception:
            return _unavailable("structural_invalid")
        if not current_owner:
            return _outcome_unknown(revision=delegation.revision)
        try:
            prior_uncertainty = owner.prior_effect_or_commit_uncertainty_recorded()
        except Exception:
            return _outcome_unknown(revision=delegation.revision)
        if type(prior_uncertainty) is not bool or prior_uncertainty:
            return _outcome_unknown(revision=delegation.revision)
        if delegation.state is SequentialRunDelegationState.REVOKED:
            return SequentialCancellationResult(
                state="cancellation_in_progress",
                reason_code="cancellation_in_progress",
                delegation_revision=delegation.revision,
            )
        if delegation.state in {
            SequentialRunDelegationState.ACTIVE,
            SequentialRunDelegationState.EXHAUSTED,
            SequentialRunDelegationState.EXPIRED,
        }:
            return SequentialCancellationResult(
                state="revision_conflict",
                reason_code="delegation_revision_changed",
                delegation_revision=delegation.revision,
            )
        return _unavailable("structural_invalid")


class _CancellationStructuralInvalid(RuntimeError):
    pass


def _owner_is_structurally_complete(owner: object) -> bool:
    try:
        generation = owner.host_generation_id  # type: ignore[attr-defined]
        worker_session = owner.worker_session  # type: ignore[attr-defined]
    except Exception:
        return False
    return (
        isinstance(generation, str)
        and bool(generation)
        and type(worker_session) is AgentRunSequentialWorkerBootstrapSession
        and all(
            callable(getattr(owner, method_name, None))
            for method_name in (
                "freeze",
                "cancellation_delivery_window",
                "revoke_callbacks_for_cancellation",
                "terminate_and_reap_worker",
                "cancellation_freeze_proof",
                "prior_effect_or_commit_uncertainty_recorded",
                "relevant_effect_outcomes_are_known",
            )
        )
    )


def _canonical_terminal_root(
    *,
    job: Job,
    run: Run,
    delegation: SequentialRunDelegation,
) -> bool:
    if delegation.state is not SequentialRunDelegationState.CLOSED:
        return False
    pairs = {
        SequentialRunDelegationTerminalReason.RUN_COMPLETED: (
            JobState.COMPLETED,
            RunState.COMPLETED,
        ),
        SequentialRunDelegationTerminalReason.RUN_FAILED: (JobState.FAILED, RunState.FAILED),
        SequentialRunDelegationTerminalReason.RUN_CANCELLED: (
            JobState.CANCELLED,
            RunState.CANCELLED,
        ),
    }
    states = pairs.get(delegation.terminal_reason)
    return states is not None and (job.state, run.state) == states


def _unavailable(
    reason: str = SEQUENTIAL_CANCELLATION_UNAVAILABLE_REASON,
) -> SequentialCancellationResult:
    return SequentialCancellationResult(state="unavailable", reason_code=reason)


def _outcome_unknown(
    *,
    revision: int | None = None,
    terminalization: SequentialTerminalizationResult | None = None,
) -> SequentialCancellationResult:
    return SequentialCancellationResult(
        state="outcome_unknown",
        reason_code=SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON,
        delegation_revision=revision,
        terminalization=terminalization,
    )


def _continuation_required(
    custody: SequentialCancellationRevocationCustody,
    *,
    revision: int,
) -> SequentialCancellationResult:
    return SequentialCancellationResult(
        state="cancellation_in_progress",
        reason_code="owner_continuation_required",
        delegation_revision=revision,
        revocation_custody=custody,
    )
