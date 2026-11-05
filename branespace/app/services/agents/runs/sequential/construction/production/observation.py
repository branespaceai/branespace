"""Selected-v2 known-launch-failure observation without lossy cleanup."""

from __future__ import annotations

from contextlib import closing

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.construction.memory.runtime_transfer import (
    _SequentialResponseConstructionBoundMemoryRuntimeTransfer,
)
from branespace.app.services.agents.runs.sequential.construction.session.consumed_live import (
    _SequentialRunResponseConstructionWorkerLaunchComposition,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
    SequentialMemoryObservation,
    SequentialMemoryObservationResult,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation_adapter import (
    SequentialMemoryObservationLedger,
)
from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
    InitializedSequentialAgentSessionClaim,
)


def _observe_known_response_construction_launch_failure(
    *,
    launch: _SequentialRunResponseConstructionWorkerLaunchComposition,
    session: InitializedSequentialAgentSessionClaim,
    memory_runtime: _SequentialResponseConstructionBoundMemoryRuntimeTransfer | None,
    clock,
) -> SequentialMemoryObservationResult:
    """Record the known terminal lane while cleanup ownership stays retryable."""

    try:
        if (
            type(launch) is not _SequentialRunResponseConstructionWorkerLaunchComposition
            or type(session) is not InitializedSequentialAgentSessionClaim
        ):
            raise TypeError
        session._require_thread()
        if memory_runtime is not None:
            if (
                type(memory_runtime)
                is not _SequentialResponseConstructionBoundMemoryRuntimeTransfer
            ):
                raise TypeError
            memory_runtime._retire_recall_before_known_terminal_observation()
        with closing(RunStorage(session._storage_provider, session._history)) as storage:
            observation = SequentialMemoryObservation(
                memory_mode=launch.binding.payload["memory_mode"],
                identity=(
                    None if memory_runtime is None else memory_runtime.observe_owner.identity
                ),
                original_input=launch.request.text_goals,
                owner=(None if memory_runtime is None else memory_runtime.observe_owner),
                ledger=(
                    None
                    if memory_runtime is None
                    else SequentialMemoryObservationLedger(
                        storage=storage,
                        expected_history=session._history,
                        owner=memory_runtime.observe_owner,
                    )
                ),
                clock=clock,
            )
            return observation.observe_known_terminal(agent_terminal_state="failed")
    except BaseException:
        return SequentialMemoryObservationResult(
            agent_terminal_state="failed",
            observation_lane_state="not_recorded",
            coordination_state="unavailable",
        )


__all__: tuple[str, ...] = ()
