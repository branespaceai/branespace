from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class SettingResult:
    scope_type: str
    scope_id: str
    key: str
    value: Any
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class SettingListResult:
    app_home: Path
    database_error: str | None
    scope_type: str
    scope_id: str
    limit: int
    returned_count: int
    settings: tuple[SettingResult, ...]
