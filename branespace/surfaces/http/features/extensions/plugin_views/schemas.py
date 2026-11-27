from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from branespace.kernel.domain.extensions.runtime_artifacts import MAX_RUNTIME_ARTIFACT_FILE_BYTES
from branespace.surfaces.http.features.extensions.plugin_views.contracts import (
    PluginViewAssetProjection,
    PluginViewTypeCatalogProjection,
)


class PluginViewAssetReadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    declaring_plugin_id: str
    plugin_version: str
    view_type_id: str
    declaration_digest: str
    manifest_digest: str
    activation_lifecycle_revision: int = Field(ge=1)
    runtime_artifact_revision: str
    asset_role: Literal["script", "style", "worker", "data"]
    resource_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
        pattern=r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$",
    )
    path: str
    size_bytes: int = Field(ge=0, le=MAX_RUNTIME_ARTIFACT_FILE_BYTES)
    content_digest: str

    @model_validator(mode="after")
    def resource_coordinate(self) -> PluginViewAssetReadRequest:
        if self.size_bytes == 0 and self.asset_role != "data":
            raise ValueError("Executable and stylesheet assets must not be empty.")
        if self.asset_role in ("worker", "data"):
            if self.resource_id is None:
                raise ValueError("Resource assets require resource_id.")
        elif "resource_id" in self.model_fields_set:
            raise ValueError("Entry assets cannot include resource_id.")
        if self.asset_role == "style" and self.size_bytes > 1_048_576:
            raise ValueError("Stylesheet asset exceeds its bound.")
        return self


class PluginViewOperationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    declaring_plugin_id: str
    plugin_version: str
    view_type_id: str
    declaration_digest: str
    manifest_digest: str
    activation_lifecycle_revision: int = Field(ge=1)
    runtime_artifact_revision: str
    operation_id: str = Field(min_length=1, max_length=255)
    action_id: str = Field(
        pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
    )
    payload: dict[str, Any]


class PluginViewTypeCatalogResponse(BaseModel):
    schema_version: int = 1
    view_types: tuple[dict[str, Any], ...]

    @classmethod
    def from_projection(
        cls,
        projection: PluginViewTypeCatalogProjection,
    ) -> PluginViewTypeCatalogResponse:
        return cls(view_types=tuple(dict(item) for item in projection.view_types))


class PluginViewToolResultReadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    include_record_labels: bool = False
    conversation_id: str = Field(
        pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
    )
    result_id: str = Field(
        pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
    )
    source_binding_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    view: dict[str, Any]


PreviewId = Annotated[
    str, Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
]


class FilePreviewOfferRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    conversation_id: PreviewId
    turn_ids: list[PreviewId] = Field(min_length=1, max_length=8)


class FilePreviewRenderer(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    declaring_plugin_id: str
    plugin_version: str
    view_type_id: str
    declaration_digest: str
    manifest_digest: str
    activation_lifecycle_revision: int = Field(ge=1)
    runtime_artifact_revision: str


class FilePreviewReadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    conversation_id: PreviewId
    turn_id: PreviewId
    version_id: PreviewId
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    view: FilePreviewRenderer


class PluginViewAssetResponse(BaseModel):
    schema_version: int = 1
    declaring_plugin_id: str
    plugin_version: str
    view_type_id: str
    declaration_digest: str
    manifest_digest: str
    activation_lifecycle_revision: int
    runtime_artifact_revision: str
    asset_role: Literal["script", "style", "worker", "data"]
    resource_id: str | None = None
    path: str
    size_bytes: int
    content_digest: str
    encoding: Literal["base64"] = "base64"
    bytes_base64: str

    @classmethod
    def from_projection(
        cls,
        projection: PluginViewAssetProjection,
    ) -> PluginViewAssetResponse:
        return cls(
            **{
                field: getattr(projection, field)
                for field in cls.model_fields
                if field not in {"schema_version", "encoding"}
            }
        )
