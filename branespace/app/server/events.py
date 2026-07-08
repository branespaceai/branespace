from __future__ import annotations

from pathlib import Path

from branespace.app.services.events import EventListResult, list_events
from branespace.surfaces.http.contracts.events import (
    EventListProjection,
    EventProjection,
    InvalidEventProjection,
)


class AppEventLedgerReader:
    def __init__(self, *, app_home: Path) -> None:
        self._app_home = app_home

    def list_events(self, *, after_sequence: int, limit: int) -> EventListProjection:
        return event_list_projection_from_result(
            list_events(
                home=self._app_home,
                after_sequence=after_sequence,
                limit=limit,
            )
        )


def event_list_projection_from_result(result: EventListResult) -> EventListProjection:
    return EventListProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        after_sequence=result.after_sequence,
        limit=result.limit,
        returned_count=result.returned_count,
        invalid_event_count=result.invalid_event_count,
        events=tuple(
            EventProjection(
                sequence=event.sequence,
                id=event.id,
                event_type=event.event_type,
                actor_id=event.actor_id,
                source=event.source,
                payload=event.payload,
                created_at=event.created_at,
            )
            for event in result.events
        ),
        invalid_events=tuple(
            InvalidEventProjection(
                sequence=event.sequence,
                event_id=event.event_id,
                event_type=event.event_type,
                created_at=event.created_at,
                error=event.error,
            )
            for event in result.invalid_events
        ),
    )
