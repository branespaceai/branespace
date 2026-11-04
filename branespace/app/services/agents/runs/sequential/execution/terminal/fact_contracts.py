"""Metadata-only fact evidence and narrow readers for retained Agent Moves."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerOperationRecord,
)
from branespace.kernel.domain.extensions.runtime import Move
from branespace.kernel.domain.substrate.branes import Relation, RelationParticipant
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.substrate.events import EventReadWindow


class SequentialTerminalIntegrityError(RuntimeError):
    """A required exact terminal fact/currentness proof failed."""


class SequentialTerminalIntegrityEvents(Protocol):
    def get_event(self, event_id: str) -> Event | None: ...

    def get_events(self, event_ids: tuple[str, ...]) -> tuple[Event | None, ...]: ...

    def read_event_windows(
        self, windows: tuple[EventReadWindow, ...]
    ) -> tuple[tuple[Event, ...], ...]: ...

    def list_events_by_type(
        self,
        *,
        event_types: tuple[str, ...],
        limit: int | None = None,
        invocation_id: str | None = None,
        parent_operation_id: str | None = None,
        capability_name: str | None = None,
        after_sequence: int | None = None,
    ) -> tuple[Event, ...]: ...


class SequentialTerminalIntegrityRelations(Protocol):
    def get_relation(self, relation_id: str) -> Relation | None: ...

    def list_relations_for_target_by_types(
        self,
        *,
        target_type: str,
        target_id: str,
        relation_types: Sequence[str],
        limit: int,
    ) -> tuple[Relation, ...]: ...


class SequentialTerminalIntegrityComputerOperations(Protocol):
    def get_operation(
        self,
        operation_id: str,
    ) -> SequentialRunComputerOperationRecord | None: ...

    def get_physical_resource_reservation(self, physical_resource_lock_id: str) -> Any | None: ...


@dataclass(frozen=True, slots=True)
class SequentialMoveFactEvidence:
    move: Move
    selection_event_id: str | None
    intent_event_id: str
    started_event_id: str | None
    terminal_event_id: str | None
    trace_event_id: str | None
    relation_id: str | None
    computer_operation: SequentialRunComputerOperationRecord | None = None
    computer_reservation_identity: tuple[str, str] | None = None


def _require_relation(
    relations: SequentialTerminalIntegrityRelations,
    facts: SequentialMoveFactEvidence,
    relation_type: str,
    participants: tuple[RelationParticipant, ...],
) -> None:
    matches = relations.list_relations_for_target_by_types(
        target_type="move",
        target_id=facts.move.id,
        relation_types=(relation_type,),
        limit=2,
    )
    relation = matches[0] if type(matches) is tuple and len(matches) == 1 else None
    if (
        type(relation) is not Relation
        or relation.id != facts.relation_id
        or relation.relation_type != relation_type
        or relation.schema_version != 1
        or relation.participants != participants
    ):
        raise SequentialTerminalIntegrityError("Move relation is not exact.")


def _require_no_relation(
    relations: SequentialTerminalIntegrityRelations,
    facts: SequentialMoveFactEvidence,
    relation_type: str,
) -> None:
    if facts.relation_id is not None or relations.list_relations_for_target_by_types(
        target_type="move",
        target_id=facts.move.id,
        relation_types=(relation_type,),
        limit=1,
    ):
        raise SequentialTerminalIntegrityError("failed Move gained a relation.")
