from __future__ import annotations

from pathlib import Path

from branespace.app.services.relations import RelationListResult, list_relations
from branespace.surfaces.http.contracts.relations import (
    InvalidRelationProjection,
    RelationListProjection,
    RelationParticipantProjection,
    RelationProjection,
)


class AppRelationRegistryReader:
    def __init__(self, *, app_home: Path) -> None:
        self._app_home = app_home

    def list_relations(
        self,
        *,
        target_type: str,
        target_id: str,
        limit: int,
    ) -> RelationListProjection:
        return relation_list_projection_from_result(
            list_relations(
                home=self._app_home,
                target_type=target_type,
                target_id=target_id,
                limit=limit,
            )
        )


def relation_list_projection_from_result(
    result: RelationListResult,
) -> RelationListProjection:
    return RelationListProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        target_type=result.target_type,
        target_id=result.target_id,
        limit=result.limit,
        returned_count=result.returned_count,
        invalid_relation_count=result.invalid_relation_count,
        relations=tuple(
            RelationProjection(
                id=relation.id,
                relation_type=relation.relation_type,
                source_event_id=relation.source_event_id,
                created_at=relation.created_at,
                weight=relation.weight,
                schema_version=relation.schema_version,
                participants=tuple(
                    RelationParticipantProjection(
                        role=participant.role,
                        target_type=participant.target_type,
                        target_id=participant.target_id,
                        position=participant.position,
                    )
                    for participant in relation.participants
                ),
            )
            for relation in result.relations
        ),
        invalid_relations=tuple(
            InvalidRelationProjection(
                relation_id=relation.relation_id,
                relation_type=relation.relation_type,
                source_event_id=relation.source_event_id,
                created_at=relation.created_at,
                error=relation.error,
            )
            for relation in result.invalid_relations
        ),
    )
