from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from branespace.kernel.domain.substrate.branes import (
    Relation,
    RelationParticipant,
)


class RelationStore(Protocol):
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
