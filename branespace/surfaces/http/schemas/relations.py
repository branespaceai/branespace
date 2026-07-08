from __future__ import annotations

from pydantic import BaseModel

from branespace.surfaces.http.contracts.relations import (
    InvalidRelationProjection,
    RelationListProjection,
    RelationParticipantProjection,
    RelationProjection,
)


class RelationParticipantResponse(BaseModel):
    role: str
    target_type: str
    target_id: str
    position: int

    @classmethod
    def from_projection(
        cls,
        participant: RelationParticipantProjection,
    ) -> RelationParticipantResponse:
        return cls(
            role=participant.role,
            target_type=participant.target_type,
            target_id=participant.target_id,
            position=participant.position,
        )


class RelationResponse(BaseModel):
    id: str
    relation_type: str
    source_event_id: str
    created_at: str
    weight: float
    schema_version: int
    participants: tuple[RelationParticipantResponse, ...]

    @classmethod
    def from_projection(cls, relation: RelationProjection) -> RelationResponse:
        return cls(
            id=relation.id,
            relation_type=relation.relation_type,
            source_event_id=relation.source_event_id,
            created_at=relation.created_at,
            weight=relation.weight,
            schema_version=relation.schema_version,
            participants=tuple(
                RelationParticipantResponse.from_projection(participant)
                for participant in relation.participants
            ),
        )


class InvalidRelationResponse(BaseModel):
    relation_id: str
    relation_type: str
    source_event_id: str
    created_at: str
    error: str

    @classmethod
    def from_projection(
        cls,
        relation: InvalidRelationProjection,
    ) -> InvalidRelationResponse:
        return cls(
            relation_id=relation.relation_id,
            relation_type=relation.relation_type,
            source_event_id=relation.source_event_id,
            created_at=relation.created_at,
            error=relation.error,
        )


class RelationListResponse(BaseModel):
    app_home: str
    database_error: str | None
    target_type: str
    target_id: str
    limit: int
    returned_count: int
    invalid_relation_count: int
    relations: tuple[RelationResponse, ...]
    invalid_relations: tuple[InvalidRelationResponse, ...]

    @classmethod
    def from_projection(cls, projection: RelationListProjection) -> RelationListResponse:
        return cls(
            app_home=projection.app_home,
            database_error=projection.database_error,
            target_type=projection.target_type,
            target_id=projection.target_id,
            limit=projection.limit,
            returned_count=projection.returned_count,
            invalid_relation_count=projection.invalid_relation_count,
            relations=tuple(
                RelationResponse.from_projection(relation) for relation in projection.relations
            ),
            invalid_relations=tuple(
                InvalidRelationResponse.from_projection(relation)
                for relation in projection.invalid_relations
            ),
        )
