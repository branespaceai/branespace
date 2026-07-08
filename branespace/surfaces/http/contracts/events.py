from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class EventProjection:
    sequence: int
    id: str
    event_type: str
    actor_id: str | None
    source: str
    payload: Mapping[str, Any]
    created_at: str


@dataclass(frozen=True)
class InvalidEventProjection:
    sequence: int
    event_id: str
    event_type: str
    created_at: str
    error: str


@dataclass(frozen=True)
class EventListProjection:
    app_home: str
    database_error: str | None
    after_sequence: int
    limit: int
    returned_count: int
    invalid_event_count: int
    events: tuple[EventProjection, ...]
    invalid_events: tuple[InvalidEventProjection, ...]


class EventLedgerReader(Protocol):
    def list_events(self, *, after_sequence: int, limit: int) -> EventListProjection: ...
