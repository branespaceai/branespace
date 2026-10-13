"""Personal worker persistence, distinct from managed assigned-attempt custody."""

from dataclasses import dataclass
from typing import Protocol

from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallenge,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnRecord
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.branes import Brane, Relation
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.substrate.transactions import TransactionScope


class PersonalTurnStore(Protocol):
    """Every operation proves the selected home binding and private ownership.

    Profiles partition admitted host workers; they do not grant authority. Reads
    may own a snapshot, while mutations require the caller's exact writer scope.
    Unsupported, foreign, stale or incomplete canonical facts fail closed.
    """

    def get(
        self,
        turn_id: str,
        *,
        principal_scope: PrincipalScope,
        allowed_profiles: tuple[str, ...],
        scope: TransactionScope | None = None,
    ) -> AgentSessionTurnRecord | None: ...

    def require_personal_turn(
        self,
        turn_id: str,
        *,
        principal_scope: PrincipalScope,
        allowed_profiles: tuple[str, ...],
        scope: TransactionScope | None = None,
    ) -> AgentSessionTurnRecord: ...

    def next_queued(
        self,
        *,
        principal_scope: PrincipalScope,
        allowed_profiles: tuple[str, ...],
        scope: TransactionScope | None = None,
    ) -> AgentSessionTurnRecord | None: ...

    def list_running(
        self,
        *,
        principal_scope: PrincipalScope,
        allowed_profiles: tuple[str, ...],
        limit: int,
        scope: TransactionScope | None = None,
    ) -> tuple[AgentSessionTurnRecord, ...]: ...

    def list_interrupted_remote_turns(
        self,
        *,
        principal_scope: PrincipalScope,
        allowed_profiles: tuple[str, ...],
        limit: int,
        scope: TransactionScope,
    ) -> tuple[AgentSessionTurnRecord, ...]:
        """Read retained remote work during personal-host startup recovery.

        The host calls this before admitting new channel work. Canonical private
        ownership and history must still hold; current route grants are not
        required to record an unknown outcome. This grants no dispatch authority.
        """
        ...

    def active_for_conversation(
        self,
        conversation_id: str,
        *,
        principal_scope: PrincipalScope,
        allowed_profiles: tuple[str, ...],
        scope: TransactionScope | None = None,
    ) -> AgentSessionTurnRecord | None:
        """Keep the conversation busy fence across every execution profile."""
        ...

    def history_before(
        self,
        *,
        conversation_id: str,
        before_sequence: int | None,
        limit: int,
        principal_scope: PrincipalScope,
        allowed_profiles: tuple[str, ...],
        scope: TransactionScope | None = None,
    ) -> tuple[AgentSessionTurnRecord, ...]: ...

    def list_for_conversation(
        self,
        *,
        conversation_id: str,
        limit: int,
        principal_scope: PrincipalScope,
        allowed_profiles: tuple[str, ...],
        after_sequence: int | None = None,
        scope: TransactionScope | None = None,
    ) -> tuple[AgentSessionTurnRecord, ...]: ...

    def insert_queued(
        self,
        record: AgentSessionTurnRecord,
        *,
        principal_scope: PrincipalScope,
        allowed_profiles: tuple[str, ...],
        scope: TransactionScope,
        attachment_relation_ids: tuple[str, ...] = (),
    ) -> AgentSessionTurnRecord: ...

    def first_appearance_attachment_versions(
        self,
        record: AgentSessionTurnRecord,
        *,
        principal_scope: PrincipalScope,
        allowed_profiles: tuple[str, ...],
        scope: TransactionScope | None = None,
    ) -> frozenset[str]:
        """Return exact sealed inputs without earlier origins in this conversation."""
        ...

    def mark_running(
        self,
        *,
        principal_scope: PrincipalScope,
        allowed_profiles: tuple[str, ...],
        scope: TransactionScope,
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
        principal_scope: PrincipalScope,
        allowed_profiles: tuple[str, ...],
        scope: TransactionScope,
        turn_id: str,
        expected_revision: int,
        event_id: str,
        event_sequence: int,
        timestamp: str,
    ) -> AgentSessionTurnRecord: ...

    def mark_cancelled(
        self,
        *,
        principal_scope: PrincipalScope,
        allowed_profiles: tuple[str, ...],
        scope: TransactionScope,
        **transition,
    ) -> AgentSessionTurnRecord: ...

    def mark_terminal(
        self,
        *,
        principal_scope: PrincipalScope,
        allowed_profiles: tuple[str, ...],
        scope: TransactionScope,
        **transition,
    ) -> AgentSessionTurnRecord: ...


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolTurnRows:
    """Bounded canonical facts; reading them alone grants no execution authority."""

    turn: AgentSessionTurnRecord
    brane: Brane
    brane_event: Event
    lifecycle: tuple[Event, ...]
    relations: tuple[Relation, ...]
    relation_events: tuple[Event, ...]
    challenge: SequentialRunSupervisedChallenge | None = None


class FunctionToolTurnStore(Protocol):
    """Conversation/Run binding participates in the consuming writer session."""

    def by_id(self, turn_id: str) -> FunctionToolTurnRows | None: ...

    def for_run(self, *, job_id: str, run_id: str) -> FunctionToolTurnRows | None:
        """Unique turn across canonical facts, relations and mutable projection."""
        ...

    def context_events(self, turn_id: str) -> tuple[Event, ...]: ...

    def mark_run_bound(
        self,
        *,
        scope: TransactionScope,
        expected: AgentSessionTurnRecord,
        payload,
        event_id: str,
        event_sequence: int,
        timestamp: str,
    ) -> AgentSessionTurnRecord: ...
