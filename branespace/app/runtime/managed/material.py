"""Bounded managed artifact wire values; neither bytes nor receipts grant execution."""

import json
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from branespace.app.services.artifacts.commands import (
    MAX_ARTIFACT_CONTENT_BYTES,
    validate_artifact_content,
    validate_artifact_display_name,
    validate_artifact_media_type,
)

CONTENT_TYPE = "application/vnd.branespace.artifact-import.v1"


class ArtifactMaterial(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)
    artifact_id: str
    version_id: str
    content_object_id: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    content_size_bytes: Annotated[int, Field(ge=0, le=MAX_ARTIFACT_CONTENT_BYTES)]

    @field_validator("artifact_id", "version_id")
    @classmethod
    def identity(cls, value):
        if str(UUID(value)) != value:
            raise ValueError("Invalid artifact identity.")
        return value


class ArtifactImported(BaseModel):
    model_config = ArtifactMaterial.model_config
    artifact: ArtifactMaterial
    duplicate: bool


class ArtifactImportInspection(BaseModel):
    model_config = ArtifactMaterial.model_config
    operation_id: str
    state: Annotated[str, Field(pattern=r"^(confirmed|unresolved)$")]
    artifact: ArtifactMaterial | None

    @model_validator(mode="after")
    def correlation(self):
        ArtifactMaterial.identity(self.operation_id)
        if (self.state == "confirmed") != (self.artifact is not None):
            raise ValueError("Invalid import inspection.")
        return self


def import_envelope(content, display_name, media_type):
    content = validate_artifact_content(content)
    metadata = json.dumps(
        {
            "display_name": validate_artifact_display_name(display_name),
            "media_type": validate_artifact_media_type(media_type),
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    if not 1 <= len(metadata) <= 4096:
        raise ValueError("Invalid artifact metadata.")
    return len(metadata).to_bytes(4, "big") + metadata + content
