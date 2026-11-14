from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from branespace.kernel.domain.substrate.native_stats import AgentRunTokenUsage

AgentSessionTurnStateValue = Literal[
    "queued",
    "running",
    "cancellation_requested",
    "cancelled",
    "completed",
    "failed",
    "outcome_unknown",
]


@dataclass(frozen=True, slots=True)
class AgentSessionTurnSelectionView:
    preset_id: str
    preset_revision: str
    preset_display_name: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    model_id: str


@dataclass(frozen=True, slots=True)
class AgentSessionTurnAttachmentView:
    position: int
    artifact_id: str
    artifact_version_id: str
    content_object_id: str
    display_name: str
    media_type: str
    size_bytes: int
    is_first_appearance: bool | None = None


@dataclass(frozen=True, slots=True)
class AgentSessionTurnOutputArtifactView:
    position: int
    artifact_id: str
    artifact_version_id: str
    content_object_id: str
    display_name: str
    media_type: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class AgentSessionSummary:
    session_id: str
    title: str
    created_at: str
    updated_at: str
    turn_count: int
    latest_turn_id: str | None
    latest_turn_state: AgentSessionTurnStateValue | None
    active_turn_id: str | None
    active_turn_state: AgentSessionTurnStateValue | None
    archived: bool
    revision: int


@dataclass(frozen=True, slots=True)
class AgentSessionCatalog:
    sessions: tuple[AgentSessionSummary, ...]
    corpus_revision: int


@dataclass(frozen=True, slots=True)
class AgentSessionTurnView:
    turn_id: str
    session_id: str
    state: AgentSessionTurnStateValue
    revision: int
    selection: AgentSessionTurnSelectionView
    submitted_message_id: str
    submitted_text_blocks: tuple[str, ...]
    submitted_content_error: str | None
    attachments: tuple[AgentSessionTurnAttachmentView, ...]
    attachment_egress_confirmed: bool
    output_message_id: str | None
    output_text_blocks: tuple[str, ...]
    output_content_error: str | None
    output_artifacts: tuple[AgentSessionTurnOutputArtifactView, ...]
    output_artifacts_error: str | None
    agent_run_invocation_id: str | None
    job_id: str | None
    run_id: str | None
    move_id: str | None
    reason_code: str
    reason: str
    accepted_event_sequence: int
    latest_event_sequence: int
    created_at: str
    updated_at: str
    started_at: str | None
    terminal_at: str | None
    execution_profile: str | None = None
    acquired_artifacts: tuple[AgentSessionTurnAttachmentView, ...] = ()
    acquired_artifacts_error: str | None = None
    token_usage: AgentRunTokenUsage | None = None
    context_compaction: object | None = None


@dataclass(frozen=True, slots=True)
class AgentSessionView:
    summary: AgentSessionSummary
    turns: tuple[AgentSessionTurnView, ...]
    has_more: bool
    next_cursor: int | None


@dataclass(frozen=True, slots=True)
class AgentSessionCreateResult:
    session: AgentSessionSummary
    duplicate: bool


@dataclass(frozen=True, slots=True)
class AgentSessionTurnSubmissionResult:
    turn: AgentSessionTurnView
    duplicate: bool


@dataclass(frozen=True, slots=True)
class AgentSessionMutationResult:
    session: AgentSessionSummary
    duplicate: bool


@dataclass(frozen=True, slots=True)
class AgentSessionDeletionResult:
    session_id: str
    duplicate: bool
    content_cleanup_pending: bool


@dataclass(frozen=True, slots=True, repr=False)
class AgentSessionArtifactContent:
    session_id: str
    turn_id: str
    artifact_id: str
    artifact_version_id: str
    content_object_id: str
    display_name: str
    media_type: str
    content: bytes


@dataclass(frozen=True, slots=True)
class AgentSessionTurnCancellationResult:
    turn: AgentSessionTurnView
    duplicate: bool


@dataclass(frozen=True, slots=True)
class AgentSessionRecoveryResult:
    outcome_unknown_turn_ids: tuple[str, ...]
