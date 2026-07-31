from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from branespace.kernel.domain.computer.executions.execution_results import (
    ComputerExecutionDirectResult,
    ComputerExecutionOperationInspection,
)
from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionPrepareResult,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceInspectionRecord,
)


class ComputerExecutionPreparationState(StrEnum):
    PREPARED = "prepared"
    COMMAND_DENIED = "command_denied"
    UNAVAILABLE = "unavailable"
    RESOURCE_QUARANTINED = "resource_quarantined"
    APPROVED_EXISTS = "approved_exists"
    ACTIVE_LIMIT_REACHED = "active_limit_reached"


@dataclass(frozen=True, slots=True)
class ComputerExecutionPreparationOutcome:
    state: ComputerExecutionPreparationState
    prepare_result: ComputerExecutionPrepareResult | None

    def __post_init__(self) -> None:
        if type(self.state) is not ComputerExecutionPreparationState:
            raise TypeError("computer execution preparation state is invalid.")
        if self.state is ComputerExecutionPreparationState.PREPARED:
            valid_result = type(self.prepare_result) is ComputerExecutionPrepareResult
        else:
            valid_result = self.prepare_result is None
        if not valid_result:
            raise ValueError("computer execution preparation outcome is invalid.")


class ComputerExecutionEndpoint(Protocol):
    async def list_resources(self) -> tuple[ComputerResourceInspectionRecord, ...]: ...

    async def prepare(
        self,
        *,
        authority_scope: str,
        prepare_request_payload: dict[str, object],
    ) -> ComputerExecutionPreparationOutcome: ...

    async def execute_supervised(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        packet_payload: dict[str, object],
    ) -> ComputerExecutionDirectResult: ...

    async def inspect(
        self,
        *,
        operation_id: str,
    ) -> ComputerExecutionOperationInspection | None: ...
