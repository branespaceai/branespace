from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class BraneProjection:
    id: str
    brane_type: str
    source_event_id: str
    created_at: str


@dataclass(frozen=True)
class BraneListProjection:
    app_home: str
    database_error: str | None
    limit: int
    returned_count: int
    branes: tuple[BraneProjection, ...]


class BraneRegistryReader(Protocol):
    def list_branes(self, *, limit: int) -> BraneListProjection: ...
