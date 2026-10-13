"""Exact-session projection removal and scoped, reference-fenced cleanup."""

from typing import Protocol

from branespace.kernel.domain.agents.sessions.deletion import (
    AgentSessionDeletionProjection,
    ConversationDeletion,
    PendingAgentSessionContentDeletion,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.substrate.transactions import TransactionScope


class ConversationDeletionStore(Protocol):
    def get_owned(
        self, conversation_id: str, principal_scope: PrincipalScope
    ) -> ConversationDeletion | None: ...
    def record(self, deletion: ConversationDeletion, *, scope: TransactionScope) -> None: ...
    def terminal_turn_facts(
        self, conversation_id: str, *, scope: TransactionScope
    ) -> tuple[Event, ...]: ...
    def delete_archived_session(
        self, *, session_id: str, deletion_event_id: str, timestamp: str, scope: TransactionScope
    ) -> AgentSessionDeletionProjection: ...
    def pending_cleanup_authorities(
        self, *, scope: TransactionScope, limit: int = 100
    ) -> tuple[ConversationDeletion, ...]: ...
    def pending_cleanup_count(self, *, scope: TransactionScope) -> int: ...
    def list_pending_content_deletions(
        self, *, session_id: str | None = None, principal_scope: PrincipalScope, limit: int = 100
    ) -> tuple[PendingAgentSessionContentDeletion, ...]: ...
    def pending_content_deletion_count(
        self, *, session_id: str | None = None, principal_scope: PrincipalScope
    ) -> int: ...
    def require_cleanup_candidate(
        self, session_id: str, content_object_id: str, *, scope: TransactionScope
    ) -> None: ...

    def content_object_is_referenced(
        self, content_object_id: str, *, scope: TransactionScope
    ) -> bool: ...
    def finish_content_deletion(
        self, *, session_id: str, content_object_id: str, scope: TransactionScope
    ) -> None: ...
