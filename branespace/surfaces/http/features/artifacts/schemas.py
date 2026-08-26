from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from branespace.surfaces.http.features.artifacts.contracts import (
    ArtifactImportProjection,
    ArtifactImportRecordProjection,
)


class ArtifactImportMetadataRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    display_name: str
    media_type: str | None = None


class ArtifactImportRecordResponse(BaseModel):
    artifact_id: str
    version_id: str
    content_object_id: str
    content_size_bytes: int
    artifact_version_relation_id: str
    version_content_relation_id: str
    display_name: str
    media_type: str

    @classmethod
    def from_projection(
        cls,
        projection: ArtifactImportRecordProjection,
    ) -> ArtifactImportRecordResponse:
        return cls(
            artifact_id=projection.artifact_id,
            version_id=projection.version_id,
            content_object_id=projection.content_object_id,
            content_size_bytes=projection.content_size_bytes,
            artifact_version_relation_id=projection.artifact_version_relation_id,
            version_content_relation_id=projection.version_content_relation_id,
            display_name=projection.display_name,
            media_type=projection.media_type,
        )


class ArtifactImportResponse(BaseModel):
    command_name: str
    command_origin: str
    result_state: str
    result_reason: str
    idempotency_state: str | None
    idempotency_reason: str | None
    idempotency_record_state: str | None
    idempotency_failure_category: str | None
    idempotency_failure_reason: str | None
    artifact_id: str | None
    artifact: ArtifactImportRecordResponse | None

    @classmethod
    def from_projection(cls, projection: ArtifactImportProjection) -> ArtifactImportResponse:
        return cls(
            command_name=projection.command_name,
            command_origin=projection.command_origin,
            result_state=projection.result_state,
            result_reason=projection.result_reason,
            idempotency_state=projection.idempotency_state,
            idempotency_reason=projection.idempotency_reason,
            idempotency_record_state=projection.idempotency_record_state,
            idempotency_failure_category=projection.idempotency_failure_category,
            idempotency_failure_reason=projection.idempotency_failure_reason,
            artifact_id=projection.artifact_id,
            artifact=(
                ArtifactImportRecordResponse.from_projection(projection.artifact)
                if projection.artifact is not None
                else None
            ),
        )
