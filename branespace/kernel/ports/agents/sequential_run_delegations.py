"""Persistence port for sequential agent Run delegations."""

from __future__ import annotations

from dataclasses import dataclass, fields
from json import loads
from typing import Protocol

from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationScope,
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    Move,
    MoveState,
    Run,
    RunState,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStoreIdentity
from branespace.kernel.ports.substrate.transactions import TransactionScope


class SequentialRunDelegationPersistenceError(RuntimeError):
    """Raised when durable delegation state cannot be proven exact."""


class SequentialRunDelegationCompareAndSetError(SequentialRunDelegationPersistenceError):
    """Raised when an exact delegation revision/state CAS loses."""


class SequentialRunTerminalFactsInvalid(SequentialRunDelegationPersistenceError):
    """Canonical terminal roots or prefix contradict the requested lifecycle."""


_TERMINAL_RECORDS = (
    Job,
    Run,
    SequentialRunDelegation,
    SequentialRunDelegationScope,
    CoreHistoryAdmission,
    CoreStoreIdentity,
)
_TERMINAL_ENUMS = (
    JobState,
    RunState,
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
)


def _detach_terminal_value(value):
    if type(value) in _TERMINAL_RECORDS:
        result = object.__new__(type(value))
        for field in fields(value):
            object.__setattr__(
                result, field.name, _detach_terminal_value(getattr(value, field.name))
            )
        return result
    if type(value) in _TERMINAL_ENUMS:
        return value
    return loads(canonical_json_bytes(value))


def _copy_inert_terminal_value(value):
    if type(value) in _TERMINAL_RECORDS:
        result = object.__new__(type(value))
        for field in fields(value):
            object.__setattr__(
                result, field.name, _copy_inert_terminal_value(getattr(value, field.name))
            )
        return result
    if type(value) in _TERMINAL_ENUMS:
        return value
    if type(value) is dict:
        result = {}
        for key, item in dict.items(value):
            if type(key) is not str:
                raise ValueError("Terminal command contains a caller-owned key.")
            result[key] = _copy_inert_terminal_value(item)
        return result
    if type(value) is list:
        return [_copy_inert_terminal_value(item) for item in list.__iter__(value)]
    if value is None or type(value) in (str, int, float, bool):
        return value
    raise ValueError("Terminal command contains a caller-owned value.")


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunTerminalFacts:
    """Raw terminal roots and prefix acquired in the original writer, never authority."""

    history: CoreHistoryAdmission
    job: Job | None
    run: Run | None
    delegation: SequentialRunDelegation | None
    moves: tuple[Move, ...]


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunTerminalCommand:
    """Fixed terminal writes after host policy checks in the same original writer.

    Parent facts are equality preconditions, never a permission or transferable
    checkpoint. Only inert native facts and host-built event fields enter this
    command; no callable or arbitrary mapping is evaluated during application.
    """

    history: CoreHistoryAdmission
    job: Job
    run: Run
    delegation: SequentialRunDelegation
    replacement: SequentialRunDelegation
    run_state: RunState
    job_state: JobState
    event_type: str
    event_actor_id: str
    event_source: str
    event_payload: object
    run_actor_id: str
    job_actor_id: str

    def __post_init__(self):
        # Materialize caller containers before fixed application. In particular,
        # a MappingProxyType may wrap a custom mapping; its type is not proof of
        # inert backing. The fixed command accepts only this plain JSON graph.
        for field in fields(self):
            object.__setattr__(self, field.name, _detach_terminal_value(getattr(self, field.name)))
        self._require_shape()

    def detached_for_apply(self):
        """Validate each node while copying; never traverse wrapper backing."""
        result = object.__new__(type(self))
        for field in fields(self):
            object.__setattr__(
                result, field.name, _copy_inert_terminal_value(getattr(self, field.name))
            )
        result._require_shape()
        return result

    def _require_shape(self):
        if (
            type(self.history) is not CoreHistoryAdmission
            or type(self.job) is not Job
            or self.job.state is not JobState.RUNNING
            or type(self.run) is not Run
            or self.run.state is not RunState.RUNNING
            or self.run.job_id != self.job.id
            or type(self.delegation) is not SequentialRunDelegation
            or type(self.replacement) is not SequentialRunDelegation
            or self.replacement.delegation_id != self.delegation.delegation_id
            or type(self.event_payload) is not dict
            or self.replacement.state is not SequentialRunDelegationState.CLOSED
            or type(self.run_state) is not RunState
            or type(self.job_state) is not JobState
            or self.run_state not in (RunState.COMPLETED, RunState.FAILED, RunState.CANCELLED)
            or self.run_state.value != self.job_state.value
            or (self.delegation.scope.job_id, self.delegation.scope.run_id)
            != (self.job.id, self.run.id)
            or self.replacement.terminal_reason
            is not {
                RunState.COMPLETED: SequentialRunDelegationTerminalReason.RUN_COMPLETED,
                RunState.FAILED: SequentialRunDelegationTerminalReason.RUN_FAILED,
                RunState.CANCELLED: SequentialRunDelegationTerminalReason.RUN_CANCELLED,
            }[self.run_state]
            or any(
                type(value) is not str or not value
                for value in (
                    self.event_type,
                    self.event_actor_id,
                    self.event_source,
                    self.run_actor_id,
                    self.job_actor_id,
                )
            )
        ):
            raise ValueError("Sequential terminal command is invalid.")


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunTerminalResult:
    """Exact native write results, provisional until enclosing commit and cleanup."""

    command: SequentialRunTerminalCommand
    event: Event
    delegation: SequentialRunDelegation
    run: Run
    job: Job


@dataclass(frozen=True, slots=True)
class SequentialRunMovePrefixSummary:
    """O(1) SQLite-maintained structural summary for one sequential Move prefix."""

    delegation_id: str
    run_id: str
    move_count: int
    last_move_id: str | None
    last_move_state: MoveState | None

    def __post_init__(self) -> None:
        if (
            not isinstance(self.delegation_id, str)
            or not self.delegation_id
            or not isinstance(self.run_id, str)
            or not self.run_id
            or type(self.move_count) is not int
            or self.move_count < 0
        ):
            raise ValueError("sequential Move prefix summary identity is invalid.")
        if self.move_count == 0:
            if self.last_move_id is not None or self.last_move_state is not None:
                raise ValueError("empty sequential Move prefix summary is invalid.")
        elif (
            not isinstance(self.last_move_id, str)
            or not self.last_move_id
            or not isinstance(self.last_move_state, MoveState)
        ):
            raise ValueError("nonempty sequential Move prefix summary is invalid.")


class SequentialRunDelegationStore(Protocol):
    def create(
        self,
        *,
        scope: TransactionScope,
        delegation: SequentialRunDelegation,
    ) -> SequentialRunDelegation: ...

    def get_move_prefix(self, run_id: str) -> SequentialRunMovePrefixSummary | None: ...

    def get(self, delegation_id: str) -> SequentialRunDelegation | None: ...

    def compare_and_set(
        self,
        *,
        scope: TransactionScope,
        expected_revision: int,
        expected_state: SequentialRunDelegationState,
        replacement: SequentialRunDelegation,
    ) -> SequentialRunDelegation: ...
