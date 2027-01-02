from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from branespace.kernel.domain.substrate.native_stats import AgentRunTokenUsage


class AgentSessionEndpointError(RuntimeError):
    pass


class AgentSessionEndpointCreationDeleted(AgentSessionEndpointError):
    """This local create key refers to a proven, permanently deleted conversation."""


class AgentSessionEndpointRejected(AgentSessionEndpointError):
    pass


class AgentSessionEndpointSkillRejected(AgentSessionEndpointRejected):
    def __init__(self):
        super().__init__("skill_reference_invalid")


class AgentSessionEndpointNotFound(AgentSessionEndpointRejected):
    pass


class AgentSessionEndpointBusy(AgentSessionEndpointRejected):
    pass


class AgentSessionEndpointUnavailable(AgentSessionEndpointError):
    pass


class AgentSessionEndpointOutcomeUnknown(AgentSessionEndpointUnavailable):
    pass


@dataclass(frozen=True, slots=True)
class AgentSessionSelectionProjection:
    preset_id: str
    preset_revision: str
    preset_display_name: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    model_id: str


@dataclass(frozen=True, slots=True)
class AgentSessionAttachmentSelection:
    position: int
    artifact_id: str
    artifact_version_id: str
    content_object_id: str
    display_name: str
    media_type: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class AgentSessionAttachmentProjection:
    position: int
    artifact_id: str
    artifact_version_id: str
    content_object_id: str
    display_name: str
    media_type: str
    size_bytes: int
    is_first_appearance: bool | None = None


@dataclass(frozen=True, slots=True)
class AgentSessionOutputArtifactProjection:
    position: int
    artifact_id: str
    artifact_version_id: str
    content_object_id: str
    display_name: str
    media_type: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class AgentSessionTurnProjection:
    turn_id: str
    session_id: str
    state: str
    revision: int
    selection: AgentSessionSelectionProjection
    submitted_message_id: str
    submitted_text_blocks: tuple[str, ...]
    submitted_content_error: str | None
    attachments: tuple[AgentSessionAttachmentProjection, ...]
    attachment_egress_confirmed: bool
    output_message_id: str | None
    output_text_blocks: tuple[str, ...]
    output_content_error: str | None
    output_artifacts: tuple[AgentSessionOutputArtifactProjection, ...]
    output_artifacts_error: str | None
    agent_run_invocation_id: str | None
    job_id: str | None
    run_id: str | None
    move_id: str | None
    reason_code: str
    reason: str
    provider_failure_code: str | None
    accepted_event_sequence: int
    latest_event_sequence: int
    created_at: str
    updated_at: str
    started_at: str | None
    terminal_at: str | None
    execution_profile: str | None = None
    acquired_artifacts: tuple[AgentSessionAttachmentProjection, ...] = ()
    acquired_artifacts_error: str | None = None
    token_usage: AgentRunTokenUsage | None = None
    context_compaction: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class AgentSessionSummaryProjection:
    session_id: str
    title: str
    created_at: str
    updated_at: str
    turn_count: int
    latest_turn_id: str | None
    latest_turn_state: str | None
    active_turn_id: str | None
    active_turn_state: str | None
    archived: bool
    revision: int


@dataclass(frozen=True, slots=True)
class AgentSessionCatalogProjection:
    sessions: tuple[AgentSessionSummaryProjection, ...]
    corpus_revision: int


@dataclass(frozen=True, slots=True)
class AgentSessionProjection:
    summary: AgentSessionSummaryProjection
    turns: tuple[AgentSessionTurnProjection, ...]
    has_more: bool
    next_cursor: int | None


@dataclass(frozen=True, slots=True)
class AgentSessionCreateProjection:
    session: AgentSessionSummaryProjection
    duplicate: bool


@dataclass(frozen=True, slots=True)
class AgentSessionTurnSubmissionProjection:
    turn: AgentSessionTurnProjection
    duplicate: bool


@dataclass(frozen=True, slots=True)
class AgentSessionMutationProjection:
    session: AgentSessionSummaryProjection
    duplicate: bool


@dataclass(frozen=True, slots=True)
class AgentSessionDeletionProjection:
    session_id: str
    duplicate: bool
    content_cleanup_pending: bool


@dataclass(frozen=True, slots=True)
class AgentSessionTurnCancellationProjection:
    turn: AgentSessionTurnProjection
    duplicate: bool


@dataclass(frozen=True, slots=True)
class AgentSessionActivityProjection:
    session_id: str
    turn_id: str
    sequence: int
    timestamp: str
    kind: str
    source_class: str
    payload: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class AgentSessionCorpusRevisionProjection:
    revision: int
    non_feedback_revision: int | None = None


@dataclass(frozen=True, slots=True)
class AgentSessionSequentialChallengeProjection:
    state: str
    challenge_id: str | None

    def __post_init__(self) -> None:
        if self.state not in {"active", "none"} or (self.state == "active") != (
            self.challenge_id is not None
        ):
            raise ValueError("Agent session sequential challenge projection is invalid.")


@dataclass(frozen=True, slots=True, repr=False)
class AgentSessionArtifactContentProjection:
    display_name: str
    media_type: str
    content: bytes


class AgentSessionCorpusRevisionWait(Protocol):
    """Advisory committed-change wait, with no retained connection or authority."""

    def changed(self) -> bool: ...

    def close(self) -> None: ...


class AgentSessionEndpoint(Protocol):
    def submission_turn_id(
        self,
        *,
        session_id: str,
        authority_scope: str,
        agent_provider_id: str,
        idempotency_key: str,
    ) -> str | None: ...

    def corpus_revision(self) -> AgentSessionCorpusRevisionProjection: ...

    def open_corpus_revision_wait(self) -> AgentSessionCorpusRevisionWait: ...

    def creation_receipt(
        self, *, authority_scope: str, idempotency_key: str
    ) -> AgentSessionSummaryProjection | None: ...

    def create(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
    ) -> AgentSessionCreateProjection: ...

    def list(
        self,
        *,
        limit: int,
        include_archived: bool,
    ) -> AgentSessionCatalogProjection: ...

    def rename(
        self,
        *,
        session_id: str,
        title: str,
        authority_scope: str,
        idempotency_key: str,
    ) -> AgentSessionMutationProjection: ...

    def archive(
        self,
        *,
        session_id: str,
        authority_scope: str,
        idempotency_key: str,
    ) -> AgentSessionMutationProjection: ...

    def restore(
        self,
        *,
        session_id: str,
        authority_scope: str,
        idempotency_key: str,
    ) -> AgentSessionMutationProjection: ...

    def delete_permanently(
        self,
        *,
        session_id: str,
        authority_scope: str,
        idempotency_key: str,
    ) -> AgentSessionDeletionProjection: ...

    def get(
        self,
        *,
        session_id: str,
        limit: int,
        after_sequence: int | None,
    ) -> AgentSessionProjection: ...

    def get_turn(
        self,
        *,
        session_id: str,
        turn_id: str,
    ) -> AgentSessionTurnProjection: ...

    def get_sequential_challenge(
        self,
        *,
        session_id: str,
        turn_id: str,
    ) -> AgentSessionSequentialChallengeProjection: ...

    def read_artifact_content(
        self,
        *,
        session_id: str,
        turn_id: str,
        artifact_version_id: str,
    ) -> AgentSessionArtifactContentProjection: ...

    def response_construction_review(
        self,
        *,
        session_id: str,
        turn_id: str,
        authority_scope: str,
        shell_origin: str | None,
        presenter_session_id: str,
    ) -> Mapping[str, Any]: ...

    def decide_response_construction(
        self,
        *,
        session_id: str,
        turn_id: str,
        authority_scope: str,
        shell_origin: str,
        presenter_session_id: str,
        proof: Mapping[str, Any],
    ) -> Mapping[str, Any]: ...

    def submit_turn(
        self,
        *,
        session_id: str,
        preset_id: str,
        preset_revision: str,
        sequential_preset_id: str | None = None,
        sequential_preset_revision: str | None = None,
        run_defaults: Mapping[str, Any] | None = None,
        model_id: str | None,
        text_blocks: tuple[str, ...],
        attachments: tuple[AgentSessionAttachmentSelection, ...] = (),
        attachment_egress_confirmed: bool = False,
        web_presenter_session_id: str | None = None,
        shell_origin: str | None = None,
        authority_scope: str,
        idempotency_key: str,
    ) -> AgentSessionTurnSubmissionProjection: ...

    def cancel_turn(
        self,
        *,
        session_id: str,
        turn_id: str,
        authority_scope: str,
        idempotency_key: str,
    ) -> AgentSessionTurnCancellationProjection: ...

    def activity_snapshot(
        self,
        *,
        session_id: str,
        after_by_turn: Mapping[str, int],
    ) -> tuple[AgentSessionActivityProjection, ...]: ...


class PendingInputEndpoint(Protocol):
    """Operator input operations available to the conversation surface."""

    def require_surface(self, **surface) -> dict: ...
    def snapshot(self, *, session_id: str, surface: dict | None = None) -> dict: ...
    def enqueue(self, **command) -> dict: ...
    def edit(self, **command) -> dict: ...
    def control(self, **command) -> dict: ...
