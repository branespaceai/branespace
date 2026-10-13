"""Routing configuration and canonical pre-execution receipt persistence."""

from typing import Protocol

from branespace.kernel.domain.agents.presets.routing_presets import RoutingProfileRecord
from branespace.kernel.domain.agents.routing.attempts import RoutingAttempt
from branespace.kernel.ports.substrate.transactions import TransactionScope


class RoutingProfileStore(Protocol):
    def get(self, profile_id: str) -> RoutingProfileRecord | None: ...

    def save(self, record: RoutingProfileRecord) -> None: ...

    def list_records(
        self, *, limit: int, after_profile_id: str | None, include_deleted: bool = False
    ) -> tuple[RoutingProfileRecord, ...]: ...

    def record_at_event(self, event_id: str) -> RoutingProfileRecord: ...

    def event_for_revision(self, profile_id: str, revision: str) -> tuple[str, int]: ...


class RoutingAttemptStore(Protocol):
    """Canonical facts and their exact projection in one coherent session.

    Reads reject missing or contradictory projections. Writes require this
    participant's exact active transaction; target acceptance and its submitted
    receipt must commit together. These facts alone grant no execution or access.
    """

    def get(self, attempt_id: str) -> RoutingAttempt | None: ...

    def by_request(self, digest: str) -> RoutingAttempt | None: ...

    def for_turn(self, turn_id: str) -> RoutingAttempt | None: ...

    def active_for_conversation(self, session_id: str) -> RoutingAttempt | None: ...

    def pending(self) -> tuple[RoutingAttempt, ...]:
        """At most 64 active receipts in canonical creation order."""
        ...

    def previous_submission(self, session_id: str) -> RoutingAttempt | None:
        """Most recently created submitted receipt for this conversation."""
        ...

    def reserve(
        self, record: RoutingAttempt, *, scope: TransactionScope
    ) -> tuple[RoutingAttempt, bool]: ...

    def advance(
        self, expected: RoutingAttempt, *, scope: TransactionScope, **changes
    ) -> RoutingAttempt: ...

    def require_target(
        self,
        *,
        attempt_id: str | None,
        session_id: str,
        family: str,
        preset_id: str,
        preset_revision: str,
        submitted_content_object_id: str,
        idempotency_key: str,
        scope: TransactionScope,
    ) -> RoutingAttempt | None: ...
