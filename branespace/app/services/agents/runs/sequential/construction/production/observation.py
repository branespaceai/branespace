"""Selected-v2 known-launch-failure observation without lossy cleanup."""

from __future__ import annotations

from contextlib import closing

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
    SequentialSQLiteMemoryObservationLedger,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork


def _observe_known_response_construction_launch_failure(
    *,
    launch: _SequentialRunResponseConstructionWorkerLaunchComposition,
    memory_runtime: _SequentialResponseConstructionBoundMemoryRuntimeTransfer | None,
    clock,
) -> SequentialMemoryObservationResult:
    """Record the known terminal lane while cleanup ownership stays retryable."""

    try:
        if type(launch) is not _SequentialRunResponseConstructionWorkerLaunchComposition:
            raise TypeError
        if memory_runtime is not None:
            if (
                type(memory_runtime)
                is not _SequentialResponseConstructionBoundMemoryRuntimeTransfer
            ):
                raise TypeError
            recall = memory_runtime.recall_owner
            recall._revoke_for_sequential_response_construction_cleanup(
                prepared_owner=memory_runtime._recall_prepared_owner,
                pair_currentness=memory_runtime.currentness,
            )
        with closing(connect_existing_database(database_path(launch.app_home))) as connection:
            runtime = SQLiteRuntimeStore(connection)
            events = SQLiteEventStore(connection)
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
                    else SequentialSQLiteMemoryObservationLedger(
                        transactions=SQLiteUnitOfWork(connection),
                        runtime=runtime,
                        events=events,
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
