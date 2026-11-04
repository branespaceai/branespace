from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from branespace.kernel.domain.substrate.branes import Brane, Relation, RelationParticipant
from branespace.kernel.ports.substrate.transactions import TransactionScope


class BraneCommands(Protocol):
    """Canonical graph writes owned by the caller's selected transaction."""

    def create_brane_in_current_transaction(
        self, *, scope: TransactionScope, brane_type: str, actor_id: str | None,
    ) -> Brane: ...

    def create_relation_in_current_transaction(
        self, *, scope: TransactionScope, relation_type: str,
        participants: Sequence[RelationParticipant], actor_id: str | None,
        weight: float = 1.0, schema_version: int = 1,
    ) -> Relation: ...

    def get_brane(self, brane_id: str) -> Brane | None: ...


class BraneReadError(RuntimeError):
    """Bounded diagnostic for a brane projection that cannot be inspected."""


class BraneStore(Protocol):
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
