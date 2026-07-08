from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class RelationParticipantProjection:
    role: str
    target_type: str
    target_id: str
    position: int


@dataclass(frozen=True)
class RelationProjection:
    id: str
    relation_type: str
    source_event_id: str
    created_at: str
    weight: float
    schema_version: int
    participants: tuple[RelationParticipantProjection, ...]


@dataclass(frozen=True)
class InvalidRelationProjection:
    relation_id: str
    relation_type: str
    source_event_id: str
    created_at: str
    error: str


@dataclass(frozen=True)
class RelationListProjection:
    app_home: str
    database_error: str | None
    target_type: str
    target_id: str
    limit: int
    returned_count: int
    invalid_relation_count: int
    relations: tuple[RelationProjection, ...]
    invalid_relations: tuple[InvalidRelationProjection, ...]


class RelationRegistryReader(Protocol):
    def list_relations(
        self,
        *,
        target_type: str,
        target_id: str,
        limit: int,
    ) -> RelationListProjection: ...
