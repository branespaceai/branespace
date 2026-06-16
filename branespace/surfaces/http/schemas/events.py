from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from branespace.kernel.domain.json_values import to_json_compatible
from branespace.surfaces.http.contracts.events import (
    EventListProjection,
    EventProjection,
)


class EventResponse(BaseModel):
    sequence: int
    id: str
    event_type: str
    actor_id: str | None
    source: str
    payload: dict[str, Any]
    created_at: str

    @classmethod
    def from_projection(cls, event: EventProjection) -> EventResponse:
        return cls(
            sequence=event.sequence,
            id=event.id,
            event_type=event.event_type,
            actor_id=event.actor_id,
            source=event.source,
            payload=plain_payload(event.payload),
            created_at=event.created_at,
        )


class EventListResponse(BaseModel):
    app_home: str
    database_error: str | None
    after_sequence: int
    limit: int
    returned_count: int
    events: tuple[EventResponse, ...]

    @classmethod
    def from_projection(cls, projection: EventListProjection) -> EventListResponse:
        return cls(
            app_home=projection.app_home,
            database_error=projection.database_error,
            after_sequence=projection.after_sequence,
            limit=projection.limit,
            returned_count=projection.returned_count,
            events=tuple(EventResponse.from_projection(event) for event in projection.events),
        )


def plain_payload(payload: Any) -> dict[str, Any]:
    compatible = to_json_compatible(payload)
    if not isinstance(compatible, dict):
        raise ValueError("event payload must be a JSON object.")
    return compatible
