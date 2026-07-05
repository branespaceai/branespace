from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class TextMessageCreationResult:
    app_home: Path
    command_name: str
    command_origin: str
    content_schema_id: str
    conversation_id: str
    message_id: str
    content_object_id: str
    content_size_bytes: int
    conversation_message_relation_id: str
    message_content_relation_id: str


@dataclass(frozen=True)
class TextMessageAppendResult:
    app_home: Path
    command_name: str
    command_origin: str
    content_schema_id: str
    conversation_id: str
    message_id: str
    content_object_id: str
    content_size_bytes: int
    conversation_message_relation_id: str
    message_content_relation_id: str


@dataclass(frozen=True)
class ConversationModelTurnResult:
    app_home: Path
    command_name: str
    command_origin: str
    state: str
    reason: str
    conversation_id: str
    user_message_id: str | None
    user_content_object_id: str | None
    model_invocation_id: str | None
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_model_id: str
    terminal_event_id: str | None
    terminal_event_type: str | None
    trace_state: str | None
    trace_event_id: str | None
    model_output_message_id: str | None
    output_content_object_id: str | None
    input_provenance_relation_id: str | None
    output_provenance_relation_id: str | None
    output_text_blocks: tuple[str, ...]


@dataclass(frozen=True)
class ConversationListEntryResult:
    conversation_id: str
    brane_type: str
    source_event_id: str
    created_at: str


@dataclass(frozen=True)
class ConversationListResult:
    app_home: Path
    database_error: str | None
    limit: int
    returned_count: int
    conversations: tuple[ConversationListEntryResult, ...]


@dataclass(frozen=True)
class ConversationMessageLinkResult:
    relation_id: str
    relation_type: str
    source_event_id: str
    created_at: str
    message_id: str | None
    relation_error: str | None


@dataclass(frozen=True)
class ConversationInspectResult:
    app_home: Path
    database_error: str | None
    conversation_id: str
    found: bool
    brane_type: str | None
    source_event_id: str | None
    created_at: str | None
    type_error: str | None
    message_count: int
    messages: tuple[ConversationMessageLinkResult, ...]


@dataclass(frozen=True)
class MessageContentObjectResult:
    relation_id: str
    relation_type: str
    source_event_id: str
    created_at: str
    object_id: str | None
    content_state: str
    size_bytes: int | None
    content_error: str | None
    content_schema_id: str | None
    text_blocks: tuple[str, ...]


@dataclass(frozen=True)
class ConversationWindowMessageResult:
    relation_id: str
    relation_type: str
    source_event_id: str
    source_event_sequence: int
    message_id: str | None
    relation_error: str | None
    content_object_count: int
    content_objects: tuple[MessageContentObjectResult, ...]


@dataclass(frozen=True)
class ConversationMessageWindowResult:
    app_home: Path
    database_error: str | None
    conversation_id: str
    found: bool
    brane_type: str | None
    source_event_id: str | None
    created_at: str | None
    type_error: str | None
    limit: int
    after_cursor: int | None
    returned_count: int
    next_cursor: int | None
    has_more: bool
    include_content: bool
    messages: tuple[ConversationWindowMessageResult, ...]


@dataclass(frozen=True)
class MessageInspectResult:
    app_home: Path
    database_error: str | None
    message_id: str
    include_content: bool
    found: bool
    brane_type: str | None
    source_event_id: str | None
    created_at: str | None
    type_error: str | None
    content_object_count: int
    content_objects: tuple[MessageContentObjectResult, ...]
