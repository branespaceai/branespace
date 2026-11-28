from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
from branespace.kernel.domain.model_context.compaction import CompactionProgress
from branespace.kernel.domain.substrate.native_stats import AgentRunTokenUsage

from .contracts import (
    AgentSessionActivityProjection,
    AgentSessionAttachmentProjection,
    AgentSessionCorpusRevisionProjection,
    AgentSessionCreateProjection,
    AgentSessionDeletionProjection,
    AgentSessionMutationProjection,
    AgentSessionOutputArtifactProjection,
    AgentSessionProjection,
    AgentSessionSelectionProjection,
    AgentSessionSequentialChallengeProjection,
    AgentSessionSummaryProjection,
    AgentSessionTurnCancellationProjection,
    AgentSessionTurnProjection,
    AgentSessionTurnSubmissionProjection,
)

AgentSessionTurnState = Literal[
    "queued",
    "running",
    "cancellation_requested",
    "cancelled",
    "completed",
    "failed",
    "outcome_unknown",
]
ProviderFailureCode = Literal[
    "authentication_failed",
    "access_denied",
    "request_rejected",
    "resource_unavailable",
    "rate_or_quota_limited",
    "provider_unavailable",
    "timeout",
    "transport_failed",
    "provider_failed",
]


class AgentSessionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class AgentSessionRenameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    title: str = Field(min_length=1, max_length=160)


class AgentSessionTextBlockRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    type: Literal["text"]
    text: str = Field(min_length=1)


class AgentSessionAttachmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    position: int = Field(ge=1, le=8)
    artifact_id: str = Field(min_length=36, max_length=36)
    artifact_version_id: str = Field(min_length=36, max_length=36)
    content_object_id: str = Field(min_length=64, max_length=64)
    display_name: str = Field(min_length=1, max_length=255)
    media_type: str = Field(min_length=1, max_length=127)
    size_bytes: int = Field(ge=0, le=16 * 1024 * 1024)


class AgentSessionRunDefaultsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    computer_allowance: int = Field(ge=1, le=MAX_EXACT_INTEGER)
    delegation_lifetime_seconds: int = Field(ge=1, le=MAX_EXACT_INTEGER)
    response_operators: list[str] | None = Field(max_length=32)


class AgentSessionTurnSubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    preset_id: str = Field(min_length=1, max_length=64)
    preset_revision: str = Field(min_length=1, max_length=64)
    sequential_preset_id: str | None = Field(default=None, min_length=1, max_length=64)
    sequential_preset_revision: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
    )
    model_id: str | None = Field(default=None, min_length=1, max_length=255)
    goal: list[AgentSessionTextBlockRequest] = Field(min_length=1, max_length=32)
    attachments: list[AgentSessionAttachmentRequest] = Field(default_factory=list, max_length=8)
    attachment_egress_confirmed: bool = False
    run_defaults: AgentSessionRunDefaultsRequest | None = None

    @model_validator(mode="after")
    def explicit_run_defaults(self):
        if "run_defaults" in self.model_fields_set and (
            self.run_defaults is None or self.sequential_preset_id is None
        ):
            raise ValueError("Captured Run defaults require an explicit Agent turn.")
        return self


class AgentSessionAttachmentResponse(BaseModel):
    position: int
    artifact_id: str
    artifact_version_id: str
    content_object_id: str
    display_name: str
    media_type: str
    size_bytes: int

    @classmethod
    def from_projection(
        cls,
        value: AgentSessionAttachmentProjection,
    ) -> AgentSessionAttachmentResponse:
        return cls(
            position=value.position,
            artifact_id=value.artifact_id,
            artifact_version_id=value.artifact_version_id,
            content_object_id=value.content_object_id,
            display_name=value.display_name,
            media_type=value.media_type,
            size_bytes=value.size_bytes,
        )


class AgentSessionInputAttachmentResponse(AgentSessionAttachmentResponse):
    is_first_appearance: bool | None = None

    @classmethod
    def from_projection(
        cls, value: AgentSessionAttachmentProjection
    ) -> AgentSessionInputAttachmentResponse:
        return cls(
            **AgentSessionAttachmentResponse.from_projection(value).model_dump(),
            is_first_appearance=value.is_first_appearance,
        )


class AgentSessionOutputArtifactResponse(BaseModel):
    position: int
    artifact_id: str
    artifact_version_id: str
    content_object_id: str
    display_name: str
    media_type: str
    size_bytes: int

    @classmethod
    def from_projection(
        cls,
        value: AgentSessionOutputArtifactProjection,
    ) -> AgentSessionOutputArtifactResponse:
        return cls(
            position=value.position,
            artifact_id=value.artifact_id,
            artifact_version_id=value.artifact_version_id,
            content_object_id=value.content_object_id,
            display_name=value.display_name,
            media_type=value.media_type,
            size_bytes=value.size_bytes,
        )


class AgentSessionSelectionResponse(BaseModel):
    preset_id: str
    preset_revision: str
    preset_display_name: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    model_id: str

    @classmethod
    def from_projection(
        cls,
        value: AgentSessionSelectionProjection,
    ) -> AgentSessionSelectionResponse:
        return cls(
            preset_id=value.preset_id,
            preset_revision=value.preset_revision,
            preset_display_name=value.preset_display_name,
            agent_provider_id=value.agent_provider_id,
            agent_provider_plugin_id=value.agent_provider_plugin_id,
            model_provider_id=value.model_provider_id,
            model_provider_plugin_id=value.model_provider_plugin_id,
            model_id=value.model_id,
        )


class AgentSessionSummaryResponse(BaseModel):
    session_id: str
    title: str
    created_at: str
    updated_at: str
    turn_count: int
    latest_turn_id: str | None
    latest_turn_state: AgentSessionTurnState | None
    active_turn_id: str | None
    active_turn_state: AgentSessionTurnState | None
    archived: bool
    revision: int

    @classmethod
    def from_projection(
        cls,
        value: AgentSessionSummaryProjection,
    ) -> AgentSessionSummaryResponse:
        return cls(
            session_id=value.session_id,
            title=value.title,
            created_at=value.created_at,
            updated_at=value.updated_at,
            turn_count=value.turn_count,
            latest_turn_id=value.latest_turn_id,
            latest_turn_state=value.latest_turn_state,
            active_turn_id=value.active_turn_id,
            active_turn_state=value.active_turn_state,
            archived=value.archived,
            revision=value.revision,
        )


class ContextCompactionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    timestamp: str
    progress: dict[str, Any]

    @model_validator(mode="after")
    def typed_progress(self):
        try:
            CompactionProgress(**self.progress)
        except TypeError as error:
            raise ValueError("context progress shape is invalid.") from error
        return self


class AgentSessionTurnResponse(BaseModel):
    turn_id: str
    session_id: str
    state: AgentSessionTurnState
    revision: int
    selection: AgentSessionSelectionResponse
    submitted_message_id: str
    submitted_text_blocks: list[str]
    submitted_content_error: str | None
    attachments: list[AgentSessionInputAttachmentResponse]
    attachment_egress_confirmed: bool
    output_message_id: str | None
    output_text_blocks: list[str]
    output_content_error: str | None
    output_artifacts: list[AgentSessionOutputArtifactResponse]
    output_artifacts_error: str | None
    agent_run_invocation_id: str | None
    job_id: str | None
    run_id: str | None
    move_id: str | None
    reason_code: str
    reason: str
    provider_failure_code: ProviderFailureCode | None
    accepted_event_sequence: int
    latest_event_sequence: int
    created_at: str
    updated_at: str
    started_at: str | None
    terminal_at: str | None
    execution_profile: str | None = None
    acquired_artifacts: list[AgentSessionAttachmentResponse] = Field(default_factory=list)
    acquired_artifacts_error: str | None = None
    token_usage: AgentRunTokenUsage | None = None
    context_compaction: ContextCompactionResponse | None = None

    @classmethod
    def from_projection(
        cls,
        value: AgentSessionTurnProjection,
    ) -> AgentSessionTurnResponse:
        return cls(
            turn_id=value.turn_id,
            session_id=value.session_id,
            state=value.state,
            revision=value.revision,
            selection=AgentSessionSelectionResponse.from_projection(value.selection),
            submitted_message_id=value.submitted_message_id,
            submitted_text_blocks=list(value.submitted_text_blocks),
            submitted_content_error=value.submitted_content_error,
            attachments=[
                AgentSessionInputAttachmentResponse.from_projection(item)
                for item in value.attachments
            ],
            attachment_egress_confirmed=value.attachment_egress_confirmed,
            output_message_id=value.output_message_id,
            output_text_blocks=list(value.output_text_blocks),
            output_content_error=value.output_content_error,
            output_artifacts=[
                AgentSessionOutputArtifactResponse.from_projection(item)
                for item in value.output_artifacts
            ],
            output_artifacts_error=value.output_artifacts_error,
            acquired_artifacts=[
                AgentSessionAttachmentResponse.from_projection(item)
                for item in value.acquired_artifacts
            ],
            acquired_artifacts_error=value.acquired_artifacts_error,
            token_usage=value.token_usage,
            context_compaction=value.context_compaction,
            agent_run_invocation_id=value.agent_run_invocation_id,
            job_id=value.job_id,
            run_id=value.run_id,
            move_id=value.move_id,
            reason_code=value.reason_code,
            reason=value.reason,
            provider_failure_code=value.provider_failure_code,
            accepted_event_sequence=value.accepted_event_sequence,
            latest_event_sequence=value.latest_event_sequence,
            created_at=value.created_at,
            updated_at=value.updated_at,
            started_at=value.started_at,
            terminal_at=value.terminal_at,
            execution_profile=value.execution_profile,
        )


class AgentSessionListResponse(BaseModel):
    sessions: list[AgentSessionSummaryResponse]
    corpus_revision: int = Field(ge=0)


class AgentSessionCorpusRevisionResponse(BaseModel):
    revision: int = Field(ge=0)
    changed: bool
    feedback_only: bool

    @classmethod
    def from_projection(
        cls,
        value: AgentSessionCorpusRevisionProjection,
        *,
        after_revision: int,
    ) -> AgentSessionCorpusRevisionResponse:
        return cls(
            revision=value.revision,
            changed=value.revision > after_revision,
            feedback_only=(
                value.revision > after_revision
                and value.non_feedback_revision is not None
                and value.non_feedback_revision <= after_revision
            ),
        )


class AgentSessionDeletionResponse(BaseModel):
    session_id: str
    deleted: Literal[True] = True
    duplicate: bool
    content_cleanup_pending: bool

    @classmethod
    def from_projection(
        cls,
        value: AgentSessionDeletionProjection,
    ) -> AgentSessionDeletionResponse:
        return cls(
            session_id=value.session_id,
            duplicate=value.duplicate,
            content_cleanup_pending=value.content_cleanup_pending,
        )


class AgentSessionSequentialChallengeResponse(BaseModel):
    schema_id: Literal["conversation.turn.sequential_challenge.v1"] = (
        "conversation.turn.sequential_challenge.v1"
    )
    schema_version: Literal[1] = 1
    state: Literal["active", "none"]
    challenge_id: str | None

    @classmethod
    def from_projection(
        cls,
        value: AgentSessionSequentialChallengeProjection,
    ) -> AgentSessionSequentialChallengeResponse:
        return cls(state=value.state, challenge_id=value.challenge_id)


class AgentSessionResponse(BaseModel):
    session: AgentSessionSummaryResponse
    turns: list[AgentSessionTurnResponse]
    has_more: bool
    next_cursor: int | None

    @classmethod
    def from_projection(cls, value: AgentSessionProjection) -> AgentSessionResponse:
        return cls(
            session=AgentSessionSummaryResponse.from_projection(value.summary),
            turns=[AgentSessionTurnResponse.from_projection(turn) for turn in value.turns],
            has_more=value.has_more,
            next_cursor=value.next_cursor,
        )


class AgentSessionCreationReceiptResponse(BaseModel):
    session: AgentSessionSummaryResponse | None


class AgentSessionCreateResponse(BaseModel):
    session: AgentSessionSummaryResponse
    duplicate: bool

    @classmethod
    def from_projection(
        cls,
        value: AgentSessionCreateProjection,
    ) -> AgentSessionCreateResponse:
        return cls(
            session=AgentSessionSummaryResponse.from_projection(value.session),
            duplicate=value.duplicate,
        )


class AgentSessionTurnSubmissionResponse(BaseModel):
    turn: AgentSessionTurnResponse
    duplicate: bool

    @classmethod
    def from_projection(
        cls,
        value: AgentSessionTurnSubmissionProjection,
    ) -> AgentSessionTurnSubmissionResponse:
        return cls(
            turn=AgentSessionTurnResponse.from_projection(value.turn),
            duplicate=value.duplicate,
        )


class AgentSessionMutationResponse(BaseModel):
    session: AgentSessionSummaryResponse
    duplicate: bool

    @classmethod
    def from_projection(
        cls,
        value: AgentSessionMutationProjection,
    ) -> AgentSessionMutationResponse:
        return cls(
            session=AgentSessionSummaryResponse.from_projection(value.session),
            duplicate=value.duplicate,
        )


class AgentSessionTurnCancellationResponse(BaseModel):
    turn: AgentSessionTurnResponse
    duplicate: bool

    @classmethod
    def from_projection(
        cls,
        value: AgentSessionTurnCancellationProjection,
    ) -> AgentSessionTurnCancellationResponse:
        return cls(
            turn=AgentSessionTurnResponse.from_projection(value.turn),
            duplicate=value.duplicate,
        )


class AgentSessionActivityResponse(BaseModel):
    session_id: str
    turn_id: str
    sequence: int
    timestamp: str
    kind: Literal[
        "status",
        "output_text_delta",
        "output_text_snapshot",
        "reasoning_summary",
        "tool_started",
        "tool_progress",
        "tool_completed",
        "tool_failed",
        "context_compaction",
    ]
    source_class: Literal["core", "agent", "model", "tool"]
    payload: dict[str, Any]

    @model_validator(mode="after")
    def exact_output_text_snapshot(self):
        if self.kind == "context_compaction":
            if self.source_class != "core":
                raise ValueError("context compaction progress is Core-owned.")
            try:
                CompactionProgress(**self.payload)
            except TypeError as error:
                raise ValueError("context progress shape is invalid.") from error
            return self
        if self.kind != "output_text_snapshot":
            return self
        blocks = self.payload.get("text_blocks")
        if (
            self.source_class != "core"
            or set(self.payload) != {"text_blocks"}
            or not isinstance(blocks, Sequence)
            or isinstance(blocks, str | bytes | bytearray)
            or not blocks
            or any(type(block) is not str for block in blocks)
            or not any(blocks)
        ):
            raise ValueError("answer snapshot projection is invalid.")
        self.payload = {"text_blocks": list(blocks)}
        return self

    @classmethod
    def from_projection(
        cls,
        value: AgentSessionActivityProjection,
    ) -> AgentSessionActivityResponse:
        return cls(
            session_id=value.session_id,
            turn_id=value.turn_id,
            sequence=value.sequence,
            timestamp=value.timestamp,
            kind=value.kind,
            source_class=value.source_class,
            payload=dict(value.payload),
        )
