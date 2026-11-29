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
from branespace.kernel.ports.substrate.transactions import TransactionScope

EventHandler = Callable[[Event], None]


class EventReadError(RuntimeError):
    """Content-free failure to read the event ledger."""


EVENT_READ_FAILED_REASON = "event ledger could not be read."


@dataclass(frozen=True, slots=True)
class EventReadWindow:
    """One bounded, append-ordered event selection; correlations are exact strings.

    A batch retains a separate result for every window, including repeats and
    empty results. A latest window returns the newest matching rows in append order.
    It runs in its caller's snapshot or writer, grants no authority,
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
    connection_type_id: str | None = None
    latest: bool = False

    def __post_init__(self):
        if type(self.latest) is not bool:
            raise ValueError("Event window direction is invalid.")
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
            "connection_type_id",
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


class ConversationEventStore(EventAppender, Protocol):
    def append_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        event_type: str,
        actor_id: str | None,
        source: str,
        payload: Mapping[str, Any],
    ) -> Event:
        """Append one canonical fact as an owned command within the exact supplied writer."""
        ...

    def head_sequence(self) -> int:
        """Latest visible event sequence in the caller's snapshot, or zero if empty."""
        ...

    def read_results_after(
        self, *, after_sequence: int, limit: int, event_type: str | None = None
    ) -> tuple[EventReadResult, ...]:
        """Read at most 100 append-ordered rows, including invalid-row diagnostics."""
        ...

    def get_event(self, event_id: str) -> Event | None: ...

    def get_events(self, event_ids: tuple[str, ...]) -> tuple[Event | None, ...]:
        """Aligned exact-ID rows in the caller's snapshot/writer, in fixed native chunks.

        Missing IDs remain None, duplicate inputs retain every position, and
        existing Event decoding failures remain errors. No total-history cap,
        canonical-row deduplication, authorization or retained cache is implied.
        """
        ...

    def read_event_windows(
        self, windows: tuple[EventReadWindow, ...]
    ) -> tuple[tuple[Event, ...], ...]:
        """Aligned bounded windows in this owner; fixed chunks, no acquisition/cache."""
        ...

    def get_event_at_sequence(self, sequence: int) -> Event | None: ...

    def list_events(self) -> tuple[Event, ...]: ...

    def read_context_record_window(
        self, *, namespace: str, event_type: str, before_sequence: int | None = None
    ) -> tuple[Event, ...]:
        """At most 33 newest canonical generation/selection records in this snapshot.

        Namespace is only a metadata selector. Readers verify complete ancestry;
        this query grants no source, history or model-disclosure authority.
        """
        ...

    def read_latest_correlated_events(
        self, *, parent_operation_id: str, event_type: str, limit: int
    ) -> tuple[Event, ...]:
        """At most 32 newest events matching an exact parent_operation_id and event_type."""
        ...

    def list_events_by_type(
        self,
        *,
        event_types: tuple[str, ...],
        limit: int | None = None,
        move_id: str | None = None,
        invocation_id: str | None = None,
        job_id: str | None = None,
        run_id: str | None = None,
        operation_id: str | None = None,
        parent_operation_id: str | None = None,
        capability_name: str | None = None,
        after_sequence: int | None = None,
    ) -> tuple[Event, ...]:
        """Append-ordered facts; supplied correlations match exact JSON strings before LIMIT."""
        ...

    def list_events_for_job_or_run(self, *, job_id: str, run_id: str) -> tuple[Event, ...]:
        """Complete append-ordered history with exact string correlation IDs."""
        ...

    def list_events_for_run_by_type(
        self, *, run_id: str, event_type: str, limit: int, operation_id: str | None = None
    ) -> tuple[Event, ...]:
        """Bounded append-ordered facts; exact Run/operation strings filter before LIMIT."""
        ...


class EventPublisher(Protocol):
    def publish(self, event: Event) -> None: ...


class EventBus(EventPublisher, Protocol):
    def subscribe(self, event_type: str, handler: EventHandler) -> None: ...
