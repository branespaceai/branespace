"""Caller-retained launch destination for selected-v2 production execution."""

from __future__ import annotations

from typing import NoReturn

from branespace.app.runtime.agent_run_worker import (
    AgentRunSequentialWorkerBootstrapSession,
    _AgentRunSequentialWorkerResponseConstructionHandoff,
    _open_agent_run_sequential_worker_response_construction_handoff,
)
from branespace.app.services.agent_runs.sequential.computer_resource_profile import (
    SequentialRunComputerResourcePreparation,
)
from branespace.app.services.agent_runs.sequential.coordinator_preparation import (
    _open_sequential_agent_run_execution_response_construction_handoff,
    _SequentialAgentRunExecutionCustody,
    _SequentialAgentRunExecutionResponseConstructionHandoff,
)
from branespace.app.services.agent_runs.sequential.response_construction_initial_memory_owner import (
    SequentialResponseConstructionBoundMemoryRunCustody,
)
from branespace.app.services.agent_runs.sequential.response_construction_memory_runtime_handoff import (
    _open_sequential_response_construction_memory_runtime_handoff,
    _SequentialResponseConstructionMemoryRuntimeHandoff,
)
from branespace.app.services.agent_runs.sequential.response_construction_memory_runtime_transfer import (
    _SequentialResponseConstructionBoundMemoryRuntimeTransfer,
)
from branespace.app.services.agent_runs.sequential.response_construction_production_launch_result import (
    _preparation_result_phase,
    _preparation_result_value,
)
from branespace.app.services.agent_runs.sequential.response_construction_production_launch_validation import (
    _require_exact_consumed_live_source,
    _require_exact_launch_tuple,
)
from branespace.app.services.agent_runs.sequential.response_construction_production_thread_guard import (
    _open_sequential_response_construction_production_lock,
    _open_sequential_response_construction_production_thread_guard,
)
from branespace.app.services.agent_runs.sequential.response_construction_worker_launch_handoff import (
    _SequentialRunResponseConstructionWorkerLaunchComposition,
)
from branespace.app.services.agent_runs.sequential.session_initialization import (
    InitializedSequentialAgentSessionClaim,
)

_LAUNCH_OWNER_GUARD = object()
_LAUNCH_OWNER_UNAVAILABLE = "selected v2 production launch owner is unavailable."


class _SequentialResponseConstructionProductionLaunchOwner:
    """Exact destination that exists before consumed-live authority moves."""

    __slots__ = (
        "_launch",
        "_live",
        "_lock",
        "_computer",
        "_memory",
        "_memory_runtime",
        "_memory_runtime_destination",
        "_thread_guard",
        "_prepared_execution_owner",
        "_preparation_cleanup",
        "_preparation_cleanup_transfer_seal",
        "_preparation_result",
        "_projection_custody",
        "_session",
        "_source",
        "_state",
        "_worker",
        "_worker_destination",
        "_execution_adoption",
        "_execution_custody",
        "_execution_destination",
        "_execution_completed",
    )
    __hash__ = None

    def __init__(self, *, _guard: object) -> None:
        if _guard is not _LAUNCH_OWNER_GUARD:
            raise TypeError(_LAUNCH_OWNER_UNAVAILABLE)
        self._thread_guard = _open_sequential_response_construction_production_thread_guard()
        self._lock = _open_sequential_response_construction_production_lock(
            thread_guard=self._thread_guard,
            reentrant=True,
        )
        self._state = "new"
        self._source = None
        self._live = None
        self._launch = None
        self._session = None
        self._memory = None
        self._computer = None
        self._memory_runtime = None
        self._memory_runtime_destination = (
            _open_sequential_response_construction_memory_runtime_handoff()
        )
        self._preparation_result = None
        self._projection_custody = None
        self._prepared_execution_owner = None
        self._preparation_cleanup = None
        self._preparation_cleanup_transfer_seal = None
        self._worker = None
        self._worker_destination = _open_agent_run_sequential_worker_response_construction_handoff()
        self._execution_adoption = None
        self._execution_completed = False
        self._execution_custody = None
        self._execution_destination = (
            _open_sequential_agent_run_execution_response_construction_handoff()
        )

    def _bind_consumed_live_worker_launch(self, *, source: object) -> None:
        _require_exact_consumed_live_source(source)
        with self._lock:
            self._require_thread()
            if self._state == "new":
                if source is None:
                    raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
                self._source = source
                self._live = source
                self._state = "bound"
                return
            if (
                self._state not in {"bound", "deposited", "published", "claiming"}
                or source is not self._source
            ):
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)

    def _deposit_consumed_live_worker_launch(
        self,
        *,
        source: object,
        launch: _SequentialRunResponseConstructionWorkerLaunchComposition,
        session: InitializedSequentialAgentSessionClaim,
        memory: SequentialResponseConstructionBoundMemoryRunCustody | None,
    ) -> None:
        _require_exact_launch_tuple(launch=launch, session=session, memory=memory)
        with self._lock:
            self._require_thread()
            if self._state == "bound" and source is self._source:
                self._launch = launch
                self._session = session
                self._memory = memory
                self._computer = launch.computer
                self._state = "deposited"
                return
            if (
                self._state not in {"deposited", "published", "claiming"}
                or source is not self._source
                or launch is not self._launch
                or session is not self._session
                or memory is not self._memory
            ):
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)

    def _publish_consumed_live_worker_launch(self, *, source: object) -> None:
        with self._lock:
            self._require_thread()
            if self._state == "deposited" and source is self._source:
                self._state = "published"
                return
            if self._state not in {"published", "claiming"} or source is not self._source:
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)

    def _claim_for_preparation(self) -> None:
        source = None
        with self._lock:
            self._require_thread()
            if self._state == "published":
                self._state = "claiming"
            elif self._state == "preparing" and self._source is None:
                return
            elif self._state not in {"claiming", "preparing"}:
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
            source = self._source
            if source is None:
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
        try:
            source._acknowledge_destination(self)
        except BaseException:
            source = None
            raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE) from None
        with self._lock:
            self._require_thread()
            if self._state == "claiming":
                self._state = "preparing"
            elif self._state != "preparing":
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
            if source is not self._source:
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
            self._source = None
        source = None

    def _preparation_inputs(
        self,
    ) -> tuple[
        _SequentialRunResponseConstructionWorkerLaunchComposition,
        InitializedSequentialAgentSessionClaim,
        SequentialResponseConstructionBoundMemoryRunCustody | None,
    ]:
        with self._lock:
            self._require_thread()
            launch = self._launch
            session = self._session
            memory = self._memory
            if (
                self._state != "preparing"
                or type(launch) is not _SequentialRunResponseConstructionWorkerLaunchComposition
                or type(session) is not InitializedSequentialAgentSessionClaim
                or (
                    memory is not None
                    and type(memory) is not SequentialResponseConstructionBoundMemoryRunCustody
                )
            ):
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
            return launch, session, memory

    def _claim_projection_custody(self):
        from .response_construction_production_launch_result import (
            _claim_response_construction_launch_projection_custody,
        )

        return _claim_response_construction_launch_projection_custody(owner=self)

    def _live_custody(self):
        from branespace.app.services.agent_runs.sequential.response_construction_consumed_live import (
            SequentialRunResponseConstructionConsumedLiveCustody,
        )

        with self._lock:
            self._require_thread()
            live = self._live
            if (
                self._state != "preparing"
                or type(live) is not SequentialRunResponseConstructionConsumedLiveCustody
            ):
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
            return live

    def _scrub_after_execution(self) -> None:
        with self._lock:
            self._require_thread()
            if self._state == "execution_settled":
                return
            if (
                self._state != "execution_adopted"
                or self._source is not None
                or self._preparation_cleanup is not None
            ):
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
            self._live = None
            self._launch = None
            self._session = None
            self._memory = None
            self._computer = None
            self._preparation_result = None
            self._clear_preparation_authority()
            self._state = "execution_settled"

    def _deposit_preparation_result(self, result: object) -> None:
        from branespace.app.services.agent_runs.sequential.response_construction_production_launch_result import (
            _SequentialResponseConstructionProductionLaunchResult,
        )

        if type(result) is not _SequentialResponseConstructionProductionLaunchResult:
            raise TypeError(_LAUNCH_OWNER_UNAVAILABLE)
        with self._lock:
            self._require_thread()
            publication = self._preparation_result
            if self._state == "preparing" and publication is None:
                self._preparation_result = (result, "deposited")
                return
            if (
                self._state not in {"preparing", "execution_adopted"}
                or type(publication) is not tuple
                or len(publication) != 2
                or publication[0] is not result
                or publication[1] not in {"deposited", "adopted", "claimed"}
            ):
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)

    def _retire_worker_launch_composition(self) -> None:
        with self._lock:
            self._require_thread()
            publication = self._preparation_result
            if (
                type(publication) is not tuple
                or len(publication) != 2
                or publication[1] not in {"deposited", "adopted", "claimed"}
            ):
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
            if self._state == "execution_adopted" and self._launch is None:
                return
            if self._state not in {"preparing", "execution_adopted"}:
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
            if publication[1] == "deposited":
                self._preparation_result = (publication[0], "adopted")
            self._state = "execution_adopted"
            self._launch = None
            self._session = None
            self._memory = None

    def _claim_preparation_result(self):
        from branespace.app.services.agent_runs.sequential.response_construction_production_launch_result import (
            _SequentialResponseConstructionProductionLaunchResult,
        )

        with self._lock:
            self._require_thread()
            publication = self._preparation_result
            if (
                self._state != "execution_adopted"
                or type(publication) is not tuple
                or len(publication) != 2
                or publication[1] not in {"adopted", "claimed"}
                or type(publication[0]) is not _SequentialResponseConstructionProductionLaunchResult
            ):
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
            self._preparation_result = (publication[0], "claimed")
            return publication[0]

    def _publish_execution_adoption_result(self) -> None:
        from branespace.app.services.agent_runs.sequential.response_construction_production_cleanup import (
            _SequentialResponseConstructionPreparedExecutionAdoption,
        )
        from branespace.app.services.agent_runs.sequential.response_construction_production_launch_result import (
            _SequentialResponseConstructionProductionLaunchResult,
        )

        with self._lock:
            self._require_thread()
            result = _preparation_result_value(self._preparation_result)
            adopted = self._execution_adoption
            result_retained = type(result) is _SequentialResponseConstructionProductionLaunchResult
            if (
                type(adopted) is not _SequentialResponseConstructionPreparedExecutionAdoption
                and not result_retained
            ):
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
        if result_retained:
            self._retire_worker_launch_composition()
            return
        if adopted.owner is None:
            result = _SequentialResponseConstructionProductionLaunchResult(
                state="outcome_unknown",
                cleanup=adopted._claim_cleanup(),
            )
        else:
            result = _SequentialResponseConstructionProductionLaunchResult(
                state="prepared",
                prepared=adopted.owner,
            )
        self._deposit_preparation_result(result)

    def _claim_cleanup_before_execution(self):
        from branespace.app.services.agent_runs.sequential.response_construction_production_cleanup import (
            _attempt_sequential_response_construction_launch_cleanup,
            _SequentialResponseConstructionPreparedExecutionAdoption,
            _SequentialResponseConstructionProductionCleanupCustody,
        )
        from branespace.app.services.agent_runs.sequential.response_construction_production_launch_result import (
            _SequentialResponseConstructionProductionLaunchResult,
        )

        with self._lock:
            self._require_thread()
            retained_cleanup = self._preparation_cleanup
            if (
                type(retained_cleanup) is tuple
                and len(retained_cleanup) == 2
                and type(retained_cleanup[0])
                is _SequentialResponseConstructionProductionCleanupCustody
            ):
                return retained_cleanup[0]
            state = self._state
            live = self._live
        if state in {"bound", "deposited", "published", "claiming"}:
            live._claim_for_worker_launch(destination=self)
            self._claim_for_preparation()
        elif _preparation_result_phase(self._preparation_result) == "deposited":
            self._retire_worker_launch_composition()
        with self._lock:
            self._require_thread()
            if self._state == "preparing":
                self._launch = None
            if self._execution_completed:
                self._clear_preparation_authority()
                self._state = "execution_adopted"
                return None
            if self._state == "new":
                self._state = "execution_adopted"
                return None
            if self._state == "execution_settled":
                return None
            result = _preparation_result_value(self._preparation_result)
            adopted = self._execution_adoption
            prepared_owner = self._prepared_execution_owner
            runtime = self._memory_runtime
            memory = self._memory
            computer = self._computer
            worker = self._worker
        cleanup = delegate = None
        if type(result) is _SequentialResponseConstructionProductionLaunchResult:
            cleanup = result.cleanup
            if (
                cleanup is not None
                and type(adopted) is _SequentialResponseConstructionPreparedExecutionAdoption
                and adopted.cleanup is cleanup
            ):
                delegate = adopted.delegate
            if cleanup is None and result.prepared is not None:
                prepared_owner = result.prepared
                cleanup = prepared_owner._settle_before_foreground_run()
                delegate = prepared_owner
        elif type(adopted) is _SequentialResponseConstructionPreparedExecutionAdoption:
            if adopted.owner is not None:
                prepared_owner = adopted.owner
                cleanup = prepared_owner._settle_before_foreground_run()
                delegate = prepared_owner
            else:
                cleanup = adopted._claim_cleanup()
                delegate = adopted.delegate
        else:
            if runtime is None and memory is not None:
                try:
                    runtime = self._claim_memory_runtime()
                except BaseException:
                    runtime = None
            if worker is None:
                try:
                    worker = self._claim_launched_worker()
                except BaseException:
                    worker = None
            if worker is not None:
                try:
                    adopted = self._adopt_published_execution(memory_runtime=runtime)
                except BaseException:
                    adopted = None
                if type(adopted) is _SequentialResponseConstructionPreparedExecutionAdoption:
                    if adopted.owner is not None:
                        prepared_owner = adopted.owner
                        cleanup = prepared_owner._settle_before_foreground_run()
                        delegate = prepared_owner
                    else:
                        cleanup = adopted._claim_cleanup()
                        delegate = adopted.delegate
            if adopted is None:
                cleanup = _attempt_sequential_response_construction_launch_cleanup(
                    computer=computer,
                    worker=worker,
                    memory_run=(memory if runtime is None else None),
                    memory_runtime=runtime,
                )
        if (
            cleanup is not None
            and type(cleanup) is not _SequentialResponseConstructionProductionCleanupCustody
        ):
            raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
        with self._lock:
            self._require_thread()
            if cleanup is None:
                self._clear_preparation_authority()
                self._launch = None
                self._session = None
                self._memory = None
                self._state = "execution_adopted"
                return None
            if self._preparation_cleanup is None:
                self._preparation_cleanup = (cleanup, delegate)
            elif type(self._preparation_cleanup) is not tuple or self._preparation_cleanup != (
                cleanup,
                delegate,
            ):
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
            return cleanup

    def _acknowledge_foreground_execution_settled(self, prepared: object) -> None:
        from branespace.app.services.agent_runs.sequential.response_construction_production_cleanup import (
            _SequentialResponseConstructionPreparedExecutionOwner,
        )
        from branespace.app.services.agent_runs.sequential.response_construction_production_launch_result import (
            _SequentialResponseConstructionProductionLaunchResult,
        )

        if type(prepared) is not _SequentialResponseConstructionPreparedExecutionOwner:
            raise TypeError(_LAUNCH_OWNER_UNAVAILABLE)
        prepared._require_settled_after_foreground_run()
        with self._lock:
            self._require_thread()
            result = _preparation_result_value(self._preparation_result)
            if (
                self._state != "execution_adopted"
                or type(result) is not _SequentialResponseConstructionProductionLaunchResult
                or result.prepared is not prepared
            ):
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
            self._execution_completed = True
            self._clear_preparation_authority()

    def _prepared_execution_for_foreground_cleanup(self):
        from branespace.app.services.agent_runs.sequential.response_construction_production_cleanup import (
            _SequentialResponseConstructionPreparedExecutionOwner,
        )
        from branespace.app.services.agent_runs.sequential.response_construction_production_launch_result import (
            _SequentialResponseConstructionProductionLaunchResult,
        )

        with self._lock:
            self._require_thread()
            result = _preparation_result_value(self._preparation_result)
            prepared = self._prepared_execution_owner
            if type(result) is _SequentialResponseConstructionProductionLaunchResult:
                prepared = result.prepared
            if (
                self._state != "execution_adopted"
                or type(prepared) is not _SequentialResponseConstructionPreparedExecutionOwner
            ):
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
            return prepared

    def _acknowledge_cleanup_before_execution(self, cleanup: object) -> None:
        from branespace.app.services.agent_runs.sequential.coordinator_preparation import (
            _SequentialAgentRunExecutionCustody,
        )
        from branespace.app.services.agent_runs.sequential.response_construction_prepared_cleanup import (
            _acknowledge_execution_cleanup_delegate,
        )
        from branespace.app.services.agent_runs.sequential.response_construction_production_cleanup import (
            _SequentialResponseConstructionPreparedExecutionOwner,
            _SequentialResponseConstructionProductionCleanupCustody,
        )

        if type(cleanup) is not _SequentialResponseConstructionProductionCleanupCustody:
            raise TypeError(_LAUNCH_OWNER_UNAVAILABLE)
        with self._lock:
            self._require_thread()
            if (
                self._preparation_cleanup is None
                and cleanup._transfer_seal is self._preparation_cleanup_transfer_seal
            ):
                self._clear_preparation_authority()
                self._launch = None
                self._session = None
                self._memory = None
                self._state = "execution_adopted"
                return
            retained = self._preparation_cleanup
            if type(retained) is not tuple or len(retained) != 2 or cleanup is not retained[0]:
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
            delegate = retained[1]
        if type(delegate) is _SequentialResponseConstructionPreparedExecutionOwner:
            delegate._acknowledge_cleanup_transfer(cleanup)
        elif type(delegate) is _SequentialAgentRunExecutionCustody:
            _acknowledge_execution_cleanup_delegate(delegate, expected=cleanup)
        elif delegate is not None:
            raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
        with self._lock:
            self._require_thread()
            if self._preparation_cleanup != (cleanup, delegate):
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
            self._preparation_cleanup_transfer_seal = cleanup._transfer_seal
            self._preparation_cleanup = None
            self._clear_preparation_authority()
            self._launch = None
            self._session = None
            self._memory = None
            self._state = "execution_adopted"

    def _retain_execution_cleanup(self, *, cleanup: object, delegate: object) -> None:
        from branespace.app.services.agent_runs.sequential.response_construction_production_cleanup import (
            _SequentialResponseConstructionPreparedExecutionOwner,
            _SequentialResponseConstructionProductionCleanupCustody,
        )

        if type(cleanup) is not _SequentialResponseConstructionProductionCleanupCustody or (
            delegate is not None
            and type(delegate) is not _SequentialResponseConstructionPreparedExecutionOwner
        ):
            raise TypeError(_LAUNCH_OWNER_UNAVAILABLE)
        with self._lock:
            self._require_thread()
            if self._state != "execution_adopted":
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
            if self._preparation_cleanup is None:
                self._preparation_cleanup = (cleanup, delegate)
                return
            if self._preparation_cleanup == (cleanup, None):
                self._preparation_cleanup = (cleanup, delegate)
                return
            if self._preparation_cleanup != (cleanup, delegate):
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)

    def _clear_preparation_authority(self) -> None:
        self._computer = None
        self._worker = None
        self._memory_runtime = None
        self._execution_custody = None
        self._execution_adoption = None
        self._prepared_execution_owner = None
        self._projection_custody = None

    def _worker_launch_destination(
        self,
    ) -> _AgentRunSequentialWorkerResponseConstructionHandoff:
        with self._lock:
            self._require_thread()
            if self._state != "preparing":
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
            return self._worker_destination

    def _memory_runtime_handoff(
        self,
    ) -> _SequentialResponseConstructionMemoryRuntimeHandoff:
        with self._lock:
            self._require_thread()
            if self._state != "preparing" or self._memory is None:
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
            return self._memory_runtime_destination

    def _claim_memory_runtime(
        self,
    ) -> _SequentialResponseConstructionBoundMemoryRuntimeTransfer:
        with self._lock:
            self._require_thread()
            if self._state != "preparing":
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
            runtime = self._memory_runtime
            destination = self._memory_runtime_destination
        if runtime is None:
            runtime = destination._claim()
            with self._lock:
                self._require_thread()
                if self._memory_runtime is None:
                    self._memory_runtime = runtime
                elif self._memory_runtime is not runtime:
                    raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
        destination._acknowledge(runtime=runtime)
        return runtime

    def _claim_launched_worker(self) -> AgentRunSequentialWorkerBootstrapSession:
        with self._lock:
            self._require_thread()
            worker = self._worker
            destination = self._worker_destination
            if type(worker) is AgentRunSequentialWorkerBootstrapSession:
                return worker
        worker = destination._claim()
        with self._lock:
            self._require_thread()
            if self._worker is None:
                self._worker = worker
            elif self._worker is not worker:
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
        destination._acknowledge(worker)
        return worker

    def _execution_custody_destination(
        self,
    ) -> _SequentialAgentRunExecutionResponseConstructionHandoff:
        with self._lock:
            self._require_thread()
            if self._state != "preparing":
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
            return self._execution_destination

    def _adopt_published_execution(self, *, memory_runtime: object):
        from branespace.app.services.agent_runs.sequential.response_construction_production_cleanup import (
            _adopt_sequential_response_construction_prepared_execution,
            _open_sequential_response_construction_prepared_execution_owner,
            _SequentialResponseConstructionPreparedExecutionAdoption,
        )

        with self._lock:
            self._require_thread()
            adopted = self._execution_adoption
            custody = self._execution_custody
            computer = self._computer
            worker = self._worker
            destination = self._execution_destination
            prepared_owner = self._prepared_execution_owner
            if type(adopted) is _SequentialResponseConstructionPreparedExecutionAdoption:
                if adopted.owner is not None and memory_runtime is not None:
                    memory_runtime._acknowledge_execution_custody_transfer(
                        destination=adopted.owner,
                    )
                if type(custody) is _SequentialAgentRunExecutionCustody:
                    destination._acknowledge(custody)
                    self._execution_custody = None
                self._worker_destination._acknowledge(worker)
                return adopted
            if (
                self._state != "preparing"
                or type(computer) is not SequentialRunComputerResourcePreparation
                or type(worker) is not AgentRunSequentialWorkerBootstrapSession
            ):
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
        custody = destination._claim()
        with self._lock:
            if self._execution_custody is None:
                self._execution_custody = custody
            elif self._execution_custody is not custody:
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
            prepared_owner = self._prepared_execution_owner
        if prepared_owner is None:
            prepared_owner = _open_sequential_response_construction_prepared_execution_owner(
                custody
            )
            with self._lock:
                self._require_thread()
                if self._prepared_execution_owner is None:
                    self._prepared_execution_owner = prepared_owner
                elif self._prepared_execution_owner is not prepared_owner:
                    raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
        adopted = _adopt_sequential_response_construction_prepared_execution(
            custody=custody,
            computer=computer,
            worker=worker,
            memory_runtime=memory_runtime,
            destination=prepared_owner,
        )
        with self._lock:
            self._require_thread()
            if self._execution_adoption is None:
                self._execution_adoption = adopted
            elif self._execution_adoption is not adopted:
                raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
        if adopted.owner is not None and memory_runtime is not None:
            memory_runtime._acknowledge_execution_custody_transfer(
                destination=adopted.owner,
            )
        destination._acknowledge(custody)
        with self._lock:
            if self._execution_custody is custody:
                self._execution_custody = None
        self._worker_destination._acknowledge(worker)
        return adopted

    def _require_thread(self) -> None:
        self._thread_guard.require_current()

    def __copy__(self) -> NoReturn:
        raise TypeError(_LAUNCH_OWNER_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_LAUNCH_OWNER_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_LAUNCH_OWNER_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_LAUNCH_OWNER_UNAVAILABLE)

    def __repr__(self) -> str:
        return "<selected v2 production launch owner material=redacted>"


def _open_sequential_response_construction_production_launch_owner() -> (
    _SequentialResponseConstructionProductionLaunchOwner
):
    return _SequentialResponseConstructionProductionLaunchOwner(
        _guard=_LAUNCH_OWNER_GUARD,
    )


def _require_exact_consumed_live_launch_destination(
    owner: object,
    *,
    source: object,
    launch: _SequentialRunResponseConstructionWorkerLaunchComposition,
    session: InitializedSequentialAgentSessionClaim,
    memory: SequentialResponseConstructionBoundMemoryRunCustody | None,
) -> None:
    if type(owner) is not _SequentialResponseConstructionProductionLaunchOwner:
        raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)
    _require_exact_launch_tuple(launch=launch, session=session, memory=memory)
    with owner._lock:
        owner._require_thread()
        if (
            owner._state not in {"deposited", "published", "claiming", "preparing"}
            or source is not owner._source
            and owner._state != "preparing"
            or launch is not owner._launch
            or session is not owner._session
            or memory is not owner._memory
        ):
            raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE)


__all__: tuple[str, ...] = ()
