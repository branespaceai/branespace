from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from branespace.kernel.domain.json_values import to_json_compatible
from branespace.surfaces.http.contracts.settings import (
    SettingListProjection,
    SettingProjection,
)


class SettingResponse(BaseModel):
    scope_type: str
    scope_id: str
    key: str
    value: Any
    created_at: str
    updated_at: str

    @classmethod
    def from_projection(cls, setting: SettingProjection) -> SettingResponse:
        return cls(
            scope_type=setting.scope_type,
            scope_id=setting.scope_id,
            key=setting.key,
            value=to_json_compatible(setting.value),
            created_at=setting.created_at,
            updated_at=setting.updated_at,
        )


class SettingListResponse(BaseModel):
    app_home: str
    database_error: str | None
    scope_type: str
    scope_id: str
    limit: int
    returned_count: int
    settings: tuple[SettingResponse, ...]

    @classmethod
    def from_projection(cls, projection: SettingListProjection) -> SettingListResponse:
        return cls(
            app_home=projection.app_home,
            database_error=projection.database_error,
            scope_type=projection.scope_type,
            scope_id=projection.scope_id,
            limit=projection.limit,
            returned_count=projection.returned_count,
            settings=tuple(
                SettingResponse.from_projection(setting) for setting in projection.settings
            ),
        )
