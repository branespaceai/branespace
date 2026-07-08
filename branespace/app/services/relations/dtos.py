from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RelationParticipantResult:
    role: str
    target_type: str
    target_id: str
    position: int


@dataclass(frozen=True)
class RelationResult:
    id: str
    relation_type: str
    source_event_id: str
    created_at: str
    weight: float
    schema_version: int
    participants: tuple[RelationParticipantResult, ...]


@dataclass(frozen=True)
class InvalidRelationResult:
    relation_id: str
    relation_type: str
    source_event_id: str
    created_at: str
    error: str


@dataclass(frozen=True)
class RelationListResult:
    app_home: Path
    database_error: str | None
    target_type: str
    target_id: str
    limit: int
    returned_count: int
    invalid_relation_count: int
    relations: tuple[RelationResult, ...]
    invalid_relations: tuple[InvalidRelationResult, ...]
