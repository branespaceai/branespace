"""Personal worker persistence, distinct from managed assigned-attempt custody."""

from dataclasses import dataclass
from types import NotImplementedType
from typing import Protocol

from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallenge,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionRecord,
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
    validate_timestamp,
    validate_uuid,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyScope,
    validate_idempotency_key,
)
from branespace.kernel.domain.governance.identity import (
    LocalIdentity,
    PrincipalScope,
    ResourceOwnership,
)
from branespace.kernel.domain.substrate.branes import Brane, Relation
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.message_content import message_content_payload_from_bytes
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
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


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolTurnConsentFacts:
    """Fresh pre-content facts in one owner; no consent or release decision."""

    rows: FunctionToolTurnRows
    identity: LocalIdentity
    history: CoreHistoryAdmission
    ownership: ResourceOwnership
    private_turns: tuple[AgentSessionTurnRecord, ...]
    branes: tuple[Brane | None, ...]
    brane_events: tuple[Event | None, ...]
    relations: tuple[tuple[Relation, ...], ...]
    relation_events: tuple[Event | None, ...]


class FunctionToolTurnStore(Protocol):
    """Conversation/Run binding participates in the consuming writer session."""

    def by_id(self, turn_id: str) -> FunctionToolTurnRows | None: ...

    def consent_facts(
        self, turn_id: str, *, caller_session: object,
    ) -> FunctionToolTurnConsentFacts | None | NotImplementedType:
        """Optional complete facts in this store's already active selected owner.

        Unsupported composition returns NotImplemented before any acquisition.
        The supplied calling session must be this store's exact selected owner.
        The caller keeps ordinary dispatch, actual content and later authority.
        Nothing is retained for another call or released before owner cleanup.
        """
        return NotImplemented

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


@dataclass(frozen=True, slots=True, repr=False)
class PersonalSubmissionRequest:
    """Detached inputs for the existing fresh local, attachment-free submission."""

    history: CoreHistoryAdmission
    principal: PrincipalScope
    conversation_id: str
    selection: AgentSessionTurnSelection
    execution_profile: str
    actor_id: str
    timestamp: str
    generation_id: str
    receipt_scope: CommandIdempotencyScope
    idempotency_key: str
    request_digest: str
    receipt_now: str
    expires_at: str
    content: bytes
    content_object_id: ObjectId
    graph_kinds: tuple[str, ...]

    def __post_init__(self):
        if (type(self.history) is not CoreHistoryAdmission or type(self.principal) is not PrincipalScope
                or type(self.selection) is not AgentSessionTurnSelection
                or type(self.receipt_scope) is not CommandIdempotencyScope
                or type(self.content) is not bytes or type(self.content_object_id) is not ObjectId
                or type(self.graph_kinds) is not tuple or len(self.graph_kinds) != 7
                or any(type(value) is not str or not value for value in self.graph_kinds)
                or self.receipt_scope.command_origin != "local.cli"):
            raise ValueError("Personal submission requires exact detached inputs.")
        for name in ("conversation_id", "generation_id"):
            value = getattr(self, name)
            if type(value) is not str or validate_uuid(name, value) != value:
                raise ValueError("Personal submission identifier is invalid.")
        for name in ("execution_profile", "actor_id", "timestamp", "idempotency_key",
                     "request_digest", "receipt_now", "expires_at"):
            if type(getattr(self, name)) is not str:
                raise ValueError("Personal submission scalar is not detached.")
        validate_timestamp(self.timestamp)
        validate_idempotency_key(self.idempotency_key)
        message_content_payload_from_bytes(self.content)
        if ObjectId.from_bytes(self.content) != self.content_object_id:
            raise ValueError("Personal submission content identity differs.")


@dataclass(frozen=True, slots=True, repr=False)
class PersonalSubmissionFacts:
    request: PersonalSubmissionRequest
    conversation: AgentSessionRecord | None
    active_turn: AgentSessionTurnRecord | None
    profile: object


@dataclass(frozen=True, slots=True, repr=False)
class PersonalSubmissionCommand:
    facts: PersonalSubmissionFacts


@dataclass(frozen=True, slots=True, repr=False)
class PersonalSubmissionResult:
    request: PersonalSubmissionRequest
    turn: AgentSessionTurnRecord


class PersonalSubmissionWriter(Protocol):
    """One fresh submission on its original admitted writer, never later authority."""

    def prepare(self, request: PersonalSubmissionRequest, *, scope: TransactionScope
                ) -> PersonalSubmissionFacts | NotImplementedType: ...

    def apply(self, command: PersonalSubmissionCommand, *, scope: TransactionScope
              ) -> PersonalSubmissionResult: ...
