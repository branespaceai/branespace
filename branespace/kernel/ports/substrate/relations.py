from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from branespace.kernel.domain.substrate.branes import (
    Relation,
    RelationParticipant,
)


class RelationReadError(RuntimeError):
    """Content-free failure to read the relation registry."""


RELATION_READ_FAILED_REASON = "relation registry could not be read."


@dataclass(frozen=True)
class RelationReadResult:
    """One selected relation, preserving diagnostic metadata when invalid."""

    relation_id: str
    relation_type: str
    source_event_id: str
    created_at: str
    relation: Relation | None
    error: str | None


@dataclass(frozen=True)
class RelationAdjacencyEntry:
    anchor_target_type: str
    anchor_target_id: str
    relation_type: str
    source_event_sequence: int
    relation_id: str
    peer_role: str
    peer_target_type: str
    peer_target_id: str
    relation_created_at: str
    source_event_id: str


class RelationStore(Protocol):
    def read_results_by_types(
        self, *, relation_types: Sequence[str], limit: int
    ) -> tuple[RelationReadResult, ...]:
        """Bounded (1..101) creation/ID ordered rows, retaining invalid-row diagnostics."""
        ...

    def read_adjacency_window(
        self,
        *,
        anchor_target_type: str,
        anchor_target_id: str,
        relation_type: str,
        limit: int,
        after_sequence: int | None = None,
        before_sequence: int | None = None,
    ) -> tuple[RelationAdjacencyEntry, ...]:
        """Relation peers in up to 101 source-event groups in the caller's snapshot.

        An after cursor selects ascending sequences strictly after it. A before
        cursor selects descending sequences strictly before it. Neither selects
        newest first. The two cursors are mutually exclusive; zero is admitted
        only for after. Each group includes every peer, with deterministic ties.
        The caller owns authorization and validation against canonical event payloads.
        """
        ...

    def read_results_for_target(
        self, *, target_type: str, target_id: str, limit: int
    ) -> tuple[RelationReadResult, ...]:
        """Read up to limit (1..100) matching rows and complete ordered participants.

        The caller owns one read snapshot across rows and participants. Invalid
        rows occupy a page slot and are not replaced with later valid rows.
        """
        ...

    def find_relation_by_type_and_participants(
        self,
        *,
        relation_type: str,
        participants: Sequence[RelationParticipant],
    ) -> Relation | None: ...

    def list_relations_for_target_by_types(
        self,
        *,
        target_type: str,
        target_id: str,
        relation_types: Sequence[str],
        limit: int,
    ) -> tuple[Relation, ...]: ...

    def create_relation(
        self,
        *,
        relation_id: str,
        relation_type: str,
        participants: Sequence[RelationParticipant],
        source_event_id: str,
        weight: float = 1.0,
        schema_version: int = 1,
    ) -> Relation: ...

    def get_relation(self, relation_id: str) -> Relation | None: ...

    def list_relations_for_brane(self, brane_id: str) -> tuple[Relation, ...]: ...
