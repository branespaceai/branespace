from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from branespace.kernel.domain.substrate.events import (
    Event,
    require_non_empty,
    validate_event_payload,
    validate_optional_actor_id,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like, to_json_compatible
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission

EventHandler = Callable[[Event], None]


class EventReadError(RuntimeError):
    """Content-free failure to read the event ledger."""


EVENT_READ_FAILED_REASON = "event ledger could not be read."


@dataclass(frozen=True, slots=True)
class EventReadWindow:
    """One bounded, append-ordered event selection; correlations are exact strings.

    A batch retains a separate result for every window, including repeats and
    empty results. It runs in its caller's snapshot or writer, grants no authority,
    and must observe writes made before a later call in the same transaction.
    """

    event_types: tuple[str, ...]
    limit: int
    move_id: str | None = None
    invocation_id: str | None = None
    job_id: str | None = None
    run_id: str | None = None
    operation_id: str | None = None
    parent_operation_id: str | None = None
    capability_name: str | None = None
    after_sequence: int | None = None
    agent_run_invocation_id: str | None = None
    child_model_invocation_id: str | None = None
    relation_type: str | None = None
    turn_id: str | None = None
    source_id: str | None = None
    plugin_id: str | None = None

    def __post_init__(self):
        if type(self.event_types) is not tuple or len(self.event_types) > 32:
            raise ValueError("Event window requires at most 32 event types.")
        if type(self.limit) is not int or not 1 <= self.limit <= 256:
            raise ValueError("Event window limit is invalid.")
        for value in self.event_types:
            if type(value) is not str:
                raise ValueError("Event window type is invalid.")
            require_non_empty("event_type", value)
        for field in (
            "move_id",
            "invocation_id",
            "job_id",
            "run_id",
            "operation_id",
            "parent_operation_id",
            "capability_name",
            "agent_run_invocation_id",
            "child_model_invocation_id",
            "relation_type",
            "turn_id",
            "source_id",
            "plugin_id",
        ):
            value = getattr(self, field)
            if value is not None:
                if type(value) is not str:
                    raise ValueError("Event window correlation is invalid.")
                require_non_empty(field, value)
        if self.after_sequence is not None and (
            type(self.after_sequence) is not int or not 0 <= self.after_sequence < 2**63
        ):
            raise ValueError("Event window sequence boundary is invalid.")


@dataclass(frozen=True, slots=True)
class CanonicalEventAppend:
    """One detached append in an already captured history; no effect authority.

    The selected adapter returns its exact event after acknowledged commit and
    confirmed scope cleanup, without a second database read. Provisional values
    cannot escape before commit. This command contains no callback or transaction
    owner and never authorizes replay after uncertainty or cleanup failure.
    """

    expected_history: CoreHistoryAdmission
    event_type: str
    actor_id: str | None
    source: str
    payload: Mapping[str, Any]

    def __post_init__(self):
        if type(self.expected_history) is not CoreHistoryAdmission:
            raise ValueError("Canonical event append requires captured history.")
        event_type = str.__str__(require_non_empty("event_type", self.event_type))
        source = str.__str__(require_non_empty("source", self.source))
        actor = validate_optional_actor_id(self.actor_id)
        payload = to_json_compatible(self.payload)
        validate_event_payload(event_type, source, payload)
        object.__setattr__(self, "event_type", event_type)
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "actor_id", None if actor is None else str.__str__(actor))
        object.__setattr__(self, "payload", freeze_json_like(payload))


@dataclass(frozen=True)
class EventReadResult:
    """One bounded ledger row, preserving metadata when its payload is invalid."""

    sequence: int
    event_id: str
    event_type: str
    created_at: str
    event: Event | None
    error: str | None


class EventAppender(Protocol):
    def append(
        self,
        *,
        event_type: str,
        actor_id: str | None,
        source: str,
        payload: Mapping[str, Any],
    ) -> Event: ...


class EventPublisher(Protocol):
    def publish(self, event: Event) -> None: ...


class EventBus(EventPublisher, Protocol):
    def subscribe(self, event_type: str, handler: EventHandler) -> None: ...
