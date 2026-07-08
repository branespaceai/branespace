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
class CapabilityResultMessageAppendResult:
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
    capability_result_provenance_relation_id: str
    trace_event_id: str
    trace_event_type: str
    trace_invocation_id: str | None
    trace_invocation_state: str
    trace_capability_name: str
    trace_selected_provider_id: str | None
    trace_selected_provider_plugin_id: str | None


@dataclass(frozen=True)
class ModelCapabilityRequestCausalityRecordResult:
    app_home: Path
    command_name: str
    command_origin: str
    state: str
    relation_id: str
    relation_type: str
    relation_source_event_id: str
    relation_created_at: str
    model_invocation_event_id: str
    model_invocation_event_type: str
    model_invocation_id: str
    selected_provider_id: str
    selected_provider_plugin_id: str
    selected_model_id: str
    capability_invocation_trace_event_id: str
    trace_event_type: str
    trace_invocation_id: str | None
    trace_invocation_state: str
    trace_capability_name: str
    trace_selected_provider_id: str | None
    trace_selected_provider_plugin_id: str | None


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
class ContextBoundConversationModelTurnResult:
    app_home: Path
    command_name: str
    command_origin: str
    state: str
    reason: str
    conversation_id: str
    selected_context_message_ids: tuple[str, ...]
    context_requested_message_limit: int
    context_effective_message_limit: int
    context_requested_text_character_budget: int
    context_effective_text_character_budget: int
    context_included_count: int
    context_omitted_count: int
    context_oldest_cursor: int | None
    context_newest_cursor: int | None
    context_has_older: bool
    submitted_message_id: str | None
    submitted_content_object_id: str | None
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
    input_provenance_relation_ids: tuple[str, ...]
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
class LocalMainConversationResult:
    app_home: Path
    command_name: str | None
    command_origin: str | None
    state: str
    database_error: str | None
    conversation_id: str | None
    brane_type: str | None
    source_event_id: str | None
    created_at: str | None
    designation_relation_id: str | None
    relation_type: str | None
    designation_count: int
    diagnostic: str | None


@dataclass(frozen=True)
class LocalMainConversationWindowResult:
    app_home: Path
    database_error: str | None
    state: str
    conversation_id: str | None
    mode: str
    limit: int
    before_cursor: int | None
    returned_count: int
    oldest_cursor: int | None
    newest_cursor: int | None
    has_older: bool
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


@dataclass(frozen=True)
class TerminalModelInvocationEventInspectResult:
    event_id: str
    found: bool
    event_type: str | None
    sequence: int | None
    created_at: str | None
    terminal_state: str | None
    caller_plugin_id: str | None
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_model_id: str | None
    request_schema_id: str | None
    response_schema_id: str | None
    provider_class: str | None
    data_egress_class: str | None
    connection_type_id: str | None
    authority_scope_schema_id: str | None
    authority_scope_digest: str | None
    terminal_reason: str | None
    event_error: str | None


@dataclass(frozen=True)
class CapabilityInvocationTraceInspectResult:
    event_id: str
    found: bool
    event_type: str | None
    sequence: int | None
    created_at: str | None
    invocation_id: str | None
    command_name: str | None
    command_origin: str | None
    caller_plugin_id: str | None
    capability_name: str | None
    requested_provider_id: str | None
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_capability_name: str | None
    selected_risk_class: str | None
    invocation_state: str | None
    invocation_reason: str | None
    provider_error_type: str | None
    provider_error_reason: str | None
    response_error: str | None
    payload_persisted: bool | None
    response_data_persisted: bool | None
    event_error: str | None


@dataclass(frozen=True)
class MessageModelProvenanceRelationResult:
    relation_id: str
    relation_type: str
    source_event_id: str
    created_at: str
    message_id: str | None
    terminal_event_id: str | None
    relation_error: str | None
    terminal_event: TerminalModelInvocationEventInspectResult


@dataclass(frozen=True)
class MessageModelProvenanceInspectResult:
    app_home: Path
    database_error: str | None
    message_id: str
    found: bool
    brane_type: str | None
    source_event_id: str | None
    created_at: str | None
    type_error: str | None
    relation_count: int
    relations: tuple[MessageModelProvenanceRelationResult, ...]


@dataclass(frozen=True)
class ModelInvocationMessageLinksInspectResult:
    app_home: Path
    database_error: str | None
    terminal_event_id: str
    terminal_event: TerminalModelInvocationEventInspectResult
    relation_count: int
    relations: tuple[MessageModelProvenanceRelationResult, ...]


@dataclass(frozen=True)
class MessageCapabilityResultProvenanceRelationResult:
    relation_id: str
    relation_type: str
    source_event_id: str
    created_at: str
    message_id: str | None
    trace_event_id: str | None
    relation_error: str | None
    trace_event: CapabilityInvocationTraceInspectResult


@dataclass(frozen=True)
class MessageCapabilityResultProvenanceInspectResult:
    app_home: Path
    database_error: str | None
    message_id: str
    found: bool
    brane_type: str | None
    source_event_id: str | None
    created_at: str | None
    type_error: str | None
    relation_count: int
    relations: tuple[MessageCapabilityResultProvenanceRelationResult, ...]


@dataclass(frozen=True)
class CapabilityInvocationMessageLinksInspectResult:
    app_home: Path
    database_error: str | None
    trace_event_id: str
    trace_event: CapabilityInvocationTraceInspectResult
    relation_count: int
    relations: tuple[MessageCapabilityResultProvenanceRelationResult, ...]


@dataclass(frozen=True)
class ModelCapabilityRequestCausalityRelationResult:
    relation_id: str
    relation_type: str
    source_event_id: str
    created_at: str
    model_invocation_event_id: str | None
    capability_invocation_trace_event_id: str | None
    relation_error: str | None
    model_invocation_event: TerminalModelInvocationEventInspectResult
    trace_event: CapabilityInvocationTraceInspectResult


@dataclass(frozen=True)
class ModelInvocationCapabilityRequestLinksInspectResult:
    app_home: Path
    database_error: str | None
    model_invocation_event_id: str
    model_invocation_event: TerminalModelInvocationEventInspectResult
    relation_count: int
    relations: tuple[ModelCapabilityRequestCausalityRelationResult, ...]


@dataclass(frozen=True)
class CapabilityInvocationModelRequestLinksInspectResult:
    app_home: Path
    database_error: str | None
    capability_invocation_trace_event_id: str
    trace_event: CapabilityInvocationTraceInspectResult
    relation_count: int
    relations: tuple[ModelCapabilityRequestCausalityRelationResult, ...]


@dataclass(frozen=True)
class TurnStepChainInspectResult:
    app_home: Path
    database_error: str | None
    model_invocation_event_id: str
    capability_invocation_trace_event_id: str
    capability_result_message_id: str | None
    follow_up_model_invocation_event_id: str | None
    model_invocation_event: TerminalModelInvocationEventInspectResult
    trace_event: CapabilityInvocationTraceInspectResult
    causality_relation_count: int
    causality_relations: tuple[ModelCapabilityRequestCausalityRelationResult, ...]
    causality_diagnostic: str | None
    capability_result_message_relation_ids: tuple[str, ...]
    capability_result_message_ids: tuple[str, ...]
    capability_result_message_selected: bool | None
    capability_result_message_diagnostic: str | None
    follow_up_model_invocation_event: TerminalModelInvocationEventInspectResult | None
    follow_up_input_relation_ids: tuple[str, ...]
    follow_up_input_message_ids: tuple[str, ...]
    follow_up_result_input_message_ids: tuple[str, ...]
    follow_up_diagnostic: str | None


@dataclass(frozen=True)
class ContextPreviewContentResult:
    relation_id: str
    object_id: str | None
    content_state: str
    content_schema_id: str | None
    text_block_count: int
    text_character_count: int
    content_error: str | None
    text_blocks: tuple[str, ...]


@dataclass(frozen=True)
class ContextPreviewMessageResult:
    relation_id: str
    relation_type: str
    source_event_id: str
    source_event_sequence: int
    message_id: str | None
    relation_error: str | None
    included: bool
    omission_reason: str | None
    text_character_count: int
    content_objects: tuple[ContextPreviewContentResult, ...]


@dataclass(frozen=True)
class ContextPreviewResult:
    app_home: Path
    command_name: str
    command_origin: str
    database_error: str | None
    conversation_id: str
    found: bool
    brane_type: str | None
    source_event_id: str | None
    created_at: str | None
    type_error: str | None
    mode: str
    requested_message_limit: int
    effective_message_limit: int
    requested_text_character_budget: int
    effective_text_character_budget: int
    fetched_count: int
    candidate_count: int
    included_count: int
    omitted_count: int
    oldest_cursor: int | None
    newest_cursor: int | None
    has_older: bool
    reveal_selected_text: bool
    messages: tuple[ContextPreviewMessageResult, ...]
