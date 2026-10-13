"""Persistence port for ADR-123 run-delegated computer operations."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import RFC_4122, UUID

from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerOperationRecord,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope


class SequentialRunComputerExecutionPersistenceError(RuntimeError):
    """Raised when a durable run-delegated operation cannot be trusted."""


class SequentialRunComputerExecutionCompareAndSetError(
    SequentialRunComputerExecutionPersistenceError
):
    """Raised when terminalization loses its exact operation CAS."""


class SequentialRunComputerExecutionResourceLockedError(
    SequentialRunComputerExecutionPersistenceError
):
    """Raised when another operation owns the common physical reservation."""


@dataclass(frozen=True, slots=True)
class ComputerExecutionPhysicalResourceReservation:
    """One content-free owner in the common cross-profile lock namespace."""

    physical_resource_lock_id: str
    operation_schema_id: str
    operation_id: str
    reserved_at: str

    def __post_init__(self) -> None:
        if not re.fullmatch(
            r"sha256:[0-9a-f]{64}",
            self.physical_resource_lock_id,
            flags=re.ASCII,
        ):
            raise ValueError("physical resource reservation lock id is invalid.")
        if self.operation_schema_id not in {
            "computer.execute.operation_record.v1",
            "computer.execute.operation_record.run_delegated.v1",
        }:
            raise ValueError("physical resource reservation owner schema is invalid.")
        try:
            parsed = UUID(self.operation_id)
        except (AttributeError, ValueError) as exc:
            raise ValueError("physical resource reservation operation id is invalid.") from exc
        if str(parsed) != self.operation_id or parsed.variant != RFC_4122:
            raise ValueError("physical resource reservation operation id is invalid.")
        try:
            datetime.strptime(self.reserved_at, "%Y-%m-%dT%H:%M:%SZ")
        except (TypeError, ValueError) as exc:
            raise ValueError("physical resource reservation timestamp is invalid.") from exc


class SequentialRunComputerExecutionReader(Protocol):
    def read_operations_for_run(
        self, *, run_id: str, limit: int, after_operation_id: str | None = None
    ) -> tuple[SequentialRunComputerOperationRecord, ...]:
        """Exact Run projection page, ordered by canonical operation ID."""
        ...

    def get_operation(
        self,
        operation_id: str,
    ) -> SequentialRunComputerOperationRecord | None: ...

    def get_physical_resource_reservation(
        self,
        physical_resource_lock_id: str,
    ) -> ComputerExecutionPhysicalResourceReservation | None: ...


class SequentialRunComputerExecutionStore(SequentialRunComputerExecutionReader, Protocol):
    """Content-free projection store participating in an outer transaction."""

    def create_intent_operation(
        self,
        *,
        scope: TransactionScope,
        operation: SequentialRunComputerOperationRecord,
    ) -> SequentialRunComputerOperationRecord: ...

    def terminalize_operation(
        self,
        *,
        scope: TransactionScope,
        expected: SequentialRunComputerOperationRecord,
        replacement: SequentialRunComputerOperationRecord,
    ) -> SequentialRunComputerOperationRecord: ...
