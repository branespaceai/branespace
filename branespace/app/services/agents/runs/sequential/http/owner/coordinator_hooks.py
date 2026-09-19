"""Private HTTP ownership hooks consumed by the sequential coordinator."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.approval import (
    SequentialComputerOperationApprovalOwnerIdentity,
    SequentialComputerOperationApprovalPresenter,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
    _SequentialPreparedExecution,
)

type _SequentialComputerOperationApprovalPresenterFactory = Callable[
    [_SequentialPreparedExecution, SequentialComputerOperationApprovalOwnerIdentity],
    SequentialComputerOperationApprovalPresenter | None,
]
type _SequentialHttpLiveControlReadyHook = Callable[
    [
        object,
        SequentialComputerOperationApprovalPresenter | None,
    ],
    None,
]


@dataclass(frozen=True, slots=True)
class _SequentialHttpCoordinatorHooks:
    approval_presenter_factory: _SequentialComputerOperationApprovalPresenterFactory
    live_control_ready: _SequentialHttpLiveControlReadyHook

    def __post_init__(self) -> None:
        if not callable(self.approval_presenter_factory) or not callable(self.live_control_ready):
            raise TypeError("sequential HTTP coordinator hooks are incomplete.")

    def ready(
        self,
        control: object,
        presenter: SequentialComputerOperationApprovalPresenter | None,
    ) -> None:
        self.live_control_ready(control, presenter)


def revalidate(
    value: _SequentialHttpCoordinatorHooks | None,
    live_control_slot: object | None,
) -> _SequentialHttpCoordinatorHooks | None:
    if value is not None and (
        type(value) is not _SequentialHttpCoordinatorHooks or live_control_slot is None
    ):
        raise TypeError("sequential HTTP coordinator hooks are invalid.")
    return value


def presenter_factory(
    value: _SequentialHttpCoordinatorHooks | None,
) -> _SequentialComputerOperationApprovalPresenterFactory | None:
    return None if value is None else value.approval_presenter_factory


__all__ = []
