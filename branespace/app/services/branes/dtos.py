from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class BraneResult:
    id: str
    brane_type: str
    source_event_id: str
    created_at: str


@dataclass(frozen=True)
class BraneListResult:
    app_home: Path
    database_error: str | None
    limit: int
    returned_count: int
    branes: tuple[BraneResult, ...]
