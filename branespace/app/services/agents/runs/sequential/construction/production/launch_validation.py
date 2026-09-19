"""Exact selected-v2 launch tuple validation without destination imports."""

from __future__ import annotations

from branespace.app.services.agents.runs.sequential.construction.initial.memory_owner import (
    SequentialResponseConstructionBoundMemoryRunCustody,
)
from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
    InitializedSequentialAgentSessionClaim,
)

from .worker_launch_handoff import (
    _SequentialRunResponseConstructionWorkerLaunchComposition,
)

_UNAVAILABLE = "selected v2 production launch owner is unavailable."


def _require_exact_launch_tuple(*, launch: object, session: object, memory: object) -> None:
    if (
        type(launch) is not _SequentialRunResponseConstructionWorkerLaunchComposition
        or type(session) is not InitializedSequentialAgentSessionClaim
        or (
            memory is not None
            and type(memory) is not SequentialResponseConstructionBoundMemoryRunCustody
        )
        or (launch.binding.payload["memory_mode"] == "disabled") != (memory is None)
        or session.binding is not launch.binding
        or session.authority_scope is not launch.authority_scope
    ):
        raise TypeError(_UNAVAILABLE)


def _require_exact_consumed_live_source(source: object) -> None:
    from branespace.app.services.agents.runs.sequential.construction.session.consumed_live import (
        SequentialRunResponseConstructionConsumedLiveCustody,
    )

    if type(source) is not SequentialRunResponseConstructionConsumedLiveCustody:
        raise TypeError(_UNAVAILABLE)


__all__: tuple[str, ...] = ()
