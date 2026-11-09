"""Persistence used by an explicitly assigned direct model-only turn owner.

This deliberately does not expose global queue claiming or unrelated execution
profiles. Authority and node-attempt checks remain with the managed owner.
"""

from typing import Protocol

from branespace.kernel.domain.agents.routing.attempts import RoutingAttempt
from branespace.kernel.domain.agents.scheduling.records import Occurrence
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInput
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionRecord,
    AgentSessionTurnRecord,
    AgentSessionTurnState,
)
from branespace.kernel.ports.agents.pending_inputs import PendingInputHead
from branespace.kernel.ports.substrate.transactions import TransactionScope


class DirectConversationTurnStore(Protocol):
    def history_before(
        self,
        *,
        conversation_id: str,
        before_sequence: int | None,
        limit: int,
    ) -> tuple[AgentSessionTurnRecord, ...]: ...

    def insert_queued(
        self, record: AgentSessionTurnRecord, *, attachment_relation_ids: tuple[str, ...] = ()
    ) -> AgentSessionTurnRecord: ...
    def get(self, turn_id: str) -> AgentSessionTurnRecord | None: ...
    def latest_for_conversation(self, conversation_id: str) -> AgentSessionTurnRecord | None:
        """Read the latest canonical acceptance in any state; reject stale projections."""
        ...

    def active_for_conversation(self, conversation_id: str) -> AgentSessionTurnRecord | None: ...
    def get_session(self, conversation_id: str) -> AgentSessionRecord | None: ...
    def list_for_conversation(
        self, *, conversation_id: str, limit: int, after_sequence: int | None = None
    ) -> tuple[AgentSessionTurnRecord, ...]: ...
    def mark_running(
        self,
        *,
        turn_id: str,
        expected_revision: int,
        generation_id: str,
        event_id: str,
        event_sequence: int,
        timestamp: str,
    ) -> AgentSessionTurnRecord: ...
    def mark_cancellation_requested(
        self,
        *,
        turn_id: str,
        expected_revision: int,
        event_id: str,
        event_sequence: int,
        timestamp: str,
    ) -> AgentSessionTurnRecord: ...
    def mark_cancelled(
        self,
        *,
        scope: TransactionScope | None = None,
        turn_id: str,
        expected_revision: int,
        expected_state: AgentSessionTurnState,
        event_id: str,
        event_sequence: int,
        timestamp: str,
        agent_run_invocation_id: str | None = None,
        job_id: str | None = None,
        run_id: str | None = None,
        move_id: str | None = None,
    ) -> AgentSessionTurnRecord: ...
    def mark_terminal(
        self,
        *,
        scope: TransactionScope | None = None,
        turn_id: str,
        expected_revision: int,
        state: AgentSessionTurnState,
        expected_state: AgentSessionTurnState = AgentSessionTurnState.RUNNING,
        event_id: str,
        event_sequence: int,
        reason_code: str,
        reason: str,
        timestamp: str,
        agent_run_invocation_id: str | None,
        job_id: str | None,
        run_id: str | None,
        move_id: str | None,
        output_message_id: str | None = None,
        output_content_object_id: str | None = None,
    ) -> AgentSessionTurnRecord: ...


class DirectConversationIntakeGuard(Protocol):
    def require_scheduled_submission_available(
        self,
        occurrence: Occurrence,
        *,
        route: RoutingAttempt | None = None,
        scope: TransactionScope,
    ) -> None:
        """Admit one exact claimed occurrence and its optional dispatching route."""
        ...

    def require_routed_submission_available(
        self,
        route: RoutingAttempt,
        *,
        parent_input: PendingInput | None = None,
        scope: TransactionScope,
    ) -> None:
        """Revalidate the route, its proven personal parent and competing owners."""
        ...

    def require_pending_submission_available(
        self, head: PendingInputHead, *, scope: TransactionScope
    ) -> None:
        """Revalidate the exact managed head and all other intake ownership."""
        ...

    def require_direct_submission_available(
        self, conversation_id: str, idempotency_key: str, *, scope: TransactionScope
    ) -> None:
        """Reject incompatible intake ownership in the caller's writer transaction."""
        ...
