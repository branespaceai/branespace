from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from branespace.kernel.domain.json_values import to_json_compatible
from branespace.surfaces.http.contracts.plugin_settings import (
    PluginSettingsListProjection,
    PluginSettingsProjection,
)


class PluginSettingsReplaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_revision: str | None = Field(min_length=1, max_length=255)
    settings: dict[str, Any]


class PluginSettingsResponse(BaseModel):
    plugin_id: str
    plugin_version: str
    manifest_digest: str
    revision: str
    settings: dict[str, Any]
    created_at: str
    updated_at: str

    @classmethod
    def from_projection(
        cls,
        projection: PluginSettingsProjection,
    ) -> PluginSettingsResponse:
        return cls(
            plugin_id=projection.plugin_id,
            plugin_version=projection.plugin_version,
            manifest_digest=projection.manifest_digest,
            revision=projection.revision,
            settings=json_object(projection.settings),
            created_at=projection.created_at,
            updated_at=projection.updated_at,
        )


class PluginSettingsListResponse(BaseModel):
    limit: int
    returned_count: int
    snapshots: tuple[PluginSettingsResponse, ...]

    @classmethod
    def from_projection(
        cls,
        projection: PluginSettingsListProjection,
    ) -> PluginSettingsListResponse:
        return cls(
            limit=projection.limit,
            returned_count=projection.returned_count,
            snapshots=tuple(
                PluginSettingsResponse.from_projection(setting) for setting in projection.snapshots
            ),
        )


def json_object(value: Any) -> dict[str, Any]:
    compatible = to_json_compatible(value)
    if not isinstance(compatible, dict):
        raise ValueError("plugin settings must be a JSON object.")
    return compatible
