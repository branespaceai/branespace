"""Proof-bearing cleanup custody for selected-v2 production execution."""

from __future__ import annotations

from dataclasses import dataclass
from typing import NoReturn

from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerBootstrapSession,
    _require_agent_run_sequential_worker_termination_evidence,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    SequentialRunComputerResourcePreparation,
)
from branespace.app.services.agents.runs.sequential.construction.initial.memory_owner import (
    SequentialResponseConstructionBoundMemoryRunCustody,
)
from branespace.app.services.agents.runs.sequential.construction.memory.runtime_transfer import (
    _SequentialResponseConstructionBoundMemoryRuntimeTransfer,
)
from branespace.app.services.agents.runs.sequential.construction.memory.transfer_token import (
    _mint_sequential_response_construction_memory_execution_transfer_token,
    _SequentialResponseConstructionMemoryExecutionTransferToken,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
    _SequentialAgentRunExecutionCustody,
    _SequentialPreparedExecution,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agents.runs.sequential.memory.execution.callback_adr121 import (
    SequentialADR121MemoryRecallOwner,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation_adapter import (
    SequentialADR121MemoryObserveOwner,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.currentness import (
    SequentialADR121MemoryPairCurrentness,
)
from branespace.data_layer.sqlite.extensions.plugins.active_generation_fences import (
    SQLiteMemoryActiveGenerationFenceCustody,
)

from .thread_guard import (
    _open_sequential_response_construction_production_lock,
    _open_sequential_response_construction_production_thread_guard,
)

_CLEANUP_GUARD = object()
_PREPARED_GUARD = object()
_CLEANUP_UNAVAILABLE = "selected v2 production cleanup custody is unavailable."


class _SequentialResponseConstructionProductionCleanupCustody:
    """Retryable exact authority remaining after a selected-v2 launch attempt."""

    __slots__ = (
        "_computer",
        "_computer_cleanup",
        "_lock",
        "_memory_currentness",
        "_memory_generation_fence",
        "_memory_observe",
        "_memory_recall",
        "_memory_run",
        "_memory_runtime",
        "_resource_quarantined",
        "_state",
        "_thread_guard",
        "_transfer_seal",
        "_worker",
    )
    __hash__ = None

    def __init__(
        self,
        *,
        _guard: object,
        computer: SequentialRunComputerResourcePreparation | None,
        worker: AgentRunSequentialWorkerBootstrapSession | None,
        memory_run: SequentialResponseConstructionBoundMemoryRunCustody | None,
        memory_runtime: _SequentialResponseConstructionBoundMemoryRuntimeTransfer | None,
        memory_currentness: SequentialADR121MemoryPairCurrentness | None,
        memory_generation_fence: SQLiteMemoryActiveGenerationFenceCustody | None,
        memory_recall: SequentialADR121MemoryRecallOwner | None,
        memory_observe: SequentialADR121MemoryObserveOwner | None,
        computer_cleanup: str,
    ) -> None:
        memory_execution = (
            memory_currentness is not None
            or memory_recall is not None
            or memory_observe is not None
        )
        valid_execution = not memory_execution or (
            type(memory_currentness) is SequentialADR121MemoryPairCurrentness
            and type(memory_recall) is SequentialADR121MemoryRecallOwner
            and type(memory_observe) is SequentialADR121MemoryObserveOwner
        )
        memory_kinds = sum(
            (
                memory_run is not None,
                memory_runtime is not None,
                memory_execution,
            )
        )
        if (
            _guard is not _CLEANUP_GUARD
            or (
                computer is not None
                and type(computer) is not SequentialRunComputerResourcePreparation
            )
            or (worker is not None and type(worker) is not AgentRunSequentialWorkerBootstrapSession)
            or (
                memory_run is not None
                and type(memory_run) is not SequentialResponseConstructionBoundMemoryRunCustody
            )
            or (
                memory_runtime is not None
                and type(memory_runtime)
                is not _SequentialResponseConstructionBoundMemoryRuntimeTransfer
            )
            or not valid_execution
            or (
                memory_generation_fence is not None
                and type(memory_generation_fence) is not SQLiteMemoryActiveGenerationFenceCustody
            )
            or (memory_generation_fence is not None and not memory_execution)
            or memory_kinds > 1
            or not any(
                (
                    computer,
                    worker,
                    memory_run,
                    memory_runtime,
                    memory_execution,
                    memory_generation_fence,
                )
            )
            or computer_cleanup not in {"revoke", "quarantine"}
        ):
            del _guard, computer, worker, memory_run, memory_runtime
            del memory_currentness, memory_generation_fence, memory_recall, memory_observe
            raise TypeError(_CLEANUP_UNAVAILABLE) from None
        self._computer = computer
        self._computer_cleanup = computer_cleanup
        self._resource_quarantined = computer_cleanup == "quarantine"
        self._worker = worker
        self._memory_run = memory_run
        self._memory_runtime = memory_runtime
        self._memory_currentness = memory_currentness
        self._memory_generation_fence = memory_generation_fence
        self._memory_recall = memory_recall
        self._memory_observe = memory_observe
        self._thread_guard = _open_sequential_response_construction_production_thread_guard()
        self._lock = _open_sequential_response_construction_production_lock(
            thread_guard=self._thread_guard,
            reentrant=True,
        )
        self._state = "cleanup_pending"
        self._transfer_seal = object()

    def _retry_cleanup(self) -> None:
        if _cleanup_attempt(self):
            del self
            raise RuntimeError(_CLEANUP_UNAVAILABLE) from None

    def _requires_process_local_quarantine(self) -> bool:
        self._require_thread()
        with self._lock:
            self._require_thread()
            return self._resource_quarantined

    def _require_thread(self) -> None:
        self._thread_guard.require_current()

    def __copy__(self) -> NoReturn:
        del self
        raise TypeError(_CLEANUP_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        del self, _memo
        raise TypeError(_CLEANUP_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        del self
        raise TypeError(_CLEANUP_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        del self, _protocol
        raise TypeError(_CLEANUP_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 production cleanup custody material=redacted>"


class _SequentialResponseConstructionPreparedExecutionOwner:
    """One exact selected-v2 execution custody awaiting foreground transfer."""

    __slots__ = (
        "_cleanup",
        "_cleanup_transfer",
        "_custody",
        "_lock",
        "_memory_generation_fence",
        "_memory_generation_fence_release",
        "_memory_transfer_token",
        "_state",
        "_thread_guard",
    )
    __hash__ = None

    def __init__(
        self,
        *,
        _guard: object,
        custody: _SequentialAgentRunExecutionCustody,
    ) -> None:
        if (
            _guard is not _PREPARED_GUARD
            or type(custody) is not _SequentialAgentRunExecutionCustody
        ):
            del _guard, custody
            raise TypeError(_CLEANUP_UNAVAILABLE) from None
        self._custody = custody
        self._cleanup = None
        self._cleanup_transfer = None
        self._memory_generation_fence = None
        self._memory_generation_fence_release = None
        self._memory_transfer_token = (
            _mint_sequential_response_construction_memory_execution_transfer_token()
        )
        self._thread_guard = _open_sequential_response_construction_production_thread_guard()
        self._lock = _open_sequential_response_construction_production_lock(
            thread_guard=self._thread_guard,
            reentrant=True,
        )
        self._state = "ready"

    def _claim_for_foreground_run(self) -> _SequentialAgentRunExecutionCustody:
        from branespace.app.services.agents.runs.sequential.construction.preparation.cleanup import (
            _claim_prepared_execution_for_foreground_run,
        )

        return _claim_prepared_execution_for_foreground_run(self)

    def _settle_before_foreground_run(
        self,
    ) -> _SequentialResponseConstructionProductionCleanupCustody:
        from branespace.app.services.agents.runs.sequential.construction.preparation.cleanup import (
            _settle_prepared_before_run_attempt,
        )

        cleanup = _settle_prepared_before_run_attempt(self)
        if type(cleanup) is not _SequentialResponseConstructionProductionCleanupCustody:
            raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
        return cleanup

    def _settle_after_foreground_run(
        self,
        *,
        execution: SequentialAgentRunExecutionResult | None,
        coordinator_failed: bool,
        coordinator_started: bool = True,
    ) -> _SequentialResponseConstructionProductionCleanupCustody | None:
        from branespace.app.services.agents.runs.sequential.construction.preparation.cleanup import (
            _settle_prepared_execution_attempt,
        )

        cleanup = _settle_prepared_execution_attempt(
            self,
            execution=execution,
            coordinator_failed=coordinator_failed,
            coordinator_started=coordinator_started,
        )
        del self, execution
        return cleanup

    def _require_settled_after_foreground_run(self) -> None:
        from branespace.app.services.agents.runs.sequential.construction.preparation.cleanup import (
            _finish_settled_prepared_owner,
        )

        self._require_thread()
        with self._lock:
            state = self._state
            custody = self._custody
            cleanup = self._cleanup
        if state == "settled":
            _finish_settled_prepared_owner(self, custody=custody, cleanup=cleanup)
        with self._lock:
            if self._state != "settled" or self._custody is not None or self._cleanup is not None:
                raise RuntimeError(_CLEANUP_UNAVAILABLE) from None

    def _acknowledge_cleanup_transfer(
        self,
        cleanup: _SequentialResponseConstructionProductionCleanupCustody,
    ) -> None:
        from branespace.app.services.agents.runs.sequential.construction.preparation.cleanup import (
            _acknowledge_execution_cleanup_delegate,
            _claim_execution_cleanup_delegate,
        )

        if type(cleanup) is not _SequentialResponseConstructionProductionCleanupCustody:
            raise TypeError(_CLEANUP_UNAVAILABLE) from None
        self._require_thread()
        with self._lock:
            self._require_thread()
            if (
                self._state == "cleanup_transferred"
                and cleanup._transfer_seal is self._cleanup_transfer
            ):
                self._custody = None
                self._cleanup = None
                self._memory_generation_fence = None
                self._memory_generation_fence_release = None
                return
            if (
                self._state != "cleanup_ready"
                or cleanup is not self._cleanup
                or self._cleanup_transfer not in (None, cleanup._transfer_seal)
            ):
                raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
            custody = self._custody
            self._cleanup_transfer = cleanup._transfer_seal
        _claim_execution_cleanup_delegate(custody, expected=cleanup)
        _acknowledge_execution_cleanup_delegate(custody, expected=cleanup)
        with self._lock:
            self._require_thread()
            if (
                self._state not in {"cleanup_ready", "cleanup_transferred"}
                or cleanup is not self._cleanup
                or cleanup._transfer_seal is not self._cleanup_transfer
            ):
                raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
            self._state = "cleanup_transferred"
            self._custody = None
            self._cleanup = None
            self._memory_generation_fence = None
            self._memory_generation_fence_release = None

    def _require_thread(self) -> None:
        self._thread_guard.require_current()

    def __copy__(self) -> NoReturn:
        del self
        raise TypeError(_CLEANUP_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        del self, _memo
        raise TypeError(_CLEANUP_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        del self
        raise TypeError(_CLEANUP_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        del self, _protocol
        raise TypeError(_CLEANUP_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 prepared execution owner material=redacted>"


def _open_sequential_response_construction_prepared_execution_owner(
    custody: _SequentialAgentRunExecutionCustody,
) -> _SequentialResponseConstructionPreparedExecutionOwner:
    return _SequentialResponseConstructionPreparedExecutionOwner(
        _guard=_PREPARED_GUARD,
        custody=custody,
    )


def _require_exact_prepared_execution_memory_destination(
    destination: object,
    *,
    runtime: object,
    currentness: object,
    recall_owner: object,
    observe_owner: object,
    recall_revalidate: object,
    generation_fence: object,
    expected_token: object | None = None,
) -> _SequentialResponseConstructionMemoryExecutionTransferToken:
    from branespace.app.services.agents.runs.sequential.construction.preparation.cleanup import (
        _require_exact_prepared_execution_memory_destination_attempt,
    )

    return _require_exact_prepared_execution_memory_destination_attempt(
        destination,
        runtime=runtime,
        currentness=currentness,
        recall_owner=recall_owner,
        observe_owner=observe_owner,
        recall_revalidate=recall_revalidate,
        generation_fence=generation_fence,
        expected_token=expected_token,
    )


@dataclass(frozen=True, slots=True, repr=False)
class _SequentialResponseConstructionPreparedExecutionAdoption:
    owner: _SequentialResponseConstructionPreparedExecutionOwner | None
    cleanup: _SequentialResponseConstructionProductionCleanupCustody | None
    delegate: _SequentialAgentRunExecutionCustody | None

    def __post_init__(self) -> None:
        if (type(self.owner) is _SequentialResponseConstructionPreparedExecutionOwner) == (
            type(self.cleanup) is _SequentialResponseConstructionProductionCleanupCustody
        ):
            raise TypeError(_CLEANUP_UNAVAILABLE)
        if (self.cleanup is None) != (self.delegate is None):
            raise TypeError(_CLEANUP_UNAVAILABLE)

    def _claim_cleanup(
        self,
    ) -> _SequentialResponseConstructionProductionCleanupCustody | None:
        from branespace.app.services.agents.runs.sequential.construction.preparation.cleanup import (
            _claim_execution_cleanup_delegate,
        )

        if self.cleanup is None:
            return None
        claimed = _claim_execution_cleanup_delegate(self.delegate, expected=self.cleanup)
        if claimed is not self.cleanup:
            raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
        return claimed


def _adopt_sequential_response_construction_prepared_execution(
    *,
    custody: _SequentialAgentRunExecutionCustody,
    computer: SequentialRunComputerResourcePreparation,
    worker: AgentRunSequentialWorkerBootstrapSession,
    memory_runtime: _SequentialResponseConstructionBoundMemoryRuntimeTransfer | None,
    destination: _SequentialResponseConstructionPreparedExecutionOwner,
) -> _SequentialResponseConstructionPreparedExecutionAdoption:
    """Join the raw ADR-123 custody, then retire its pre-coordinator aliases."""

    from branespace.app.services.agents.runs.sequential.construction.preparation.cleanup import (
        _install_execution_cleanup_delegate,
        _installed_execution_cleanup_delegate,
        _peek_prepared,
        _peek_unclaimed_prepared,
    )

    released = False
    try:
        if (
            type(destination) is not _SequentialResponseConstructionPreparedExecutionOwner
            or destination._custody is not custody
        ):
            raise RuntimeError
        installed = _installed_execution_cleanup_delegate(custody)
        if type(installed) is _SequentialResponseConstructionProductionCleanupCustody:
            return _SequentialResponseConstructionPreparedExecutionAdoption(
                owner=None,
                cleanup=installed,
                delegate=custody,
            )
        prepared = _peek_unclaimed_prepared(custody)
        if prepared.computer is not computer or prepared.worker is not worker:
            raise RuntimeError
        if memory_runtime is None:
            if any(
                value is not None
                for value in (
                    prepared.memory_currentness,
                    prepared.memory_recall_owner,
                    prepared.memory_recall_revalidate,
                    prepared.memory_observe_owner,
                )
            ):
                raise RuntimeError
        else:
            memory_runtime._release_to_execution_custody(
                currentness=prepared.memory_currentness,  # type: ignore[arg-type]
                recall_owner=prepared.memory_recall_owner,  # type: ignore[arg-type]
                observe_owner=prepared.memory_observe_owner,  # type: ignore[arg-type]
                recall_revalidate=prepared.memory_recall_revalidate,  # type: ignore[arg-type]
                destination=destination,
            )
            released = True
        return _SequentialResponseConstructionPreparedExecutionAdoption(
            owner=destination,
            cleanup=None,
            delegate=None,
        )
    except Exception:
        prepared = _peek_prepared(custody)
        cleanup = _cleanup_from_prepared(
            prepared,
            memory_runtime=None if released else memory_runtime,
            coordinator_started=False,
        )
        _install_execution_cleanup_delegate(
            custody,
            prepared=prepared,
            cleanup=cleanup,
        )
        return _SequentialResponseConstructionPreparedExecutionAdoption(
            owner=None,
            cleanup=cleanup,
            delegate=custody,
        )


def _attempt_sequential_response_construction_launch_cleanup(
    *,
    computer: SequentialRunComputerResourcePreparation | None,
    worker: AgentRunSequentialWorkerBootstrapSession | None,
    memory_run: SequentialResponseConstructionBoundMemoryRunCustody | None,
    memory_runtime: _SequentialResponseConstructionBoundMemoryRuntimeTransfer | None,
) -> _SequentialResponseConstructionProductionCleanupCustody | None:
    if not any((computer, worker, memory_run, memory_runtime)):
        return None
    cleanup = _SequentialResponseConstructionProductionCleanupCustody(
        _guard=_CLEANUP_GUARD,
        computer=computer,
        worker=worker,
        memory_run=memory_run,
        memory_runtime=memory_runtime,
        memory_currentness=None,
        memory_generation_fence=None,
        memory_recall=None,
        memory_observe=None,
        computer_cleanup="revoke",
    )
    try:
        cleanup._retry_cleanup()
    except RuntimeError:
        return cleanup
    return None


def _execution_settled_worker(
    prepared: _SequentialPreparedExecution,
    *,
    execution: object,
) -> bool:
    try:
        if (
            type(execution) is not SequentialAgentRunExecutionResult
            or execution.job_id != prepared.session.job.id
            or execution.run_id != prepared.session.run.id
        ):
            return False
        evidence = prepared.worker.termination_evidence
        if evidence is None:
            return False
        _require_agent_run_sequential_worker_termination_evidence(prepared.worker, evidence)
        return True
    except BaseException:
        return False


def _cleanup_from_prepared(
    prepared: _SequentialPreparedExecution,
    *,
    memory_runtime: _SequentialResponseConstructionBoundMemoryRuntimeTransfer | None,
    coordinator_started: bool,
    memory_generation_fence: SQLiteMemoryActiveGenerationFenceCustody | None = None,
    memory_only: bool = False,
) -> _SequentialResponseConstructionProductionCleanupCustody:
    if type(prepared) is not _SequentialPreparedExecution:
        raise RuntimeError(_CLEANUP_UNAVAILABLE)
    memory_mode = prepared.session.binding.payload["memory_mode"]
    if memory_runtime is not None:
        memory_currentness = memory_recall = memory_observe = None
    elif memory_mode == "disabled":
        if any(
            value is not None
            for value in (
                prepared.memory_currentness,
                prepared.memory_recall_owner,
                prepared.memory_observe_owner,
            )
        ):
            raise RuntimeError(_CLEANUP_UNAVAILABLE)
        if memory_generation_fence is not None:
            raise RuntimeError(_CLEANUP_UNAVAILABLE)
        memory_currentness = memory_recall = memory_observe = None
    else:
        memory_currentness = prepared.memory_currentness
        memory_recall = prepared.memory_recall_owner
        memory_observe = prepared.memory_observe_owner
    return _SequentialResponseConstructionProductionCleanupCustody(
        _guard=_CLEANUP_GUARD,
        computer=None if memory_only else prepared.computer,
        worker=None if memory_only else prepared.worker,
        memory_run=None,
        memory_runtime=memory_runtime,
        memory_currentness=memory_currentness,
        memory_generation_fence=memory_generation_fence,
        memory_recall=memory_recall,
        memory_observe=memory_observe,
        computer_cleanup="quarantine" if coordinator_started else "revoke",
    )


def _cleanup_attempt(owner: object) -> bool:
    try:
        if type(owner) is not _SequentialResponseConstructionProductionCleanupCustody:
            return True
        owner._require_thread()
        with owner._lock:
            owner._require_thread()
            if owner._state == "settled":
                return False
            worker = owner._worker
            memory_run = owner._memory_run
            memory_runtime = owner._memory_runtime
            currentness = owner._memory_currentness
            generation_fence = owner._memory_generation_fence
            recall = owner._memory_recall
            observe = owner._memory_observe
            computer = owner._computer
        if worker is not None:
            try:
                worker._retry_termination_for_response_construction_cleanup()
                evidence = worker.termination_evidence
                _require_agent_run_sequential_worker_termination_evidence(worker, evidence)
            except BaseException:
                pass
            else:
                with owner._lock:
                    if owner._worker is worker:
                        owner._worker = None
        if memory_run is not None:
            try:
                memory_run.revoke_before_runtime_transfer()
            except BaseException:
                pass
            else:
                with owner._lock:
                    if owner._memory_run is memory_run:
                        owner._memory_run = None
        if memory_runtime is not None:
            try:
                memory_runtime._revoke_before_execution_custody()
            except BaseException:
                pass
            else:
                with owner._lock:
                    if owner._memory_runtime is memory_runtime:
                        owner._memory_runtime = None
        _cleanup_execution_memory(owner, currentness=currentness, recall=recall, observe=observe)
        with owner._lock:
            memory_wrappers_retired = owner._memory_recall is None and owner._memory_observe is None
        if generation_fence is not None and memory_wrappers_retired:
            try:
                generation_fence._release_for_sequential_response_construction_cleanup()
            except BaseException:
                pass
            else:
                with owner._lock:
                    if owner._memory_generation_fence is generation_fence:
                        owner._memory_generation_fence = None
        if computer is not None:
            try:
                if owner._computer_cleanup == "quarantine":
                    computer.retain_process_local_quarantine()
                else:
                    computer._revoke_initial_challenge_preparation()
            except BaseException:
                if owner._computer_cleanup != "revoke":
                    pass
                else:
                    try:
                        computer.retain_process_local_quarantine()
                    except BaseException:
                        pass
                    else:
                        with owner._lock:
                            owner._resource_quarantined = True
                            if owner._computer is computer:
                                owner._computer = None
            else:
                with owner._lock:
                    if owner._computer is computer:
                        owner._computer = None
        with owner._lock:
            failed = any(
                value is not None
                for value in (
                    owner._computer,
                    owner._worker,
                    owner._memory_run,
                    owner._memory_runtime,
                    owner._memory_generation_fence,
                    owner._memory_recall,
                    owner._memory_observe,
                )
            )
            if failed:
                owner._state = "cleanup_pending"
                return True
            owner._memory_currentness = None
            owner._state = "settled"
            return False
    except BaseException:
        return True


def _cleanup_execution_memory(
    owner: _SequentialResponseConstructionProductionCleanupCustody,
    *,
    currentness: SequentialADR121MemoryPairCurrentness | None,
    recall: SequentialADR121MemoryRecallOwner | None,
    observe: SequentialADR121MemoryObserveOwner | None,
) -> None:
    if currentness is None:
        return
    if recall is not None:
        try:
            prepared = recall._prepared_owner
            recall._revoke_for_sequential_response_construction_cleanup(
                prepared_owner=prepared,
                pair_currentness=currentness,
            )
        except BaseException:
            pass
        else:
            with owner._lock:
                if owner._memory_recall is recall:
                    owner._memory_recall = None
    if observe is not None:
        try:
            prepared = observe._prepared_owner
            observe._revoke_for_sequential_response_construction_cleanup(
                prepared_owner=prepared,
                pair_currentness=currentness,
            )
        except BaseException:
            pass
        else:
            with owner._lock:
                if owner._memory_observe is observe:
                    owner._memory_observe = None


__all__: tuple[str, ...] = ()
