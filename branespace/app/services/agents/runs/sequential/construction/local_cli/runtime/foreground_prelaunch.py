"""Retryable local.cli foreground retirement before selected-v2 launch."""

from __future__ import annotations

from threading import get_ident

_PRELAUNCH_CLOSING = "prelaunch_closing"
_PRELAUNCH_CLOSED = "prelaunch_closed"


def _close_local_cli_sequential_foreground_before_response_construction(
    owner: object,
) -> None:
    """Close one exact slot, then terminalize and scrub its coordinator graph."""

    coordinator, slot = _retain_local_cli_prelaunch_close_material(owner)
    if slot is not None:
        slot._close_from_owner()
    _commit_local_cli_prelaunch_close(owner, coordinator=coordinator, slot=slot)
    _scrub_local_cli_prelaunch_close(owner, coordinator=coordinator, slot=slot)


def _retain_local_cli_prelaunch_close_material(
    owner: object,
) -> tuple[object | None, object | None]:
    from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
        _FOREGROUND_EXECUTION_UNAVAILABLE,
        SequentialAgentRunCoordinator,
        _SequentialAgentForegroundExecutionOwner,
        _SequentialAgentLiveCancellationControlSlot,
    )

    if type(owner) is not _SequentialAgentForegroundExecutionOwner:
        raise TypeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
    owner._response_construction_thread_guard.require_current()
    with owner._lock:
        owner._response_construction_thread_guard.require_current()
        kind = owner._response_construction_settlement_kind
        if (
            get_ident() != owner._owner_thread_id
            or kind not in {None, _PRELAUNCH_CLOSING, _PRELAUNCH_CLOSED}
            or owner._response_construction_started
        ):
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        coordinator = owner._coordinator
        retained_slot = owner._response_construction_live_cancellation_slot
        if coordinator is None:
            if kind != _PRELAUNCH_CLOSED and retained_slot is not None:
                raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
            slot = retained_slot
        else:
            if (
                type(coordinator) is not SequentialAgentRunCoordinator
                or coordinator._http_hooks is not None
            ):
                raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
            coordinator_slot = coordinator._live_control_slot
            slot = (
                retained_slot
                if kind == _PRELAUNCH_CLOSED and coordinator_slot is None
                else coordinator_slot
            )
            if slot is not retained_slot or (
                slot is not None and type(slot) is not _SequentialAgentLiveCancellationControlSlot
            ):
                raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        if slot is not None and type(slot) is not _SequentialAgentLiveCancellationControlSlot:
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        if kind != _PRELAUNCH_CLOSED:
            owner._response_construction_settlement_kind = _PRELAUNCH_CLOSING
            owner._claimed = True
        return coordinator, slot


def _commit_local_cli_prelaunch_close(
    owner: object,
    *,
    coordinator: object | None,
    slot: object | None,
) -> None:
    from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
        _FOREGROUND_EXECUTION_UNAVAILABLE,
    )

    owner._response_construction_thread_guard.require_current()
    with owner._lock:
        owner._response_construction_thread_guard.require_current()
        retained = owner._coordinator
        kind = owner._response_construction_settlement_kind
        if (
            get_ident() != owner._owner_thread_id
            or owner._response_construction_started
            or kind not in {_PRELAUNCH_CLOSING, _PRELAUNCH_CLOSED}
            or (retained is not coordinator and retained is not None)
            or (
                retained is coordinator
                and retained is not None
                and (
                    retained._http_hooks is not None
                    or (
                        retained._live_control_slot is not slot
                        and not (kind == _PRELAUNCH_CLOSED and retained._live_control_slot is None)
                    )
                )
            )
        ):
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        owner._claimed = True
        owner._response_construction_settlement_kind = _PRELAUNCH_CLOSED


def _scrub_local_cli_prelaunch_close(
    owner: object,
    *,
    coordinator: object | None,
    slot: object | None,
) -> None:
    """Scrub only after the replayable terminal state is visible."""

    from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
        _FOREGROUND_EXECUTION_UNAVAILABLE,
    )

    owner._response_construction_thread_guard.require_current()
    with owner._lock:
        owner._response_construction_thread_guard.require_current()
        retained = owner._coordinator
        if (
            get_ident() != owner._owner_thread_id
            or owner._response_construction_settlement_kind != _PRELAUNCH_CLOSED
            or owner._response_construction_started
            or (retained is not coordinator and retained is not None)
            or (
                retained is coordinator
                and retained is not None
                and (
                    retained._http_hooks is not None
                    or (
                        retained._live_control_slot is not slot
                        and retained._live_control_slot is not None
                    )
                )
            )
        ):
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        if retained is not None:
            retained._live_control_slot = None
        owner._coordinator = None
        owner._response_construction_coordinator_result_destination = None
        owner._response_construction_live_cancellation_slot = None


__all__: tuple[str, ...] = ()
