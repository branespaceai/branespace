from __future__ import annotations

from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.events.store import (
    EventReadError,
    EventReadResult,
    read_event_results_after,
)
from branespace.kernel.domain.substrate.events import Event

from .dtos import EventListResult, EventResult, InvalidEventResult

DEFAULT_EVENT_LIMIT = 50
MAX_EVENT_LIMIT = 100


def list_events(
    *,
    home: Path | None,
    after_sequence: int = 0,
    limit: int = DEFAULT_EVENT_LIMIT,
) -> EventListResult:
    app_home = resolve_home(home)
    normalized_after_sequence = validate_after_sequence(after_sequence)
    normalized_limit = validate_limit(limit)
    db_path = database_path(app_home)

    if not db_path.is_file():
        return EventListResult(
            app_home=app_home,
            database_error="database missing",
            after_sequence=normalized_after_sequence,
            limit=normalized_limit,
            returned_count=0,
            invalid_event_count=0,
            events=(),
            invalid_events=(),
        )

    try:
        event_results = read_event_results_after(
            db_path,
            after_sequence=normalized_after_sequence,
            limit=normalized_limit,
        )
    except EventReadError as exc:
        return EventListResult(
            app_home=app_home,
            database_error=str(exc),
            after_sequence=normalized_after_sequence,
            limit=normalized_limit,
            returned_count=0,
            invalid_event_count=0,
            events=(),
            invalid_events=(),
        )

    valid_events = tuple(
        event_result(result.event) for result in event_results if result.event is not None
    )
    invalid_events = tuple(
        invalid_event_result(result) for result in event_results if result.event is None
    )
    return EventListResult(
        app_home=app_home,
        database_error=None,
        after_sequence=normalized_after_sequence,
        limit=normalized_limit,
        returned_count=len(valid_events),
        invalid_event_count=len(invalid_events),
        events=valid_events,
        invalid_events=invalid_events,
    )


def validate_after_sequence(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("after_sequence must be an integer.")
    if value < 0:
        raise ValueError("after_sequence must not be negative.")
    return value


def validate_limit(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("limit must be an integer.")
    if value < 1:
        raise ValueError("limit must be positive.")
    if value > MAX_EVENT_LIMIT:
        raise ValueError(f"limit must not exceed {MAX_EVENT_LIMIT}.")
    return value


def event_result(event: Event) -> EventResult:
    return EventResult(
        sequence=event.sequence,
        id=event.id,
        event_type=event.event_type,
        actor_id=event.actor_id,
        source=event.source,
        payload=event.payload,
        created_at=event.created_at,
    )


def invalid_event_result(result: EventReadResult) -> InvalidEventResult:
    return InvalidEventResult(
        sequence=result.sequence,
        event_id=result.event_id,
        event_type=result.event_type,
        created_at=result.created_at,
        error=result.error or "event row could not be materialized.",
    )
