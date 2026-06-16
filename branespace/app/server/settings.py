from __future__ import annotations

from pathlib import Path

from branespace.app.services.settings import SettingListResult, list_settings
from branespace.surfaces.http.contracts.settings import (
    SettingListProjection,
    SettingProjection,
)


class AppSettingRegistryReader:
    def __init__(self, *, app_home: Path) -> None:
        self._app_home = app_home

    def list_settings(
        self,
        *,
        scope_type: str,
        scope_id: str,
        limit: int,
    ) -> SettingListProjection:
        return setting_list_projection_from_result(
            list_settings(
                home=self._app_home,
                scope_type=scope_type,
                scope_id=scope_id,
                limit=limit,
            )
        )


def setting_list_projection_from_result(
    result: SettingListResult,
) -> SettingListProjection:
    return SettingListProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        scope_type=result.scope_type,
        scope_id=result.scope_id,
        limit=result.limit,
        returned_count=result.returned_count,
        settings=tuple(
            SettingProjection(
                scope_type=setting.scope_type,
                scope_id=setting.scope_id,
                key=setting.key,
                value=setting.value,
                created_at=setting.created_at,
                updated_at=setting.updated_at,
            )
            for setting in result.settings
        ),
    )
