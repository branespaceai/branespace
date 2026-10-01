from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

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
    asset_role: Literal["script", "style"]
    path: str
    size_bytes: int = Field(ge=1, le=4 * 1_024 * 1_024)
    content_digest: str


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
    conversation_id: str = Field(
        pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
    )
    result_id: str = Field(
        pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
    )
    source_binding_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    view: dict[str, Any]


class PluginViewAssetResponse(BaseModel):
    schema_version: int = 1
    declaring_plugin_id: str
    plugin_version: str
    view_type_id: str
    declaration_digest: str
    manifest_digest: str
    activation_lifecycle_revision: int
    runtime_artifact_revision: str
    asset_role: Literal["script", "style"]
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
