from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class EventResult:
    sequence: int
    id: str
    event_type: str
    actor_id: str | None
    source: str
    payload: Mapping[str, Any]
    created_at: str


@dataclass(frozen=True)
class InvalidEventResult:
    sequence: int
    event_id: str
    event_type: str
    created_at: str
    error: str


@dataclass(frozen=True)
class EventListResult:
    app_home: Path
    database_error: str | None
    after_sequence: int
    limit: int
    returned_count: int
    invalid_event_count: int
    events: tuple[EventResult, ...]
    invalid_events: tuple[InvalidEventResult, ...]
