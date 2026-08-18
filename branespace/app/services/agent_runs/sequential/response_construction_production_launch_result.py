"""Content-free selected-v2 production launch result wrappers."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

from branespace.app.runtime.agent_run_worker import (
    AgentRunSequentialWorkerBootstrapSession,
)
from branespace.app.services.agent_runs.sequential.computer_resource_profile import (
    SequentialRunComputerResourcePreparation,
)
from branespace.app.services.agent_runs.sequential.coordinator_results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agent_runs.sequential.memory_observation import (
    SequentialMemoryObservationResult,
)
from branespace.app.services.agent_runs.sequential.response_construction_command_projection import (
    project_sequential_response_construction_execution_result,
)
from branespace.app.services.agent_runs.sequential.response_construction_initial_memory_owner import (
    SequentialResponseConstructionBoundMemoryRunCustody,
)
from branespace.app.services.agent_runs.sequential.response_construction_memory_runtime_transfer import (
    _SequentialResponseConstructionBoundMemoryRuntimeTransfer,
)
from branespace.app.services.agent_runs.sequential.response_construction_production_cleanup import (
    _attempt_sequential_response_construction_launch_cleanup,
    _SequentialResponseConstructionPreparedExecutionOwner,
    _SequentialResponseConstructionProductionCleanupCustody,
)
from branespace.app.services.agent_runs.sequential.response_construction_production_thread_guard import (
    _open_sequential_response_construction_production_lock,
    _open_sequential_response_construction_production_thread_guard,
)
from branespace.app.services.agent_runs.sequential.response_construction_worker_launch_handoff import (
    _SequentialRunResponseConstructionWorkerLaunchComposition,
)
from branespace.app.services.agent_runs.sequential.terminalization import (
    SequentialTerminalizationResult,
)
from branespace.kernel.domain.agents.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
)

_LAUNCH_RESULT_UNAVAILABLE = "selected v2 production launch result is unavailable."
_WORKER_LAUNCH_UNAVAILABLE = "worker_launch_unavailable"
_WORKER_CUSTODY_UNPROVEN = "worker_custody_unproven"
_PROJECTION_GUARD = object()


def _preparation_result_value(publication: object):
    return publication[0] if type(publication) is tuple and len(publication) == 2 else None


def _preparation_result_phase(publication: object) -> str | None:
    return publication[1] if type(publication) is tuple and len(publication) == 2 else None


@dataclass(frozen=True, slots=True, repr=False)
class _SequentialResponseConstructionProductionLaunchResult:
    state: str
    prepared: _SequentialResponseConstructionPreparedExecutionOwner | None = None
    cleanup: _SequentialResponseConstructionProductionCleanupCustody | None = None
    terminalization: SequentialTerminalizationResult | None = None
    observation: SequentialMemoryObservationResult | None = None

    def __post_init__(self) -> None:
        if self.state not in {"prepared", "failed", "unavailable", "outcome_unknown"}:
            raise ValueError(_LAUNCH_RESULT_UNAVAILABLE)
        if self.state == "prepared":
            if (
                type(self.prepared) is not _SequentialResponseConstructionPreparedExecutionOwner
                or self.cleanup is not None
                or self.terminalization is not None
                or self.observation is not None
            ):
                raise ValueError(_LAUNCH_RESULT_UNAVAILABLE)
        elif self.prepared is not None:
            raise ValueError(_LAUNCH_RESULT_UNAVAILABLE)
        if (
            self.cleanup is not None
            and type(self.cleanup) is not _SequentialResponseConstructionProductionCleanupCustody
        ):
            raise ValueError(_LAUNCH_RESULT_UNAVAILABLE)


class _SequentialResponseConstructionLaunchProjectionCustody:
    """Opaque one-use authority to project the consumed challenge after launch."""

    __slots__ = ("_app_home", "_challenge", "_lock", "_state", "_thread_guard")
    __hash__ = None

    def __init__(
        self,
        *,
        _guard: object,
        app_home: Path,
        challenge: SequentialRunResponseConstructionSupervisedChallenge,
    ) -> None:
        if (
            _guard is not _PROJECTION_GUARD
            or not isinstance(app_home, Path)
            or type(challenge) is not SequentialRunResponseConstructionSupervisedChallenge
        ):
            del _guard, app_home, challenge
            raise TypeError(_LAUNCH_RESULT_UNAVAILABLE) from None
        self._app_home = app_home
        self._challenge = challenge
        self._thread_guard = _open_sequential_response_construction_production_thread_guard()
        self._lock = _open_sequential_response_construction_production_lock(
            thread_guard=self._thread_guard,
            reentrant=False,
        )
        self._state = "ready"

    def _project(
        self,
        *,
        launched: _SequentialResponseConstructionProductionLaunchResult,
        execution: SequentialAgentRunExecutionResult | None,
    ):
        self._thread_guard.require_current()
        with self._lock:
            self._thread_guard.require_current()
            if (
                self._state != "ready"
                or type(launched) is not _SequentialResponseConstructionProductionLaunchResult
            ):
                raise RuntimeError(_LAUNCH_RESULT_UNAVAILABLE) from None
            challenge = self._challenge
            app_home = self._app_home
            if launched.state == "prepared":
                if type(execution) is not SequentialAgentRunExecutionResult:
                    raise RuntimeError(_LAUNCH_RESULT_UNAVAILABLE) from None
                exact_execution = execution
            else:
                if execution is not None:
                    raise RuntimeError(_LAUNCH_RESULT_UNAVAILABLE) from None
                exact_execution = _execution_result_from_response_construction_launch(
                    launched,
                    job_id=challenge.payload["job_id"],
                    run_id=challenge.payload["run_id"],
                )
            result = project_sequential_response_construction_execution_result(
                app_home=app_home,
                consumed_challenge=challenge,
                execution=exact_execution,
            )
            self._state = "claimed"
            self._app_home = None
            self._challenge = None
            return exact_execution, result

    def __copy__(self) -> NoReturn:
        raise TypeError(_LAUNCH_RESULT_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_LAUNCH_RESULT_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_LAUNCH_RESULT_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_LAUNCH_RESULT_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 launch projection custody material=redacted>"


def _mint_response_construction_launch_projection_custody(
    *,
    app_home: Path,
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
) -> _SequentialResponseConstructionLaunchProjectionCustody:
    return _SequentialResponseConstructionLaunchProjectionCustody(
        _guard=_PROJECTION_GUARD,
        app_home=app_home,
        challenge=challenge,
    )


def _claim_response_construction_launch_projection_custody(
    *,
    owner: object,
) -> _SequentialResponseConstructionLaunchProjectionCustody:
    from branespace.app.services.agent_runs.sequential.response_construction_production_launch_owner import (
        _LAUNCH_OWNER_UNAVAILABLE,
        _SequentialResponseConstructionProductionLaunchOwner,
    )

    if type(owner) is not _SequentialResponseConstructionProductionLaunchOwner:
        raise TypeError(_LAUNCH_OWNER_UNAVAILABLE) from None
    with owner._lock:
        owner._require_thread()
        launch = owner._launch
        if (
            owner._state != "preparing"
            or type(launch) is not _SequentialRunResponseConstructionWorkerLaunchComposition
        ):
            raise RuntimeError(_LAUNCH_OWNER_UNAVAILABLE) from None
        if owner._projection_custody is None:
            owner._projection_custody = _mint_response_construction_launch_projection_custody(
                app_home=launch.app_home,
                challenge=launch.consumed_challenge,
            )
        return owner._projection_custody


def _response_construction_launch_result(
    *,
    destination: object,
    state: str,
    computer: SequentialRunComputerResourcePreparation | None,
    worker: AgentRunSequentialWorkerBootstrapSession | None,
    memory: SequentialResponseConstructionBoundMemoryRunCustody | None,
    memory_runtime: _SequentialResponseConstructionBoundMemoryRuntimeTransfer | None,
    terminalization: SequentialTerminalizationResult | None = None,
    observation: SequentialMemoryObservationResult | None = None,
) -> None:
    from branespace.app.services.agent_runs.sequential.response_construction_production_launch_owner import (
        _SequentialResponseConstructionProductionLaunchOwner,
    )

    if type(destination) is not _SequentialResponseConstructionProductionLaunchOwner:
        raise TypeError(_LAUNCH_RESULT_UNAVAILABLE)
    cleanup = _attempt_sequential_response_construction_launch_cleanup(
        computer=computer,
        worker=worker,
        memory_run=memory,
        memory_runtime=memory_runtime,
    )
    result = _SequentialResponseConstructionProductionLaunchResult(
        state=state,
        cleanup=cleanup,
        terminalization=terminalization,
        observation=observation,
    )
    destination._deposit_preparation_result(result)
    destination._retire_worker_launch_composition()


def _execution_result_from_response_construction_launch(
    launched: _SequentialResponseConstructionProductionLaunchResult,
    *,
    job_id: str,
    run_id: str,
) -> SequentialAgentRunExecutionResult:
    """Map one exact failed launch without transport-specific policy."""

    if type(launched) is not _SequentialResponseConstructionProductionLaunchResult:
        raise TypeError(_LAUNCH_RESULT_UNAVAILABLE) from None
    if launched.state == "failed" and launched.terminalization is not None:
        reason = launched.terminalization.reason_code
    elif launched.state == "unavailable":
        reason = (
            launched.terminalization.reason_code
            if launched.terminalization is not None
            else _WORKER_LAUNCH_UNAVAILABLE
        )
    elif launched.state == "outcome_unknown":
        reason = _WORKER_CUSTODY_UNPROVEN
    else:
        return _response_construction_worker_custody_unproven(
            job_id=job_id,
            run_id=run_id,
        )
    return SequentialAgentRunExecutionResult(
        state=launched.state,
        reason_code=reason,
        job_id=job_id,
        run_id=run_id,
        terminalization=_content_free_response_construction_terminalization(
            launched.terminalization
        ),
        observation=launched.observation,
    )


def _content_free_response_construction_terminalization(
    value: SequentialTerminalizationResult | None,
) -> SequentialTerminalizationResult | None:
    if value is None:
        return None
    if type(value) is not SequentialTerminalizationResult:
        raise TypeError(_LAUNCH_RESULT_UNAVAILABLE) from None
    return SequentialTerminalizationResult(
        state=value.state,
        reason_code=value.reason_code,
        response=None,
        terminal_event_id=value.terminal_event_id,
        delegation_revision=value.delegation_revision,
    )


def _response_construction_worker_custody_unproven(
    *,
    job_id: str,
    run_id: str,
) -> SequentialAgentRunExecutionResult:
    return SequentialAgentRunExecutionResult(
        state="outcome_unknown",
        reason_code=_WORKER_CUSTODY_UNPROVEN,
        job_id=job_id,
        run_id=run_id,
    )


__all__: tuple[str, ...] = ()
