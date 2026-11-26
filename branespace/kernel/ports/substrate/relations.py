from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from branespace.kernel.domain.substrate.branes import (
    Relation,
    RelationDraft,
    RelationParticipant,
    require_non_empty,
    validate_relation_participants,
    validate_relation_target_type,
)


class RelationReadError(RuntimeError):
    """Content-free failure to read the relation registry."""


RELATION_READ_FAILED_REASON = "relation registry could not be read."


@dataclass(frozen=True)
class RelationProjection:
    """One graph projection with identity and provenance fixed by its owner."""

    relation_id: str
    source_event_id: str
    draft: RelationDraft

    def __post_init__(self):
        require_non_empty("relation_id", self.relation_id)
        require_non_empty("source_event_id", self.source_event_id)
        if type(self.draft) is not RelationDraft:
            raise ValueError("Relation projection requires an exact relation draft.")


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


@dataclass(frozen=True)
class RelationMatch:
    """The same exact participant match and earliest-row rule as the point reader."""

    relation_type: str
    participants: tuple[RelationParticipant, ...]

    def __post_init__(self):
        object.__setattr__(
            self, "relation_type", require_non_empty("relation_type", self.relation_type)
        )
        object.__setattr__(self, "participants", tuple(self.participants))
        validate_relation_participants(self.participants)


@dataclass(frozen=True)
class RelationTargetWindow:
    """One original target/type window, including any second contradictory row."""

    target_type: str
    target_id: str
    relation_types: tuple[str, ...]
    limit: int

    def __post_init__(self):
        object.__setattr__(
            self, "target_type", validate_relation_target_type(self.target_type).value
        )
        object.__setattr__(self, "target_id", require_non_empty("target_id", self.target_id))
        object.__setattr__(
            self,
            "relation_types",
            tuple(require_non_empty("relation_type", value) for value in self.relation_types),
        )
        if type(self.limit) is not int or not 1 <= self.limit <= 101:
            raise ValueError("Relation target window limit must be between 1 and 101.")


class RelationStore(Protocol):
    def create_relations(self, projections: tuple[RelationProjection, ...]) -> tuple[Relation, ...]:
        """Atomically project up to 100 relations in the caller's writer.

        Input order and every participant are preserved. The owner supplies
        canonical event identities; this creates no new events or authority.
        Native chunks bound submissions without truncating relation arity.
        """
        ...

    def get_relations(self, relation_ids: Sequence[str]) -> dict[str, Relation]: ...

    def read_matches(
        self, selectors: tuple[RelationMatch | RelationTargetWindow, ...]
    ) -> tuple[tuple[Relation, ...], ...]:
        """Aligned raw point/window results in the caller's original snapshot/writer.

        Missing selectors return empty tuples; repeated selectors retain every
        input position. Matches return the earliest exact participant multiset;
        windows retain original creation/ID order and complete participants.
        Native chunks bound selectors and translated value bindings without
        limiting total history or valid relation arity; wide selectors page
        exact anchored candidates in the same owner rather than truncate them.
        No canonical Event decoding, authorization, callback or cache is implied.
        """
        ...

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
