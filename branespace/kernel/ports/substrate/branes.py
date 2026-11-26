from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from branespace.kernel.domain.substrate.branes import (
    Brane,
    Relation,
    RelationDraft,
    RelationParticipant,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope


class BraneCommands(Protocol):
    """Canonical graph writes owned by the caller's selected transaction."""

    def supports_linked_brane_creation(self, scope: TransactionScope) -> bool:
        """Whether this writer accepts a data-only ordered graph fragment."""
        return False

    def create_linked_branes_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        nodes: tuple[tuple[str, str], ...],
        relations: tuple[RelationDraft, ...],
        parent: tuple[str, str],
        actor_id: str | None,
    ) -> tuple[tuple[Brane, ...], tuple[Relation, ...]]:
        """Write each new brane, followed by its canonical ordered relation group."""
        ...

    def create_brane_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        brane_type: str,
        actor_id: str | None,
    ) -> Brane: ...

    def create_relation_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        relation_type: str,
        participants: Sequence[RelationParticipant],
        actor_id: str | None,
        weight: float = 1.0,
        schema_version: int = 1,
    ) -> Relation: ...

    def get_brane(self, brane_id: str) -> Brane | None: ...

    def get_branes(self, brane_ids: tuple[str, ...]) -> tuple[Brane | None, ...]: ...

    def create_relations_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        relations: Sequence[RelationDraft],
        actor_id: str | None,
    ) -> tuple[Relation, ...]:
        """Create at most 100 relations / 1,000 participants in one owned command.

        Validate each distinct brane endpoint once, preserve input event order,
        and persist the complete projection set atomically. Returned values are
        provisional until the caller's transaction commits and closes cleanly.
        """
        ...


class BraneReadError(RuntimeError):
    """Bounded diagnostic for a brane projection that cannot be inspected."""


class BraneStore(Protocol):
    def get_branes(self, brane_ids: tuple[str, ...]) -> tuple[Brane | None, ...]:
        """Exact projections in input order, including repeats and missing rows.

        Native chunks share the caller's current snapshot or writer. No fact is
        retained across calls; this read grants no ownership or content access.
        """
        ...

    def list_branes(self, *, limit: int) -> tuple[Brane, ...]:
        """At most 100 projections, ordered by creation timestamp and exact ID."""
        ...

    def create_brane(
        self,
        *,
        brane_id: str,
        brane_type: str,
        source_event_id: str,
    ) -> Brane: ...

    def get_brane(self, brane_id: str) -> Brane | None: ...
