from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class ArtifactImportRejected(ValueError):
    pass


class ArtifactImportUnavailable(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class ArtifactImportRecordProjection:
    artifact_id: str
    version_id: str
    content_object_id: str
    content_size_bytes: int
    artifact_version_relation_id: str
    version_content_relation_id: str
    display_name: str
    media_type: str


@dataclass(frozen=True, slots=True)
class ArtifactImportProjection:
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
    artifact: ArtifactImportRecordProjection | None


class ArtifactImportEndpoint(Protocol):
    def import_artifact(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        content: bytes,
        display_name: str,
        media_type: str | None,
    ) -> ArtifactImportProjection: ...
