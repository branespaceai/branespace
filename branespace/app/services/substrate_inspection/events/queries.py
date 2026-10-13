from __future__ import annotations

from pathlib import Path

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.substrate.events import EVENT_READ_FAILED_REASON, EventReadResult

from .dtos import EventListResult, EventResult, InvalidEventResult

DEFAULT_EVENT_LIMIT = 50
MAX_EVENT_LIMIT = 100


def list_events(
    *,
    home: Path | None,
    after_sequence: int = 0,
    limit: int = DEFAULT_EVENT_LIMIT,
    storage_provider: ConversationStorageProvider | None = None,
) -> EventListResult:
    app_home = resolve_home(home)
    normalized_after_sequence = validate_after_sequence(after_sequence)
    normalized_limit = validate_limit(limit)
    try:
        provider = (
            select_core_storage(app_home).conversation_storage()
            if storage_provider is None
            else storage_provider
        )
        with provider.session(readonly=True) as session, session.read_snapshot():
            event_results = session.events.read_results_after(
                after_sequence=normalized_after_sequence,
                limit=normalized_limit,
            )
        # Publish no partial read if snapshot or provider close fails.
    except Exception:
        return EventListResult(
            app_home=app_home,
            database_error=EVENT_READ_FAILED_REASON,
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
    if not 0 <= value < 2**63:
        raise ValueError("after_sequence must be between zero and 2**63 - 1.")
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
