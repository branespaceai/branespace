from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetValidationError,
    validate_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AGENT_RUN_ARTIFACT_PUBLICATION_MAX_CONTENT_BYTES,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE,
    AGENT_RUN_SUPPORTED_SEQUENTIAL_EXECUTION_PROFILES,
    AGENT_RUN_SUPPORTED_SINGLE_MOVE_EXECUTION_PROFILES,
    agent_run_execution_profile_is_contextual,
    agent_run_execution_profile_is_sequential,
)
from branespace.kernel.domain.agents.sessions.history_contracts import (
    AGENT_SESSION_HISTORY_AGGREGATE_OBJECT_BYTE_LIMIT as AGENT_SESSION_HISTORY_AGGREGATE_OBJECT_BYTE_LIMIT,
)
from branespace.kernel.domain.agents.sessions.history_contracts import (
    AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT as AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT,
)
from branespace.kernel.domain.agents.sessions.history_contracts import (
    AGENT_SESSION_HISTORY_CANDIDATE_TURN_LIMIT as AGENT_SESSION_HISTORY_CANDIDATE_TURN_LIMIT,
)
from branespace.kernel.domain.agents.sessions.history_contracts import (
    AGENT_SESSION_HISTORY_CONTENT_OBJECT_BYTE_LIMIT as AGENT_SESSION_HISTORY_CONTENT_OBJECT_BYTE_LIMIT,
)
from branespace.kernel.domain.agents.sessions.history_contracts import (
    AGENT_SESSION_HISTORY_SELECTED_MESSAGE_LIMIT as AGENT_SESSION_HISTORY_SELECTED_MESSAGE_LIMIT,
)
from branespace.kernel.domain.agents.sessions.history_contracts import (
    AGENT_SESSION_HISTORY_SELECTED_TURN_LIMIT as AGENT_SESSION_HISTORY_SELECTED_TURN_LIMIT,
)
from branespace.kernel.domain.agents.sessions.history_contracts import (
    AGENT_SESSION_HISTORY_TEXT_CHARACTER_LIMIT as AGENT_SESSION_HISTORY_TEXT_CHARACTER_LIMIT,
)
from branespace.kernel.domain.agents.sessions.history_contracts import (
    LEGACY_SELECTION_DIGEST as AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    MAX_CONTEXTUAL_ARTIFACT_AGGREGATE_BYTES,
    MAX_CONTEXTUAL_ARTIFACT_BYTES,
    MAX_CONTEXTUAL_ARTIFACTS,
    MAX_CONTEXTUAL_DISPLAY_NAME_BYTES,
    MAX_CONTEXTUAL_MEDIA_TYPE_BYTES,
)
from branespace.kernel.domain.substrate.events import validate_payload
from branespace.kernel.domain.substrate.objects import ObjectId, ObjectIdValidationError
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)

AGENT_SESSION_EXECUTION_PROFILE = AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE
AGENT_SESSION_CONTEXTUAL_EXECUTION_PROFILE = AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE
AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE = (
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE
)
AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE = (
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE
)
AGENT_SESSION_SEQUENTIAL_EXECUTION_PROFILE = (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TRUSTED_HOST_EXECUTION_PROFILE
)
AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_EXECUTION_PROFILE = (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE
)
AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE = (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE
)
AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE = (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE
)
AGENT_SESSION_TURN_EVENT_SOURCE = "kernel.conversation.runtime"
AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE = "kernel.conversation.turn.accepted"
AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE = "kernel.conversation.turn.dispatch_started"
AGENT_SESSION_TURN_CANCELLATION_REQUESTED_EVENT_TYPE = (
    "kernel.conversation.turn.cancellation_requested"
)
AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE = "kernel.conversation.turn.cancelled"
AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE = "kernel.conversation.turn.completed"
AGENT_SESSION_TURN_FAILED_EVENT_TYPE = "kernel.conversation.turn.failed"
AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE = "kernel.conversation.turn.outcome_unknown"
AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE = "kernel.conversation.turn.context_selected"
AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID = "conversation.turn.context_selection.v1"
AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_VERSION = 1
AGENT_SESSION_RENAMED_EVENT_TYPE = "kernel.conversation.session.renamed"
AGENT_SESSION_ARCHIVED_EVENT_TYPE = "kernel.conversation.session.archived"
AGENT_SESSION_RESTORED_EVENT_TYPE = "kernel.conversation.session.restored"
AGENT_SESSION_DELETED_EVENT_TYPE = "kernel.conversation.session.deleted"

CORE_CONVERSATION_TURN_BRANE_TYPE = "core.conversation.turn"
CORE_CONVERSATION_HAS_TURN_RELATION_TYPE = "core.conversation.has_turn"
CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE = "core.conversation.turn.submitted_message"
CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE = "core.conversation.turn.generated_message"
CORE_CONVERSATION_TURN_EXECUTED_AS_AGENT_RUN_RELATION_TYPE = (
    "core.conversation.turn.executed_as_agent_run"
)
CORE_MESSAGE_GENERATED_BY_AGENT_RUN_RELATION_TYPE = "core.message.generated_by_agent_run"
CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE = (
    "core.conversation.turn.input_artifact_version"
)
CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE = (
    "core.conversation.turn.generated_artifact_version"
)

MAX_SESSION_SELECTION_BYTES = 255
MAX_SESSION_DISPLAY_NAME_BYTES = 128
MAX_SESSION_TITLE_BYTES = 160
MAX_SESSION_REASON_BYTES = 256
TURN_REASON_CODE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
TIMESTAMP_PATTERN = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$"
)
ALLOWED_COMMAND_ORIGINS = frozenset({LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN})
RECORDED_COMMAND_ORIGINS = ALLOWED_COMMAND_ORIGINS | {"remote.channel", "managed.http"}


AGENT_SESSION_ARTIFACT_CONTEXT_SELECTION_SCHEMA_ID = (
    "conversation.turn.artifact_context_selection.v1"
)
AGENT_SESSION_ARTIFACT_CONTEXT_SELECTION_CONTRACT = {
    "schema_version": 1,
    "source": "completed_turns_current_non_archived_conversation",
    "eligible_relation_types": [
        CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
        CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,
    ],
    "deduplication": "exact_artifact_version_identity",
    "order": "chronological_first_appearance_then_position",
    "pending_priority": "newly_selected_unsent_exact_versions",
    "default_selection": "newest_eligible_versions_fill_remaining_capacity",
    "projection_completeness": "required_or_no_completed_context_artifacts",
    "capacity_omission": "not_manually_promotable",
    "artifact_count_limit": MAX_CONTEXTUAL_ARTIFACTS,
    "artifact_byte_limit": MAX_CONTEXTUAL_ARTIFACT_BYTES,
    "aggregate_byte_limit": MAX_CONTEXTUAL_ARTIFACT_AGGREGATE_BYTES,
    "exclusion": "exact_version_next_accepted_turn_only_disposable_shell_state",
}
AGENT_SESSION_ARTIFACT_CONTEXT_SELECTION_CONTRACT_DIGEST = (
    "sha256:"
    + hashlib.sha256(
        json.dumps(
            AGENT_SESSION_ARTIFACT_CONTEXT_SELECTION_CONTRACT,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
)

_CONTEXT_SELECTION_PROVIDER_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_CONTEXT_SELECTION_EVENT_KEYS = frozenset(
    {
        "schema_id",
        "schema_version",
        "turn_id",
        "conversation_id",
        "execution_profile",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "candidate_watermark",
        "hard_limit_digest",
        "truncated",
        "selected_pairs",
    }
)
_CONTEXT_SELECTION_CALLER_REQUIRED_KEYS = _CONTEXT_SELECTION_EVENT_KEYS - {
    "schema_id",
    "schema_version",
}
_CONTEXT_SELECTION_PAIR_KEYS = frozenset(
    {
        "position",
        "turn_id",
        "accepted_event_sequence",
        "submitted_message_id",
        "submitted_content_object_id",
        "output_message_id",
        "output_content_object_id",
        "pair_object_bytes",
        "pair_text_characters",
    }
)
_CONTEXT_SELECTION_EXECUTION_PROFILES = frozenset(
    {
        FUNCTION_TOOLS_PROFILE,
        CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
        INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
        UNIFIED_FUNCTION_TOOLS_PROFILE,
        OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
        AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
        AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
        AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
        AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_CONTEXTUAL_EXECUTION_PROFILE,
        AGENT_SESSION_SEQUENTIAL_EXECUTION_PROFILE,
        AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_EXECUTION_PROFILE,
        AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
        AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    }
)
_CONTEXT_SELECTION_EVENT_SEQUENCE_LIMIT = (1 << 63) - 1


class AgentSessionTurnState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    CANCELLATION_REQUESTED = "cancellation_requested"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    FAILED = "failed"
    OUTCOME_UNKNOWN = "outcome_unknown"


TERMINAL_AGENT_SESSION_TURN_STATES = frozenset(
    {
        AgentSessionTurnState.COMPLETED,
        AgentSessionTurnState.CANCELLED,
        AgentSessionTurnState.FAILED,
        AgentSessionTurnState.OUTCOME_UNKNOWN,
    }
)


class AgentSessionTurnValidationError(ValueError):
    """Raised when durable session-turn data violates the closed contract."""


@dataclass(frozen=True, slots=True)
class AgentSessionTurnSelection:
    preset_id: str
    preset_revision: str
    preset_display_name: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    model_id: str

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "preset_id", validate_preset_id(self.preset_id))
            object.__setattr__(
                self,
                "preset_revision",
                validate_preset_revision(self.preset_revision),
            )
        except AgentRunCompositionPresetValidationError as exc:
            raise AgentSessionTurnValidationError("turn preset identity is invalid.") from exc
        object.__setattr__(
            self,
            "preset_display_name",
            _bounded_text(
                "preset_display_name",
                self.preset_display_name,
                MAX_SESSION_DISPLAY_NAME_BYTES,
            ),
        )
        for field_name in (
            "agent_provider_id",
            "agent_provider_plugin_id",
            "model_provider_id",
            "model_provider_plugin_id",
            "model_id",
        ):
            object.__setattr__(
                self,
                field_name,
                _bounded_text(
                    field_name,
                    getattr(self, field_name),
                    MAX_SESSION_SELECTION_BYTES,
                ),
            )


@dataclass(frozen=True, slots=True)
class AgentSessionTurnAttachment:
    position: int
    artifact_id: str
    artifact_version_id: str
    content_object_id: str
    display_name: str
    media_type: str
    size_bytes: int

    def __post_init__(self) -> None:
        if type(self.position) is not int or not 1 <= self.position <= MAX_CONTEXTUAL_ARTIFACTS:
            raise AgentSessionTurnValidationError("attachment position is invalid.")
        object.__setattr__(
            self,
            "artifact_id",
            validate_uuid("artifact_id", self.artifact_id),
        )
        object.__setattr__(
            self,
            "artifact_version_id",
            validate_uuid("artifact_version_id", self.artifact_version_id),
        )
        object.__setattr__(
            self,
            "content_object_id",
            validate_object_id("content_object_id", self.content_object_id),
        )
        object.__setattr__(
            self,
            "display_name",
            _bounded_text(
                "attachment display_name",
                self.display_name,
                MAX_CONTEXTUAL_DISPLAY_NAME_BYTES,
            ),
        )
        object.__setattr__(
            self,
            "media_type",
            _bounded_text(
                "attachment media_type",
                self.media_type,
                MAX_CONTEXTUAL_MEDIA_TYPE_BYTES,
            ),
        )
        if (
            type(self.size_bytes) is not int
            or not 0 <= self.size_bytes <= MAX_CONTEXTUAL_ARTIFACT_BYTES
        ):
            raise AgentSessionTurnValidationError("attachment size_bytes is invalid.")


@dataclass(frozen=True, slots=True)
class AgentSessionTurnOutputArtifact:
    position: int
    artifact_id: str
    artifact_version_id: str
    content_object_id: str
    display_name: str
    media_type: str
    size_bytes: int

    def __post_init__(self) -> None:
        if type(self.position) is not int or not 1 <= self.position <= 4:
            raise AgentSessionTurnValidationError("output artifact position is invalid.")
        object.__setattr__(self, "artifact_id", validate_uuid("artifact_id", self.artifact_id))
        object.__setattr__(
            self,
            "artifact_version_id",
            validate_uuid("artifact_version_id", self.artifact_version_id),
        )
        object.__setattr__(
            self,
            "content_object_id",
            validate_object_id("content_object_id", self.content_object_id),
        )
        object.__setattr__(
            self,
            "display_name",
            _bounded_text("output artifact display_name", self.display_name, 255),
        )
        object.__setattr__(
            self,
            "media_type",
            _bounded_text("output artifact media_type", self.media_type, 127),
        )
        if (
            type(self.size_bytes) is not int
            or not 0 <= self.size_bytes <= AGENT_RUN_ARTIFACT_PUBLICATION_MAX_CONTENT_BYTES
        ):
            raise AgentSessionTurnValidationError("output artifact size_bytes is invalid.")


@dataclass(frozen=True, slots=True)
class AgentSessionRecord:
    conversation_id: str
    source_event_id: str
    created_at: str
    updated_at: str
    turn_count: int
    first_submitted_content_object_id: str | None = None
    latest_turn_id: str | None = None
    latest_turn_state: AgentSessionTurnState | None = None
    active_turn_id: str | None = None
    active_turn_state: AgentSessionTurnState | None = None
    title_override: str | None = None
    archived: bool = False
    session_revision: int = 1
    metadata_event_id: str | None = None
    metadata_event_sequence: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "conversation_id",
            validate_uuid("conversation_id", self.conversation_id),
        )
        object.__setattr__(
            self,
            "source_event_id",
            validate_uuid("source_event_id", self.source_event_id),
        )
        if not isinstance(self.created_at, str) or not self.created_at:
            raise AgentSessionTurnValidationError("session created_at is invalid.")
        if not isinstance(self.updated_at, str) or not self.updated_at:
            raise AgentSessionTurnValidationError("session updated_at is invalid.")
        if type(self.turn_count) is not int or self.turn_count < 0:
            raise AgentSessionTurnValidationError("session turn count is invalid.")
        if self.first_submitted_content_object_id is not None:
            object.__setattr__(
                self,
                "first_submitted_content_object_id",
                validate_object_id(
                    "first_submitted_content_object_id",
                    self.first_submitted_content_object_id,
                ),
            )
        for field_name in ("latest_turn_id", "active_turn_id"):
            value = getattr(self, field_name)
            if value is not None:
                object.__setattr__(self, field_name, validate_uuid(field_name, value))
        for id_field, state_field in (
            ("latest_turn_id", "latest_turn_state"),
            ("active_turn_id", "active_turn_state"),
        ):
            identity = getattr(self, id_field)
            state_value = getattr(self, state_field)
            if (identity is None) != (state_value is None):
                raise AgentSessionTurnValidationError(
                    f"{id_field} and {state_field} must be present together."
                )
            if state_value is not None:
                try:
                    state = AgentSessionTurnState(state_value)
                except (TypeError, ValueError) as exc:
                    raise AgentSessionTurnValidationError(f"{state_field} is invalid.") from exc
                object.__setattr__(self, state_field, state)
        if self.turn_count == 0 and self.latest_turn_id is not None:
            raise AgentSessionTurnValidationError("empty session has a latest turn.")
        if self.turn_count > 0 and self.latest_turn_id is None:
            raise AgentSessionTurnValidationError("non-empty session is missing its latest turn.")
        if self.title_override is not None:
            object.__setattr__(self, "title_override", validate_session_title(self.title_override))
        if type(self.archived) is not bool:
            raise AgentSessionTurnValidationError("session archived flag is invalid.")
        if type(self.session_revision) is not int or self.session_revision < 1:
            raise AgentSessionTurnValidationError("session revision is invalid.")
        if (self.metadata_event_id is None) != (self.metadata_event_sequence is None):
            raise AgentSessionTurnValidationError(
                "session metadata event identity and sequence must be present together."
            )
        if self.metadata_event_id is not None:
            object.__setattr__(
                self,
                "metadata_event_id",
                validate_uuid("metadata_event_id", self.metadata_event_id),
            )
            if type(self.metadata_event_sequence) is not int or self.metadata_event_sequence < 1:
                raise AgentSessionTurnValidationError("session metadata event sequence is invalid.")


@dataclass(frozen=True, slots=True)
class AgentSessionTurnRecord:
    turn_id: str
    conversation_id: str
    submitted_message_id: str
    submitted_content_object_id: str
    selection: AgentSessionTurnSelection
    state: AgentSessionTurnState
    revision: int
    command_origin: str
    accepted_event_id: str
    accepted_event_sequence: int
    latest_event_id: str
    latest_event_sequence: int
    reason_code: str
    reason: str
    created_at: str
    updated_at: str
    claimed_generation_id: str | None = None
    agent_run_invocation_id: str | None = None
    job_id: str | None = None
    run_id: str | None = None
    move_id: str | None = None
    output_message_id: str | None = None
    output_content_object_id: str | None = None
    started_at: str | None = None
    terminal_at: str | None = None
    attachments: tuple[AgentSessionTurnAttachment, ...] = ()
    attachment_egress_confirmed: bool = False
    execution_profile: str = AGENT_SESSION_EXECUTION_PROFILE
    conversation_authority_agent_provider_id: str | None = None
    conversation_authority_agent_provider_plugin_id: str | None = None
    web_presenter_session_id: str | None = None

    def __post_init__(self) -> None:
        for field_name in (
            "turn_id",
            "conversation_id",
            "submitted_message_id",
            "accepted_event_id",
            "latest_event_id",
        ):
            object.__setattr__(
                self, field_name, validate_uuid(field_name, getattr(self, field_name))
            )
        object.__setattr__(
            self,
            "submitted_content_object_id",
            validate_object_id(
                "submitted_content_object_id",
                self.submitted_content_object_id,
            ),
        )
        if not isinstance(self.selection, AgentSessionTurnSelection):
            raise AgentSessionTurnValidationError("selection must be an AgentSessionTurnSelection.")
        authority_provider_id = self.conversation_authority_agent_provider_id
        authority_provider_plugin_id = self.conversation_authority_agent_provider_plugin_id
        if authority_provider_id is None and authority_provider_plugin_id is None:
            authority_provider_id = self.selection.agent_provider_id
            authority_provider_plugin_id = self.selection.agent_provider_plugin_id
        elif authority_provider_id is None or authority_provider_plugin_id is None:
            raise AgentSessionTurnValidationError(
                "conversation authority Agent provider identity is incomplete."
            )
        object.__setattr__(
            self,
            "conversation_authority_agent_provider_id",
            _bounded_text(
                "conversation_authority_agent_provider_id",
                authority_provider_id,
                MAX_SESSION_SELECTION_BYTES,
            ),
        )
        object.__setattr__(
            self,
            "conversation_authority_agent_provider_plugin_id",
            _bounded_text(
                "conversation_authority_agent_provider_plugin_id",
                authority_provider_plugin_id,
                MAX_SESSION_SELECTION_BYTES,
            ),
        )
        if authority_provider_plugin_id != self.selection.agent_provider_plugin_id:
            raise AgentSessionTurnValidationError(
                "conversation authority and execution Agent providers must share one plugin."
            )
        try:
            state = AgentSessionTurnState(self.state)
        except (TypeError, ValueError) as exc:
            raise AgentSessionTurnValidationError("turn state is invalid.") from exc
        object.__setattr__(self, "state", state)
        if type(self.revision) is not int or self.revision < 1:
            raise AgentSessionTurnValidationError("turn revision must be a positive integer.")
        if self.command_origin not in RECORDED_COMMAND_ORIGINS:
            raise AgentSessionTurnValidationError("turn command origin is invalid.")
        for field_name in ("accepted_event_sequence", "latest_event_sequence"):
            value = getattr(self, field_name)
            if type(value) is not int or value < 1:
                raise AgentSessionTurnValidationError(f"{field_name} must be a positive integer.")
        if self.latest_event_sequence < self.accepted_event_sequence:
            raise AgentSessionTurnValidationError("latest event must not precede accepted event.")
        object.__setattr__(self, "reason_code", validate_reason_code(self.reason_code))
        object.__setattr__(
            self,
            "reason",
            _bounded_text("reason", self.reason, MAX_SESSION_REASON_BYTES),
        )
        object.__setattr__(self, "created_at", validate_timestamp(self.created_at))
        object.__setattr__(self, "updated_at", validate_timestamp(self.updated_at))
        if self.updated_at < self.created_at:
            raise AgentSessionTurnValidationError("updated_at must not precede created_at.")

        for field_name in (
            "claimed_generation_id",
            "agent_run_invocation_id",
            "job_id",
            "run_id",
            "move_id",
            "output_message_id",
        ):
            value = getattr(self, field_name)
            if value is not None:
                object.__setattr__(self, field_name, validate_uuid(field_name, value))
        if self.output_content_object_id is not None:
            object.__setattr__(
                self,
                "output_content_object_id",
                validate_object_id(
                    "output_content_object_id",
                    self.output_content_object_id,
                ),
            )
        for field_name in ("started_at", "terminal_at"):
            value = getattr(self, field_name)
            if value is not None:
                object.__setattr__(self, field_name, validate_timestamp(value))

        attachments = validate_agent_session_turn_attachments(
            self.attachments,
            attachment_egress_confirmed=self.attachment_egress_confirmed,
        )
        object.__setattr__(self, "attachments", attachments)
        if self.execution_profile not in (
            *AGENT_RUN_SUPPORTED_SINGLE_MOVE_EXECUTION_PROFILES,
            *AGENT_RUN_SUPPORTED_SEQUENTIAL_EXECUTION_PROFILES,
        ):
            raise AgentSessionTurnValidationError("turn execution profile is unsupported.")
        if self.command_origin == "managed.http" and (
            self.execution_profile
            not in (AGENT_SESSION_EXECUTION_PROFILE, AGENT_SESSION_CONTEXTUAL_EXECUTION_PROFILE)
            or self.web_presenter_session_id is not None
        ):
            raise AgentSessionTurnValidationError("managed turn execution profile is unavailable.")
        if not agent_run_execution_profile_is_sequential(
            self.execution_profile
        ) and agent_run_execution_profile_is_contextual(self.execution_profile) != bool(
            attachments
        ):
            raise AgentSessionTurnValidationError(
                "turn execution profile does not match its accepted attachments."
            )
        if self.web_presenter_session_id is not None:
            object.__setattr__(
                self,
                "web_presenter_session_id",
                validate_uuid(
                    "web_presenter_session_id",
                    self.web_presenter_session_id,
                ),
            )
            if (
                self.command_origin != LOCAL_HTTP_COMMAND_ORIGIN
                or not agent_run_execution_profile_is_sequential(self.execution_profile)
            ):
                raise AgentSessionTurnValidationError(
                    "Web presenter session binding is valid only for local HTTP sequential turns."
                )

        _validate_record_shape(self)


def new_worker_generation_id() -> str:
    return str(uuid.uuid4())


def validate_agent_session_turn_attachments(
    attachments: Sequence[AgentSessionTurnAttachment],
    *,
    attachment_egress_confirmed: bool,
) -> tuple[AgentSessionTurnAttachment, ...]:
    try:
        normalized = tuple(attachments)
    except TypeError as exc:
        raise AgentSessionTurnValidationError("turn attachments are invalid.") from exc
    if len(normalized) > MAX_CONTEXTUAL_ARTIFACTS or any(
        type(item) is not AgentSessionTurnAttachment for item in normalized
    ):
        raise AgentSessionTurnValidationError("turn attachments are invalid.")
    if tuple(item.position for item in normalized) != tuple(range(1, len(normalized) + 1)):
        raise AgentSessionTurnValidationError(
            "turn attachment positions must be contiguous and ordered."
        )
    if sum(item.size_bytes for item in normalized) > MAX_CONTEXTUAL_ARTIFACT_AGGREGATE_BYTES:
        raise AgentSessionTurnValidationError("turn attachment bytes exceed the aggregate limit.")
    if type(attachment_egress_confirmed) is not bool:
        raise AgentSessionTurnValidationError("attachment egress confirmation is invalid.")
    if bool(normalized) != attachment_egress_confirmed:
        raise AgentSessionTurnValidationError(
            "attachment egress confirmation must match the accepted attachments."
        )
    return normalized


def validate_uuid(field_name: str, value: Any) -> str:
    if not isinstance(value, str) or value != value.strip():
        raise AgentSessionTurnValidationError(f"{field_name} must be a canonical UUID.")
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError) as exc:
        raise AgentSessionTurnValidationError(f"{field_name} must be a canonical UUID.") from exc
    if str(parsed) != value:
        raise AgentSessionTurnValidationError(f"{field_name} must be a canonical UUID.")
    return value


def validate_object_id(field_name: str, value: Any) -> str:
    try:
        object_id = ObjectId(value)
    except (ObjectIdValidationError, TypeError) as exc:
        raise AgentSessionTurnValidationError(
            f"{field_name} must be a lowercase SHA-256 object id."
        ) from exc
    return object_id.value


def validate_timestamp(value: Any) -> str:
    if not isinstance(value, str) or TIMESTAMP_PATTERN.fullmatch(value) is None:
        raise AgentSessionTurnValidationError("timestamp must be canonical UTC milliseconds.")
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ")
    except ValueError as exc:
        raise AgentSessionTurnValidationError(
            "timestamp must be canonical UTC milliseconds."
        ) from exc
    return value


def validate_reason_code(value: Any) -> str:
    if not isinstance(value, str) or TURN_REASON_CODE_PATTERN.fullmatch(value) is None:
        raise AgentSessionTurnValidationError("turn reason code is invalid.")
    return value


def validate_session_title(value: Any) -> str:
    return _bounded_text("session title", value, MAX_SESSION_TITLE_BYTES)


def turn_event_payload(value: Mapping[str, Any]) -> Mapping[str, Any]:
    payload = dict(value)
    payload["schema_version"] = 1
    try:
        validate_payload(payload)
    except Exception as exc:
        raise AgentSessionTurnValidationError("turn event payload is invalid.") from exc
    return payload


def context_selection_event_payload(value: Mapping[str, Any]) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise AgentSessionTurnValidationError("context selection event payload must be an object.")
    input_keys = frozenset(value.keys())
    if (
        any(type(key) is not str for key in input_keys)
        or not _CONTEXT_SELECTION_CALLER_REQUIRED_KEYS.issubset(input_keys)
        or not input_keys.issubset(_CONTEXT_SELECTION_EVENT_KEYS)
    ):
        raise AgentSessionTurnValidationError("context selection event payload fields are invalid.")
    if "schema_id" in value and (
        type(value["schema_id"]) is not str
        or value["schema_id"] != AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID
    ):
        raise AgentSessionTurnValidationError("context selection schema id is invalid.")
    if "schema_version" in value and (
        type(value["schema_version"]) is not int
        or value["schema_version"] != AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_VERSION
    ):
        raise AgentSessionTurnValidationError("context selection schema version is invalid.")

    payload = dict(value)
    payload["schema_id"] = AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID
    payload["schema_version"] = AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_VERSION
    for field_name in ("turn_id", "conversation_id"):
        if type(payload[field_name]) is not str:
            raise AgentSessionTurnValidationError(f"context selection {field_name} is invalid.")
        payload[field_name] = validate_uuid(
            f"context selection {field_name}",
            payload[field_name],
        )
    if (
        type(payload["execution_profile"]) is not str
        or payload["execution_profile"] not in _CONTEXT_SELECTION_EXECUTION_PROFILES
    ):
        raise AgentSessionTurnValidationError("context selection execution profile is invalid.")
    for field_name in ("agent_provider_id", "agent_provider_plugin_id"):
        provider_id = payload[field_name]
        if (
            type(provider_id) is not str
            or _CONTEXT_SELECTION_PROVIDER_ID_PATTERN.fullmatch(provider_id) is None
            or len(provider_id.encode("utf-8")) > MAX_SESSION_SELECTION_BYTES
        ):
            raise AgentSessionTurnValidationError(f"context selection {field_name} is invalid.")
    candidate_watermark = payload["candidate_watermark"]
    if (
        type(candidate_watermark) is not int
        or not 1 <= candidate_watermark <= _CONTEXT_SELECTION_EVENT_SEQUENCE_LIMIT
    ):
        raise AgentSessionTurnValidationError("context selection candidate watermark is invalid.")
    if (
        type(payload["hard_limit_digest"]) is not str
        or payload["hard_limit_digest"] != AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST
    ):
        raise AgentSessionTurnValidationError("context selection hard-limit digest is invalid.")
    if type(payload["truncated"]) is not bool:
        raise AgentSessionTurnValidationError("context selection truncated flag is invalid.")
    selected_pairs = payload.get("selected_pairs")
    if (
        type(selected_pairs) is not list
        or len(selected_pairs) > AGENT_SESSION_HISTORY_SELECTED_TURN_LIMIT
    ):
        raise AgentSessionTurnValidationError("context selection pairs are invalid.")

    normalized_pairs: list[Mapping[str, Any]] = []
    selected_turn_ids: set[str] = set()
    selected_message_ids: set[str] = set()
    previous_event_sequence = 0
    aggregate_object_bytes = 0
    aggregate_text_characters = 0
    for position, pair in enumerate(selected_pairs, start=1):
        if not isinstance(pair, Mapping) or frozenset(pair.keys()) != (
            _CONTEXT_SELECTION_PAIR_KEYS
        ):
            raise AgentSessionTurnValidationError("context selection pair fields are invalid.")
        normalized_pair = dict(pair)
        if type(normalized_pair["position"]) is not int or (
            normalized_pair["position"] != position
        ):
            raise AgentSessionTurnValidationError("context selection pair positions are invalid.")
        if type(normalized_pair["turn_id"]) is not str:
            raise AgentSessionTurnValidationError("context selection pair turn_id is invalid.")
        pair_turn_id = validate_uuid(
            "context selection pair turn_id",
            normalized_pair["turn_id"],
        )
        if pair_turn_id == payload["turn_id"] or pair_turn_id in selected_turn_ids:
            raise AgentSessionTurnValidationError(
                "context selection pair turn identities are invalid."
            )
        selected_turn_ids.add(pair_turn_id)
        accepted_event_sequence = normalized_pair["accepted_event_sequence"]
        if (
            type(accepted_event_sequence) is not int
            or accepted_event_sequence <= previous_event_sequence
            or accepted_event_sequence >= candidate_watermark
            or accepted_event_sequence > _CONTEXT_SELECTION_EVENT_SEQUENCE_LIMIT
        ):
            raise AgentSessionTurnValidationError(
                "context selection pair event sequence is invalid."
            )
        previous_event_sequence = accepted_event_sequence
        for message_field in ("submitted_message_id", "output_message_id"):
            if type(normalized_pair[message_field]) is not str:
                raise AgentSessionTurnValidationError(
                    f"context selection pair {message_field} is invalid."
                )
            message_id = validate_uuid(
                f"context selection pair {message_field}",
                normalized_pair[message_field],
            )
            if message_id in selected_message_ids:
                raise AgentSessionTurnValidationError(
                    "context selection pair message identities are invalid."
                )
            selected_message_ids.add(message_id)
        for object_field in (
            "submitted_content_object_id",
            "output_content_object_id",
        ):
            if type(normalized_pair[object_field]) is not str:
                raise AgentSessionTurnValidationError(
                    f"context selection pair {object_field} is invalid."
                )
            normalized_pair[object_field] = validate_object_id(
                f"context selection pair {object_field}",
                normalized_pair[object_field],
            )
        pair_object_bytes = normalized_pair["pair_object_bytes"]
        if (
            type(pair_object_bytes) is not int
            or not 1 <= pair_object_bytes <= AGENT_SESSION_HISTORY_AGGREGATE_OBJECT_BYTE_LIMIT
        ):
            raise AgentSessionTurnValidationError(
                "context selection pair object bytes are invalid."
            )
        pair_text_characters = normalized_pair["pair_text_characters"]
        if (
            type(pair_text_characters) is not int
            or not 1 <= pair_text_characters <= AGENT_SESSION_HISTORY_TEXT_CHARACTER_LIMIT
        ):
            raise AgentSessionTurnValidationError(
                "context selection pair text characters are invalid."
            )
        aggregate_object_bytes += pair_object_bytes
        aggregate_text_characters += pair_text_characters
        if (
            aggregate_object_bytes > AGENT_SESSION_HISTORY_AGGREGATE_OBJECT_BYTE_LIMIT
            or aggregate_text_characters > AGENT_SESSION_HISTORY_TEXT_CHARACTER_LIMIT
        ):
            raise AgentSessionTurnValidationError(
                "context selection pair aggregates exceed the hard limits."
            )
        normalized_pairs.append(normalized_pair)
    payload["selected_pairs"] = normalized_pairs
    try:
        validate_payload(payload)
    except Exception as exc:
        raise AgentSessionTurnValidationError(
            "context selection event payload is invalid."
        ) from exc
    return payload


def _bounded_text(field_name: str, value: Any, maximum_bytes: int) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise AgentSessionTurnValidationError(
            f"{field_name} must not be empty, padded, or contain control characters."
        )
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise AgentSessionTurnValidationError(f"{field_name} must be valid UTF-8.") from exc
    if len(encoded) > maximum_bytes:
        raise AgentSessionTurnValidationError(f"{field_name} is too long.")
    return value


def _validate_record_shape(record: AgentSessionTurnRecord) -> None:
    state = record.state
    if state is AgentSessionTurnState.QUEUED:
        if any(
            value is not None
            for value in (
                record.claimed_generation_id,
                record.agent_run_invocation_id,
                record.job_id,
                record.run_id,
                record.move_id,
                record.output_message_id,
                record.output_content_object_id,
                record.started_at,
                record.terminal_at,
            )
        ):
            raise AgentSessionTurnValidationError("queued turn contains execution state.")
        return

    if state in {
        AgentSessionTurnState.RUNNING,
        AgentSessionTurnState.CANCELLATION_REQUESTED,
    }:
        if record.claimed_generation_id is None or record.started_at is None:
            raise AgentSessionTurnValidationError(
                "dispatched turn is missing its generation claim."
            )
        if any(
            value is not None
            for value in (
                record.output_message_id,
                record.output_content_object_id,
                record.terminal_at,
            )
        ):
            raise AgentSessionTurnValidationError("active turn contains terminal state.")
        return

    if state not in TERMINAL_AGENT_SESSION_TURN_STATES or record.terminal_at is None:
        raise AgentSessionTurnValidationError("terminal turn shape is invalid.")
    if state is AgentSessionTurnState.COMPLETED:
        if any(
            value is None
            for value in (
                record.agent_run_invocation_id,
                record.job_id,
                record.run_id,
                record.move_id,
                record.output_message_id,
                record.output_content_object_id,
            )
        ):
            raise AgentSessionTurnValidationError("completed turn is missing durable output facts.")
    elif record.output_message_id is not None or record.output_content_object_id is not None:
        raise AgentSessionTurnValidationError("unsuccessful turn must not contain output message.")
    if state is AgentSessionTurnState.CANCELLED and (
        (record.claimed_generation_id is None) != (record.started_at is None)
    ):
        raise AgentSessionTurnValidationError("cancelled turn dispatch identity is incomplete.")
