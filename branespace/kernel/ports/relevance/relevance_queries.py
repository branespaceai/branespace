from __future__ import annotations

from dataclasses import dataclass
from types import NotImplementedType
from typing import Protocol

from branespace.kernel.domain.agents.sessions.session_turns import validate_uuid
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChangeCursor
from branespace.kernel.domain.governance.identity import (
    LocalIdentity,
    PrincipalScope,
    ResourceOwnership,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
)
from branespace.kernel.domain.relevance.message_source import MessageRelevanceSource
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationKind,
    RelevanceQueryOperationRecord,
    RelevanceQueryOperationState,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.relevance.planning_current import (
    ProjectionPlanningCurrentRequest,
    ProjectionPlanningFixedFacts,
)


@dataclass(frozen=True, slots=True)
class RelevanceQueryAuthorityRequest:
    """Exact private query authority inputs, without a cached permission verdict."""

    history: CoreHistoryAdmission
    principal: PrincipalScope
    grant: ScopedPermissionGrant

    def __post_init__(self):
        if (
            type(self.history) is not CoreHistoryAdmission
            or type(self.principal) is not PrincipalScope
            or type(self.grant) is not ScopedPermissionGrant
        ):
            raise ValueError("Query authority selectors are invalid.")
        self.history.__post_init__()
        self.principal.__post_init__()
        self.grant.__post_init__()


@dataclass(frozen=True, slots=True)
class RelevanceQueryAuthorityFacts:
    """Fresh canonical facts returned only after the selected native owner closes."""

    request: RelevanceQueryAuthorityRequest
    cursor: ProfilePreparationChangeCursor
    identity: LocalIdentity | None
    grant_record: ScopedPermissionGrantRecord | None
    grant_revision: int | None

    def __post_init__(self):
        if (
            type(self.request) is not RelevanceQueryAuthorityRequest
            or type(self.cursor) is not ProfilePreparationChangeCursor
            or self.identity is not None
            and type(self.identity) is not LocalIdentity
            or self.grant_record is not None
            and type(self.grant_record) is not ScopedPermissionGrantRecord
        ):
            raise ValueError("Query authority facts are invalid.")
        self.request.__post_init__()
        if (
            (self.cursor.store_id, self.cursor.history_id)
            != (self.request.history.identity.store_id, self.request.history.history_id)
            or type(self.cursor.sequence) is not int
            or not 0 <= self.cursor.sequence < 2**63
            or (self.grant_record is None) != (self.grant_revision is None)
        ):
            raise ValueError("Query authority facts have inconsistent coordinates.")
        if self.identity is not None:
            self.identity.__post_init__()
        if self.grant_record is not None:
            self.grant_record.__post_init__()
            keys = (
                "caller_plugin_id",
                "capability_name",
                "risk_class",
                "authority_scope_schema_id",
                "authority_scope_digest",
            )
            if (
                any(
                    getattr(self.grant_record, key) != getattr(self.request.grant, key)
                    for key in keys
                )
                or type(self.grant_revision) is not int
                or not 1 <= self.grant_revision <= self.cursor.sequence
            ):
                raise ValueError("Query authority grant belongs to another selector.")


@dataclass(frozen=True, slots=True)
class RelevanceQueryMessageRequest:
    """Exact message references observed inside the caller's disclosure snapshot."""

    history: CoreHistoryAdmission
    principal: PrincipalScope
    focus_conversation_id: str
    message_ids: tuple[str, ...]

    def __post_init__(self):
        if (
            type(self.history) is not CoreHistoryAdmission
            or type(self.principal) is not PrincipalScope
            or type(self.message_ids) is not tuple
            or len(self.message_ids) > 512
            or any(type(value) is not str for value in self.message_ids)
            or len(set(self.message_ids)) != len(self.message_ids)
        ):
            raise ValueError("Query message selectors are invalid.")
        self.history.__post_init__()
        self.principal.__post_init__()
        validate_uuid("focus_conversation_id", self.focus_conversation_id)
        for value in self.message_ids:
            validate_uuid("message_id", value)
        if self.history.history_id != self.history.identity.history_id:
            raise ValueError("Query message sets require the original history reader.")


@dataclass(frozen=True, slots=True)
class RelevanceQueryMessageFacts:
    """Complete bounded raw rows; missing or ineligible references are not filtered."""

    request: RelevanceQueryMessageRequest
    messages: tuple[MessageRelevanceSource, ...]
    conversations: tuple[ResourceOwnership, ...]

    def __post_init__(self):
        if (
            type(self.request) is not RelevanceQueryMessageRequest
            or type(self.messages) is not tuple
            or any(type(value) is not MessageRelevanceSource for value in self.messages)
            or type(self.conversations) is not tuple
            or any(type(value) is not ResourceOwnership for value in self.conversations)
        ):
            raise ValueError("Query message facts are invalid.")
        self.request.__post_init__()
        ids = tuple(value.message_id for value in self.messages)
        conversations = tuple(value.resource_id for value in self.conversations)
        wanted = {
            self.request.focus_conversation_id,
            *(value.conversation_id for value in self.messages),
        }
        if (
            len(set(ids)) != len(ids)
            or set(ids) - set(self.request.message_ids)
            or len(set(conversations)) != len(conversations)
            or set(conversations) - wanted
        ):
            raise ValueError("Query message facts contain duplicate or foreign rows.")
        for value in self.conversations:
            value.__post_init__()
        if any(
            PrincipalScope(value.principal_id, value.private_space_id) != self.request.principal
            for value in self.conversations
        ):
            raise ValueError("Query conversation authority belongs to another private scope.")


@dataclass(frozen=True, slots=True)
class RelevanceCompletedFocusRequest:
    """One exact personal conversation in an already selected original history."""

    history: CoreHistoryAdmission
    conversation_id: str

    def __post_init__(self):
        if type(self.history) is not CoreHistoryAdmission:
            raise ValueError("Completed focus history is invalid.")
        self.history.__post_init__()
        validate_uuid("conversation_id", self.conversation_id)
        if self.history.history_id != self.history.identity.history_id:
            raise ValueError("Completed focus facts require the original history reader.")


@dataclass(frozen=True, slots=True)
class RelevanceCompletedFocusFacts:
    """Fresh private authority and scalar source facts from one native snapshot."""

    request: RelevanceCompletedFocusRequest
    identity: LocalIdentity
    ownership: ResourceOwnership
    message_count: int
    message_revision: int
    feedback_revision: int

    def __post_init__(self):
        if (
            type(self.request) is not RelevanceCompletedFocusRequest
            or type(self.identity) is not LocalIdentity
            or type(self.ownership) is not ResourceOwnership
        ):
            raise ValueError("Completed focus facts are invalid.")
        self.request.__post_init__()
        self.identity.__post_init__()
        self.ownership.__post_init__()
        if (
            self.ownership.resource_id != self.request.conversation_id
            or (self.ownership.principal_id, self.ownership.private_space_id)
            != (self.identity.principal_id, self.identity.private_space_id)
            or any(
                type(value) is not int or not 0 <= value < 2**63
                for value in (self.message_count, self.message_revision, self.feedback_revision)
            )
        ):
            raise ValueError("Completed focus facts have inconsistent coordinates.")


class RelevanceQueryOperationConflict(RuntimeError):
    """Durable query custody lost an exact compare-and-set fence."""


class RelevanceQueryRouteBusy(RelevanceQueryOperationConflict):
    """An active operation owns this route; this insert did not occur."""


class RelevanceQueryOperationStore(Protocol):
    def capture_availability_revision(self) -> object:
        """Capture opaque local-change evidence outside a transaction; never authority."""
        ...

    def availability_revision_matches(self, revision: object) -> bool:
        """Compare in the caller's settlement writer before any write; false is not proof."""
        ...

    def create(
        self,
        *,
        operation_id: str,
        operation_nonce: str,
        operation_kind: RelevanceQueryOperationKind,
        runtime_generation: str,
        route_key_digest: str,
        operation_route_digest: str,
        source_plugin_id: str,
        authority_id: str,
        caller_plugin_id: str,
        purpose_id: str,
        focus_digest: str,
        now: str,
        focus_session_id: str | None = None,
        provider_plugin_id: str | None = None,
    ) -> RelevanceQueryOperationRecord: ...

    def get(self, operation_id: str) -> RelevanceQueryOperationRecord | None: ...

    def bind_authority_scope(
        self,
        *,
        operation_id: str,
        operation_nonce: str,
        authority_scope_digest: str,
        now: str,
    ) -> RelevanceQueryOperationRecord: ...

    def consume_nonce(
        self,
        *,
        operation_id: str,
        operation_nonce: str,
        operation_kind: RelevanceQueryOperationKind,
        authority_scope_digest: str,
        now: str,
    ) -> RelevanceQueryOperationRecord: ...

    def terminalize(
        self,
        *,
        operation_id: str,
        expected_state: RelevanceQueryOperationState,
        terminal_state: RelevanceQueryOperationState,
        failure_code: str | None,
        now: str,
        availability_proven: bool = False,
    ) -> RelevanceQueryOperationRecord: ...

    def recover_prior_runtime(
        self,
        *,
        runtime_generation: str,
        now: str,
    ) -> tuple[int, int]: ...

    def list_prior_runtime_pending(
        self, *, runtime_generation: str, limit: int = 100
    ) -> tuple[RelevanceQueryOperationRecord, ...]: ...


__all__ = (
    "RelevanceCompletedFocusFacts",
    "RelevanceCompletedFocusRequest",
    "RelevanceQueryAuthorityFacts",
    "RelevanceQueryAuthorityRequest",
    "RelevanceQueryMessageFacts",
    "RelevanceQueryMessageRequest",
    "RelevanceQueryOperationStore",
    "RelevanceQueryOperationConflict",
    "RelevanceQueryRouteBusy",
)


class _RelevanceSessionFacts(Protocol):
    """Private organization of the existing ConversationStorageSession contract."""

    def relevance_query_message_facts(
        self,
        request: RelevanceQueryMessageRequest,
    ) -> RelevanceQueryMessageFacts:
        """Read complete raw reference/ownership sets in this exact disclosure snapshot.

        The caller retains original history, mutation and release guards; content
        reads use this same snapshot. No source row or permission decision is retained.
        """
        ...

    def projection_planning_fixed_facts(
        self,
        request: ProjectionPlanningCurrentRequest,
    ) -> ProjectionPlanningFixedFacts | NotImplementedType:
        """Optional fixed raw planning inputs in this already-admitted read phase.

        Open no session or snapshot. Preserve exact history, native mutation and
        cleanup guards. Decline unsupported/custom readers before acquisition;
        errors after acquisition propagate. Callers retain policy and independent
        confirmation; no result authorizes later work or crosses a callback.
        """
        return NotImplemented
