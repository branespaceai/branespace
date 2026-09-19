"""Interruption-resumable selected-v2 initialized-live publication."""

from __future__ import annotations

from branespace.app.services.agents.runs.sequential.construction.session.cleanup import (
    SequentialResponseConstructionSessionInitializationHandoff,
)
from branespace.app.services.agents.runs.sequential.construction.session.consumed_live import (
    SequentialRunResponseConstructionConsumedLiveCustody,
)
from branespace.app.services.agents.runs.sequential.construction.session.initialization import (
    SequentialResponseConstructionAgentSessionInitializationResult,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

_UNAVAILABLE = "selected v2 local.cli sequential production execution is unavailable."


def _claim_initialized_local_cli_sequential_response_construction_production_execution(
    initialized: SequentialResponseConstructionAgentSessionInitializationResult,
    *,
    handoff: SequentialResponseConstructionSessionInitializationHandoff,
    destination: object,
) -> None:
    """Publish exact initialized local.cli custody into a retained destination."""

    from branespace.app.services.agents.runs.sequential.construction.production.execution import (
        LocalCliSequentialResponseConstructionProductionExecutionOwner,
    )

    failed = False
    try:
        if (
            type(initialized) is not SequentialResponseConstructionAgentSessionInitializationResult
            or initialized.state != "initialized"
            or type(handoff) is not SequentialResponseConstructionSessionInitializationHandoff
            or type(destination)
            is not LocalCliSequentialResponseConstructionProductionExecutionOwner
        ):
            raise TypeError
        live = handoff.claim_initialized()
        _require_local_cli_live(live)
        destination._deposit_initialized_live(live)
        destination._publish_initialized_live()
        handoff.acknowledge_initialized(live)
    except BaseException:
        failed = not _recover_initialized_local_cli_publication(
            handoff=handoff,
            destination=destination,
        )
    initialized = handoff = destination = None
    if failed:
        raise RuntimeError(_UNAVAILABLE) from None


def _recover_initialized_local_cli_publication(*, handoff: object, destination: object) -> bool:
    from branespace.app.services.agents.runs.sequential.construction.production.execution import (
        LocalCliSequentialResponseConstructionProductionExecutionOwner,
    )

    try:
        if (
            type(handoff) is not SequentialResponseConstructionSessionInitializationHandoff
            or type(destination)
            is not LocalCliSequentialResponseConstructionProductionExecutionOwner
        ):
            return False
        retained = destination._published_initialized_live()
        if retained is None:
            retained = handoff.claim_initialized()
            _require_local_cli_live(retained)
            destination._deposit_initialized_live(retained)
            destination._publish_initialized_live()
        try:
            handoff.acknowledge_initialized(retained)
        except BaseException:
            return getattr(handoff, "_state", None) == "acknowledged"
        return True
    except BaseException:
        return False


def _require_local_cli_live(live: object) -> None:
    if type(live) is not SequentialRunResponseConstructionConsumedLiveCustody:
        raise RuntimeError(_UNAVAILABLE)
    live._require_command_origin_for_production_owner(expected=LOCAL_CLI_COMMAND_ORIGIN)


__all__: tuple[str, ...] = ()
