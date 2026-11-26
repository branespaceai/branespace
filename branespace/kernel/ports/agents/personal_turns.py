"""Private conversation metadata and workers, distinct from managed attempt custody."""

from dataclasses import dataclass
from types import NotImplementedType
from typing import Literal, Protocol

from branespace.kernel.domain.agents.scheduling.collections import ScheduleWorkAvailability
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
from branespace.kernel.domain.model_context.budgets import ModelContextTarget
from branespace.kernel.domain.substrate.branes import Brane, Relation, RelationDraft
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.message_content import message_content_payload_from_bytes
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionScope


@dataclass(frozen=True, slots=True)
class PersonalConversationRead:
    """Coordinates for the private metadata and queue or turn read that opens an operation."""

    conversation_id: str
    turn_id: str | None = None
    queue: str | None = None
    input_id: str | None = None
    model_preset_id: str | None = None
    routing_attempt_id: str | None = None
    selection_history: bool = False

    def __post_init__(self):
        validate_uuid("conversation_id", self.conversation_id)
        if self.turn_id is not None:
            validate_uuid("turn_id", self.turn_id)
        if self.input_id is not None:
            validate_uuid("input_id", self.input_id)
        if self.routing_attempt_id is not None:
            validate_uuid("routing_attempt_id", self.routing_attempt_id)
        if (
            type(self.selection_history) is not bool
            or self.selection_history
            and self.turn_id is None
            or self.queue not in (None, "inventory", "claim", "submission", "preparation")
            or self.turn_id is not None
            and self.queue is not None
            or self.queue == "claim"
            and self.input_id is not None
            or self.input_id is not None
            and self.queue is None
            and self.turn_id is None
            or self.routing_attempt_id is not None
            and self.queue != "preparation"
        ):
            raise ValueError("Private conversation read has incompatible selectors.")


@dataclass(frozen=True, slots=True, repr=False)
class PersonalTurnMessage:
    """The complete message graph ready at acceptance or answer publication."""

    message_id: str
    parent: tuple[str, str]
    nodes: tuple[tuple[str, str], ...]
    relations: tuple[RelationDraft, ...]
    schema: str
    content: bytes
    preceding_relations: tuple[RelationDraft, ...] = ()
    preceding_actor_id: str | None = None
    required_branes: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True, repr=False)
class PersonalTurnViewFacts:
    """Private transcript facts acquired together for one local turn inspection."""

    turn: AgentSessionTurnRecord
    session: AgentSessionRecord
    principal: PrincipalScope
    branes: tuple[Brane, ...]
    relations: tuple[Relation, ...]
    bodies: tuple[tuple[str, str, bytes], ...]
    latest_turn_event: Event
    context_start: Event | None
    context_status: tuple[Event, ...]


class ConversationMetadataStore(Protocol):
    def read_first_submission_content(
        self,
        principal_scope: PrincipalScope,
        *,
        conversation_ids: tuple[str, ...],
        max_bytes: int,
    ) -> tuple[bytes | None, ...]:
        """Exact first submitted bodies for up to 101 unique private conversations.

        Call inside the admitted coherent read. Results retain input order and
        bounded exact content custody. An absent, corrupt or oversized source
        returns None for that item. This does not audit later turn execution.
        """
        ...

    def read_context_operation_candidates(
        self,
        *,
        conversation_id: str,
        model_target: ModelContextTarget,
        compaction_provider_id: str,
        compaction_revision: str | None,
        profile_revision: str,
        before_sequence: int | None = None,
        limit: int = 100,
        prefer_summary_candidates: bool = False,
    ) -> tuple[Event, ...]:
        """Exact binding candidates, newest first, in the caller's coherent snapshot.

        Typed coordinates filter before the 1..100 event page. A supplied positive
        cursor excludes its sequence and newer facts. Source, actor and other
        payload validity never suppress a matching candidate. The consumer must
        prove canonical operation, generation and source custody before reuse.
        The optional summary hint permits omitting operations with no potentially
        reusable summary unit. It uses unit membership, including inherited
        summaries, not a generation's new-summary count. Ambiguous/malformed
        matching evidence remains a candidate. An adapter may return the original
        superset. This is never reuse authority.
        """
        ...

    def corpus_revision_watermarks(
        self,
        *,
        event_types: tuple[str, ...],
        feedback_event_type: str,
        projection_job_type: str,
    ) -> tuple[int, int]:
        """Coherent (overall, non-feedback) event watermarks for presentation invalidation.

        Non-feedback includes the supplied event types and kernel runtime Job
        creation/state facts for the supplied projection Job type. Feedback
        contributes only to overall. Empty populations have watermark zero.
        """
        ...

    def latest_metadata_events(self, conversation_id: str) -> tuple[Event, ...]: ...

    def private_message_relation_ids(
        self,
        principal_scope: PrincipalScope,
        *,
        event_id: str,
        relation_type: str,
        limit: int,
    ) -> tuple[str, ...]:
        """Scope message-to-event candidates before LIMIT, ordered by creation and ID.

        The caller must validate canonical relation and parent facts before disclosure.
        """
        ...

    def update_session_metadata(
        self,
        *,
        conversation_id: str,
        expected_revision: int,
        title_override: str | None,
        archived: bool,
        event_id: str,
        event_sequence: int,
        timestamp: str,
    ) -> AgentSessionRecord: ...

    def insert_session_metadata(
        self,
        *,
        conversation_id: str,
        source_event_id: str,
        source_event_sequence: int,
        timestamp: str,
    ) -> AgentSessionRecord: ...

    def get_session(self, conversation_id: str) -> AgentSessionRecord | None: ...

    def list_sessions(
        self, *, limit: int, include_archived: bool = False
    ) -> tuple[AgentSessionRecord, ...]: ...

    def get_private_session(
        self, conversation_id: str, principal_scope: PrincipalScope
    ) -> AgentSessionRecord | None: ...

    def get_private_session_for_turn(self, conversation_id, principal_scope, turn_id):
        """The next turn getter may use the facts read under this conversation's owner."""
        return self.get_private_session(conversation_id, principal_scope)

    def get_private_terminal_notice(
        self, conversation_id, principal_scope, turn_id, *, turns, events
    ):
        """Return the private turn and its current event in the publishing transaction."""
        return NotImplemented

    def list_private_sessions(
        self,
        principal_scope: PrincipalScope,
        *,
        limit: int,
        include_archived: bool = False,
        order_by: Literal["updated_desc", "created_asc"] = "updated_desc",
    ) -> tuple[AgentSessionRecord, ...]:
        """Scope before LIMIT; exact IDs break timestamp ties in the selected direction."""
        ...


@dataclass(frozen=True, slots=True)
class AgentWorkAvailability:
    """One polling cycle's hints; never work selection, claims, or authority."""

    pending_inputs: bool
    queued_turns: bool
    schedules: ScheduleWorkAvailability
    change_clock: tuple[int, ...] | None = None
    next_due_at: str | None = None
    pending_revision: int | None = None
    relevance_revision: tuple[int, ...] | None = None
    queued_revision: int | None = None
    pending_session: str | None = None

    def __post_init__(self):
        if (
            type(self.pending_inputs) is not bool
            or type(self.queued_turns) is not bool
            or type(self.schedules) is not ScheduleWorkAvailability
            or (
                self.change_clock is not None
                and (
                    type(self.change_clock) is not tuple
                    or not self.change_clock
                    or any(type(v) is not int or v < 0 for v in self.change_clock)
                )
            )
        ):
            raise CoreStorageUnavailable("Agent work availability is malformed.")
        if self.next_due_at is not None:
            from branespace.kernel.domain.agents.scheduling.contract import utc_time

            utc_time(self.next_due_at)
        if self.pending_revision is not None and (
            type(self.pending_revision) is not int or self.pending_revision < 0
        ):
            raise CoreStorageUnavailable("Pending work revision is malformed.")
        if self.pending_session is not None:
            from branespace.kernel.domain.agents.sessions.session_turns import validate_uuid

            validate_uuid("pending_session", self.pending_session)
            if not self.pending_inputs:
                raise CoreStorageUnavailable("Pending session hint contradicts availability.")
        if self.queued_revision is not None and (
            type(self.queued_revision) is not int or self.queued_revision < 0
        ):
            raise CoreStorageUnavailable("Queued work revision is malformed.")
        if self.relevance_revision is not None and (
            type(self.relevance_revision) is not tuple
            or len(self.relevance_revision) != 3
            or any(type(value) is not int or value < 0 for value in self.relevance_revision)
        ):
            raise CoreStorageUnavailable("Relevance work revision is malformed.")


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

    def get_many(
        self,
        turn_ids: tuple[str, ...],
        *,
        conversation_id: str,
        principal_scope: PrincipalScope,
        allowed_profiles: tuple[str, ...],
        scope: TransactionScope | None = None,
    ) -> tuple[AgentSessionTurnRecord | None, ...]:
        """At most 101 exact turns under one fresh private-conversation proof.

        Preserve input order, duplicates, missing rows and full canonical
        validation. All native work belongs to the same snapshot or writer.
        """
        ...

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

    def queued_for_claim(
        self,
        *,
        principal_scope: PrincipalScope,
        allowed_profiles: tuple[str, ...],
        scope: TransactionScope,
    ) -> tuple[AgentSessionTurnRecord | None, bool]:
        """Select work in the claim writer. Further eligible work is a scheduling hint."""
        ...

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

    def append_transition(
        self,
        events,
        previous,
        fields,
        timestamp,
        *,
        reason,
        principal_scope,
        allowed_profiles,
        scope,
    ):
        """Advance an exact owned revision with its canonical event and return the persisted turn."""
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

    def observed_context_selection(self, turn_id: str, *, caller_session):
        """Return the current operation's selection events and checkpoint ancestry when already acquired."""
        return NotImplemented

    def consent_facts_for_claim(
        self, turn_id: str, *, caller_session, claimed: AgentSessionTurnRecord, grants=()
    ):
        """Use the claimed turn as query selectors and validate the fresh turn in the same acquisition."""
        return NotImplemented

    def consent_facts(
        self,
        turn_id: str,
        *,
        caller_session: object,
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
        if (
            type(self.history) is not CoreHistoryAdmission
            or type(self.principal) is not PrincipalScope
            or type(self.selection) is not AgentSessionTurnSelection
            or type(self.receipt_scope) is not CommandIdempotencyScope
            or type(self.content) is not bytes
            or type(self.content_object_id) is not ObjectId
            or type(self.graph_kinds) is not tuple
            or len(self.graph_kinds) != 7
            or any(type(value) is not str or not value for value in self.graph_kinds)
            or self.receipt_scope.command_origin != "local.cli"
        ):
            raise ValueError("Personal submission requires exact detached inputs.")
        for name in ("conversation_id", "generation_id"):
            value = getattr(self, name)
            if type(value) is not str or validate_uuid(name, value) != value:
                raise ValueError("Personal submission identifier is invalid.")
        for name in (
            "execution_profile",
            "actor_id",
            "timestamp",
            "idempotency_key",
            "request_digest",
            "receipt_now",
            "expires_at",
        ):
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

    def prepare(
        self, request: PersonalSubmissionRequest, *, scope: TransactionScope
    ) -> PersonalSubmissionFacts | NotImplementedType: ...

    def apply(
        self, command: PersonalSubmissionCommand, *, scope: TransactionScope
    ) -> PersonalSubmissionResult: ...
