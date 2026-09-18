from __future__ import annotations

from dataclasses import dataclass

from branespace.kernel.domain.substrate.branes import (
    Brane,
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.objects import StoredObject
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.branes.service import BraneRegistryService

CORE_ARTIFACT_BRANE_TYPE = "core.artifact"
CORE_ARTIFACT_VERSION_BRANE_TYPE = "core.artifact.version"
CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE = "core.artifact.has_version"
CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE = "core.artifact.has_content_object"


@dataclass(frozen=True, slots=True)
class RecordedArtifactGraph:
    artifact: Brane
    version: Brane
    artifact_version_relation: Relation
    version_content_relation: Relation


def record_artifact_graph_in_current_transaction(
    *,
    registry: BraneRegistryService,
    scope: TransactionScope,
    stored_object: StoredObject,
    actor_id: str | None,
) -> RecordedArtifactGraph:
    if type(stored_object) is not StoredObject:
        raise TypeError("stored_object must be exact StoredObject metadata.")
    artifact = registry.create_brane_in_current_transaction(
        scope=scope,
        brane_type=CORE_ARTIFACT_BRANE_TYPE,
        actor_id=actor_id,
    )
    version = registry.create_brane_in_current_transaction(
        scope=scope,
        brane_type=CORE_ARTIFACT_VERSION_BRANE_TYPE,
        actor_id=actor_id,
    )
    artifact_version = registry.create_relation_in_current_transaction(
        scope=scope,
        relation_type=CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
        participants=(
            RelationParticipant(
                role="artifact",
                target_type=RelationTargetType.BRANE,
                target_id=artifact.id,
                position=1,
            ),
            RelationParticipant(
                role="version",
                target_type=RelationTargetType.BRANE,
                target_id=version.id,
                position=2,
            ),
        ),
        actor_id=actor_id,
    )
    version_content = registry.create_relation_in_current_transaction(
        scope=scope,
        relation_type=CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
        participants=(
            RelationParticipant(
                role="version",
                target_type=RelationTargetType.BRANE,
                target_id=version.id,
                position=1,
            ),
            RelationParticipant(
                role="content",
                target_type=RelationTargetType.OBJECT,
                target_id=stored_object.object_id.value,
                position=2,
            ),
        ),
        actor_id=actor_id,
    )
    return RecordedArtifactGraph(
        artifact=artifact,
        version=version,
        artifact_version_relation=artifact_version,
        version_content_relation=version_content,
    )


__all__ = [
    "CORE_ARTIFACT_BRANE_TYPE",
    "CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE",
    "CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE",
    "CORE_ARTIFACT_VERSION_BRANE_TYPE",
    "RecordedArtifactGraph",
    "record_artifact_graph_in_current_transaction",
]
