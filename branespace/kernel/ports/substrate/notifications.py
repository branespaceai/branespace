from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnRecord
from branespace.kernel.domain.extensions.runtime import Job
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.notifications import Notification, NotificationPage
from branespace.kernel.ports.memory.memory_revectorizations import (
    MemoryRevectorizeJobAuthorizationRecord,
)
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)


class NotificationRepository(Protocol):
    def require_ready(self) -> None: ...

    def get(self, notification_id: str) -> Notification | None: ...

    def publication_candidate(self, notification_id: str) -> Notification | None:
        self.require_ready()
        return self.get(notification_id)

    def unread_count(self) -> int: ...

    def list_page(
        self,
        *,
        limit: int = 50,
        before: str | None = None,
        include_dismissed: bool = False,
        attention_filter: str | None = None,
    ) -> NotificationPage: ...

    def put(self, notification: Notification, *, event: Event) -> None: ...


@dataclass(frozen=True, slots=True, repr=False)
class BackgroundWorkSource:
    """Owner facts for the Notification Center's read-only ongoing-work view."""

    key: str
    created_at: str
    turn: AgentSessionTurnRecord | None
    job: Job | None
    relevance: RelevanceHostProjectionCoordinationRecord | None
    memory: MemoryRevectorizeJobAuthorizationRecord | None
    run_id: str | None = None


@dataclass(frozen=True, slots=True, repr=False)
class BackgroundWorkSnapshot:
    sources: tuple[BackgroundWorkSource, ...]
    total_count: int
    has_more: bool
    observed_at: str


class BackgroundWorkReader(Protocol):
    def read_snapshot(
        self, *, limit: int, after: tuple[str, str] | None, authority_scope: str
    ) -> BackgroundWorkSnapshot:
        """Read personal work under canonical local identity in the caller's snapshot.

        Missing or foreign turn ownership rejects the view before counts and
        pagination. This is not a deployment-wide inventory of managed users.
        """
        ...
