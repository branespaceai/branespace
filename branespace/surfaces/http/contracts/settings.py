from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class SettingProjection:
    scope_type: str
    scope_id: str
    key: str
    value: Any
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class SettingListProjection:
    app_home: str
    database_error: str | None
    scope_type: str
    scope_id: str
    limit: int
    returned_count: int
    settings: tuple[SettingProjection, ...]


class SettingRegistryReader(Protocol):
    def list_settings(
        self,
        *,
        scope_type: str,
        scope_id: str,
        limit: int,
    ) -> SettingListProjection: ...
