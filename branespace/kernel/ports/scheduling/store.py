"""Canonical recurring intent and occurrence persistence (ADR-172/175)."""

from typing import Protocol

from branespace.kernel.domain.agents.scheduling.records import Occurrence, Schedule
from branespace.kernel.ports.substrate.transactions import TransactionScope


class ScheduleStore(Protocol):
    def definition(self, definition_id: str) -> dict[str, str]: ...
    def definition_content(self, definition_id: str) -> dict:
        """Read typed schedule metadata and its exact captured execution command."""
        ...

    def definition_is_current(self, definition_id: str) -> bool:
        """Validate the definition and compare its canonical history with this session."""
        ...

    def save(
        self,
        schedule_id: str,
        content: bytes,
        *,
        state: str,
        next_at: str | None,
        previous: Schedule | None = None,
        scope: TransactionScope,
    ) -> Schedule:
        """Atomically retain the definition and publish its current schedule."""
        ...

    def get(self, schedule_id: str) -> Schedule | None: ...
    def occurrence(self, occurrence_id: str) -> Occurrence | None: ...
    def list(self) -> tuple[Schedule, ...]: ...
    def occurrences(
        self,
        schedule_id: str | None = None,
        *,
        active: bool = False,
        limit: int = 100,
        turn_id: str | None = None,
    ) -> tuple[Occurrence, ...]: ...
    def put(
        self,
        value: Schedule | Occurrence,
        *,
        previous: Schedule | Occurrence | None = None,
        scope: TransactionScope,
    ) -> Schedule | Occurrence: ...
    def link_submission(
        self, session_id: str, key: str, turn_id: str, *, scope: TransactionScope
    ) -> None: ...
    def conversation_deleted(self, session_id: str) -> bool:
        """Validate the retained target and return its deletion status."""
        ...

    def retire_conversation(
        self, session_id: str, deletion_event_id: str, *, scope: TransactionScope
    ) -> None:
        """Retire exact references inside the authorized conversation deletion writer."""
        ...

    def rebuild(self, *, scope: TransactionScope) -> None:
        """Rebuild only projections from validated canonical facts in the exact writer."""
        ...
