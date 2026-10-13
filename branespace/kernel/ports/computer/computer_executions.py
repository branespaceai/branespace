from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerOperationRecord,
)
from branespace.kernel.domain.computer.executions.execution_operations import (
    ComputerExecutionOperationRecord,
)
from branespace.kernel.domain.computer.executions.execution_results import (
    ComputerExecutionOperationInspection,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope

COMPUTER_EXECUTION_MAX_ACTIVE_CHALLENGES = 256


class ComputerQuarantineReader(Protocol):
    """Read exact canonical direct/delegated quarantine for resource availability."""

    def list_quarantining_physical_resource_lock_ids(self) -> tuple[str, ...]: ...

    def list_quarantining_physical_resource_lock_ids_excluding_exact_run_operation(
        self, *, operation: SequentialRunComputerOperationRecord
    ) -> tuple[str, ...]:
        """Prove one active T1 owner; preserve every other quarantine source."""
        ...


class ComputerExecutionPersistenceError(RuntimeError):
    """Raised when durable computer-execution state cannot be trusted."""


class ComputerExecutionCompareAndSetError(ComputerExecutionPersistenceError):
    """Raised when an expected durable record is no longer current."""


class ComputerExecutionResourceLockedError(ComputerExecutionPersistenceError):
    """Raised when an unresolved intent already owns a physical resource."""


class ComputerChallengePreparationState(StrEnum):
    PREPARED = "prepared"
    RESOURCE_QUARANTINED = "resource_quarantined"
    APPROVED_EXISTS = "approved_exists"
    ACTIVE_LIMIT_REACHED = "active_limit_reached"


@dataclass(frozen=True, slots=True)
class ComputerChallengePreparationResult:
    state: ComputerChallengePreparationState
    challenge: ComputerSupervisedChallenge | None

    def __post_init__(self) -> None:
        if type(self.state) is not ComputerChallengePreparationState:
            raise ComputerExecutionPersistenceError("challenge preparation state is invalid.")
        if self.state is ComputerChallengePreparationState.PREPARED:
            if type(self.challenge) is not ComputerSupervisedChallenge:
                raise ComputerExecutionPersistenceError(
                    "prepared result requires one durable challenge."
                )
        elif self.challenge is not None:
            raise ComputerExecutionPersistenceError(
                "non-prepared result cannot expose a challenge."
            )


class ComputerExecutionStore(Protocol):
    """Persistence port for direct-supervised operational records only.

    The port deliberately cannot accept a challenge token, displayed plan,
    computer request or response, provider callback, or private binding, and it
    cannot persist an independent quarantine record. Every write participates
    in an outer transaction.
    """

    def prepare_challenge(
        self,
        *,
        scope: TransactionScope,
        challenge: ComputerSupervisedChallenge,
        now: str,
    ) -> ComputerChallengePreparationResult: ...

    def get_challenge(self, challenge_id: str) -> ComputerSupervisedChallenge | None: ...

    def access_challenge(
        self,
        *,
        scope: TransactionScope,
        challenge_id: str,
        now: str,
    ) -> ComputerSupervisedChallenge | None: ...

    def compare_and_set_challenge(
        self,
        *,
        scope: TransactionScope,
        expected: ComputerSupervisedChallenge,
        replacement: ComputerSupervisedChallenge,
    ) -> ComputerSupervisedChallenge: ...

    def create_authority(
        self,
        *,
        scope: TransactionScope,
        authority: ComputerSupervisedAuthority,
    ) -> ComputerSupervisedAuthority: ...

    def get_authority(self, authority_id: str) -> ComputerSupervisedAuthority | None: ...

    def create_intent_operation(
        self,
        *,
        scope: TransactionScope,
        operation: ComputerExecutionOperationRecord,
    ) -> ComputerExecutionOperationRecord: ...

    def terminalize_operation(
        self,
        *,
        scope: TransactionScope,
        expected: ComputerExecutionOperationRecord,
        replacement: ComputerExecutionOperationRecord,
    ) -> ComputerExecutionOperationRecord: ...

    def get_operation(
        self,
        operation_id: str,
    ) -> ComputerExecutionOperationRecord | None: ...

    def get_physical_resource_reservation(
        self,
        physical_resource_lock_id: str,
    ) -> tuple[str, str, str, str] | None:
        """Read the exact lock, operation schema/id and reservation timestamp.

        The application confirms this existing T1/T2 custody independently of
        canonical intent/terminal evidence before dispatch or output disclosure.
        """
        ...

    def inspect_operation(
        self,
        operation_id: str,
    ) -> ComputerExecutionOperationInspection | None:
        """Reconstruct one unambiguous, correctly ordered event-backed operation."""
        ...

    def list_quarantining_operations(
        self,
    ) -> tuple[ComputerExecutionOperationRecord, ...]:
        """Return deterministic diagnostic projections lacking proven terminals.

        These operation projections are not authority for their physical lock
        fields. Admission and startup must use
        ``list_quarantining_physical_resource_lock_ids`` instead.
        """
        ...

    def list_quarantining_physical_resource_lock_ids(self) -> tuple[str, ...]:
        """Return deduplicated canonical and common operational locks.

        A missing, corrupt, mismatched, or unterminated operation projection is
        conservatively quarantining. Run-delegated reservations share this
        admission namespace even though their operation records use another
        closed schema.
        """
        ...

    def get_unresolved_operation_by_physical_resource_lock(
        self,
        physical_resource_lock_id: str,
    ) -> ComputerExecutionOperationRecord | None:
        """Return an intent or any terminal projection lacking exact canonical proof."""
        ...
