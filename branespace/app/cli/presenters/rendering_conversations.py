from __future__ import annotations

import json
from collections.abc import Sequence

from branespace.app.cli.presenters.rendering_invocations import (
    capability_invocation_trace_event_payload,
    capability_result_provenance_relation_payload,
    model_capability_request_relation_payload,
    provenance_relation_payload,
    terminal_model_invocation_event_payload,
)
from branespace.app.services.agents.conversations import (
    CapabilityInvocationMessageLinksInspectResult,
    CapabilityInvocationModelRequestLinksInspectResult,
    CapabilityResultMessageAppendResult,
    ContextBoundConversationModelTurnResult,
    ContextPreviewResult,
    ConversationInspectResult,
    ConversationListResult,
    ConversationMessageWindowResult,
    ConversationModelTurnResult,
    ConversationWindowMessageResult,
    LocalMainConversationResult,
    LocalMainConversationWindowResult,
    MessageCapabilityResultProvenanceInspectResult,
    MessageInspectResult,
    MessageModelProvenanceInspectResult,
    ModelCapabilityRequestCausalityRecordResult,
    ModelInvocationCapabilityRequestLinksInspectResult,
    ModelInvocationMessageLinksInspectResult,
    TextMessageAppendResult,
    TextMessageCreationResult,
)


def print_text_message_creation_result(result: TextMessageCreationResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "command_name": result.command_name,
                "command_origin": result.command_origin,
                "content_schema_id": result.content_schema_id,
                "conversation_id": result.conversation_id,
                "message_id": result.message_id,
                "content_object_id": result.content_object_id,
                "content_size_bytes": result.content_size_bytes,
                "conversation_message_relation_id": result.conversation_message_relation_id,
                "message_content_relation_id": result.message_content_relation_id,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_text_message_append_result(result: TextMessageAppendResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "command_name": result.command_name,
                "command_origin": result.command_origin,
                "content_schema_id": result.content_schema_id,
                "conversation_id": result.conversation_id,
                "message_id": result.message_id,
                "content_object_id": result.content_object_id,
                "content_size_bytes": result.content_size_bytes,
                "conversation_message_relation_id": result.conversation_message_relation_id,
                "message_content_relation_id": result.message_content_relation_id,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_capability_result_message_append_result(
    result: CapabilityResultMessageAppendResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "command_name": result.command_name,
                "command_origin": result.command_origin,
                "content_schema_id": result.content_schema_id,
                "conversation_id": result.conversation_id,
                "message_id": result.message_id,
                "content_object_id": result.content_object_id,
                "content_size_bytes": result.content_size_bytes,
                "conversation_message_relation_id": result.conversation_message_relation_id,
                "message_content_relation_id": result.message_content_relation_id,
                "capability_result_provenance_relation_id": (
                    result.capability_result_provenance_relation_id
                ),
                "trace_event_id": result.trace_event_id,
                "trace_event_type": result.trace_event_type,
                "trace_invocation_id": result.trace_invocation_id,
                "trace_invocation_state": result.trace_invocation_state,
                "trace_capability_name": result.trace_capability_name,
                "trace_selected_provider_id": result.trace_selected_provider_id,
                "trace_selected_provider_plugin_id": (result.trace_selected_provider_plugin_id),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_model_capability_request_causality_result(
    result: ModelCapabilityRequestCausalityRecordResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "command_name": result.command_name,
                "command_origin": result.command_origin,
                "state": result.state,
                "relation_id": result.relation_id,
                "relation_type": result.relation_type,
                "relation_source_event_id": result.relation_source_event_id,
                "relation_created_at": result.relation_created_at,
                "model_invocation_event_id": result.model_invocation_event_id,
                "model_invocation_event_type": result.model_invocation_event_type,
                "model_invocation_id": result.model_invocation_id,
                "selected_provider_id": result.selected_provider_id,
                "selected_provider_plugin_id": result.selected_provider_plugin_id,
                "selected_model_id": result.selected_model_id,
                "capability_invocation_trace_event_id": (
                    result.capability_invocation_trace_event_id
                ),
                "trace_event_type": result.trace_event_type,
                "trace_invocation_id": result.trace_invocation_id,
                "trace_invocation_state": result.trace_invocation_state,
                "trace_capability_name": result.trace_capability_name,
                "trace_selected_provider_id": result.trace_selected_provider_id,
                "trace_selected_provider_plugin_id": (result.trace_selected_provider_plugin_id),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_conversation_model_turn_result(result: ConversationModelTurnResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "command_name": result.command_name,
                "command_origin": result.command_origin,
                "state": result.state,
                "reason": result.reason,
                "conversation_id": result.conversation_id,
                "user_message_id": result.user_message_id,
                "user_content_object_id": result.user_content_object_id,
                "model_invocation_id": result.model_invocation_id,
                "selected_provider_id": result.selected_provider_id,
                "selected_provider_plugin_id": result.selected_provider_plugin_id,
                "selected_model_id": result.selected_model_id,
                "terminal_event_id": result.terminal_event_id,
                "terminal_event_type": result.terminal_event_type,
                "trace_state": result.trace_state,
                "trace_event_id": result.trace_event_id,
                "model_output_message_id": result.model_output_message_id,
                "output_content_object_id": result.output_content_object_id,
                "input_provenance_relation_id": result.input_provenance_relation_id,
                "output_provenance_relation_id": result.output_provenance_relation_id,
                "output_text_blocks": list(result.output_text_blocks),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_context_bound_conversation_model_turn_result(
    result: ContextBoundConversationModelTurnResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "command_name": result.command_name,
                "command_origin": result.command_origin,
                "state": result.state,
                "reason": result.reason,
                "conversation_id": result.conversation_id,
                "selected_context_message_ids": list(result.selected_context_message_ids),
                "context_requested_message_limit": result.context_requested_message_limit,
                "context_effective_message_limit": result.context_effective_message_limit,
                "context_requested_text_character_budget": (
                    result.context_requested_text_character_budget
                ),
                "context_effective_text_character_budget": (
                    result.context_effective_text_character_budget
                ),
                "context_included_count": result.context_included_count,
                "context_omitted_count": result.context_omitted_count,
                "context_oldest_cursor": result.context_oldest_cursor,
                "context_newest_cursor": result.context_newest_cursor,
                "context_has_older": result.context_has_older,
                "submitted_message_id": result.submitted_message_id,
                "submitted_content_object_id": result.submitted_content_object_id,
                "model_invocation_id": result.model_invocation_id,
                "selected_provider_id": result.selected_provider_id,
                "selected_provider_plugin_id": result.selected_provider_plugin_id,
                "selected_model_id": result.selected_model_id,
                "terminal_event_id": result.terminal_event_id,
                "terminal_event_type": result.terminal_event_type,
                "trace_state": result.trace_state,
                "trace_event_id": result.trace_event_id,
                "model_output_message_id": result.model_output_message_id,
                "output_content_object_id": result.output_content_object_id,
                "input_provenance_relation_ids": list(result.input_provenance_relation_ids),
                "output_provenance_relation_id": result.output_provenance_relation_id,
                "output_text_blocks": list(result.output_text_blocks),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_conversation_list_result(result: ConversationListResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "limit": result.limit,
                "returned_count": result.returned_count,
                "conversations": [
                    {
                        "conversation_id": conversation.conversation_id,
                        "brane_type": conversation.brane_type,
                        "source_event_id": conversation.source_event_id,
                        "created_at": conversation.created_at,
                    }
                    for conversation in result.conversations
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def conversation_window_messages_to_json(
    messages: Sequence[ConversationWindowMessageResult],
) -> list[dict[str, object]]:
    return [
        {
            "relation_id": message.relation_id,
            "relation_type": message.relation_type,
            "source_event_id": message.source_event_id,
            "source_event_sequence": message.source_event_sequence,
            "message_id": message.message_id,
            "relation_error": message.relation_error,
            "content_object_count": message.content_object_count,
            "content_objects": [
                {
                    "relation_id": content.relation_id,
                    "relation_type": content.relation_type,
                    "source_event_id": content.source_event_id,
                    "created_at": content.created_at,
                    "object_id": content.object_id,
                    "content_state": content.content_state,
                    "size_bytes": content.size_bytes,
                    "content_error": content.content_error,
                    "content_schema_id": content.content_schema_id,
                    "text_blocks": list(content.text_blocks),
                }
                for content in message.content_objects
            ],
        }
        for message in messages
    ]


def print_local_main_conversation_result(result: LocalMainConversationResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "command_name": result.command_name,
                "command_origin": result.command_origin,
                "state": result.state,
                "database_error": result.database_error,
                "conversation_id": result.conversation_id,
                "brane_type": result.brane_type,
                "source_event_id": result.source_event_id,
                "created_at": result.created_at,
                "designation_relation_id": result.designation_relation_id,
                "relation_type": result.relation_type,
                "designation_count": result.designation_count,
                "diagnostic": result.diagnostic,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_local_main_conversation_window_result(
    result: LocalMainConversationWindowResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "state": result.state,
                "conversation_id": result.conversation_id,
                "mode": result.mode,
                "limit": result.limit,
                "before_cursor": result.before_cursor,
                "returned_count": result.returned_count,
                "oldest_cursor": result.oldest_cursor,
                "newest_cursor": result.newest_cursor,
                "has_older": result.has_older,
                "include_content": result.include_content,
                "messages": conversation_window_messages_to_json(result.messages),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_context_preview_result(result: ContextPreviewResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "command_name": result.command_name,
                "command_origin": result.command_origin,
                "database_error": result.database_error,
                "conversation_id": result.conversation_id,
                "found": result.found,
                "brane_type": result.brane_type,
                "source_event_id": result.source_event_id,
                "created_at": result.created_at,
                "type_error": result.type_error,
                "mode": result.mode,
                "requested_message_limit": result.requested_message_limit,
                "effective_message_limit": result.effective_message_limit,
                "requested_text_character_budget": result.requested_text_character_budget,
                "effective_text_character_budget": result.effective_text_character_budget,
                "fetched_count": result.fetched_count,
                "candidate_count": result.candidate_count,
                "included_count": result.included_count,
                "omitted_count": result.omitted_count,
                "oldest_cursor": result.oldest_cursor,
                "newest_cursor": result.newest_cursor,
                "has_older": result.has_older,
                "reveal_selected_text": result.reveal_selected_text,
                "messages": [
                    {
                        "relation_id": message.relation_id,
                        "relation_type": message.relation_type,
                        "source_event_id": message.source_event_id,
                        "source_event_sequence": message.source_event_sequence,
                        "message_id": message.message_id,
                        "relation_error": message.relation_error,
                        "included": message.included,
                        "omission_reason": message.omission_reason,
                        "text_character_count": message.text_character_count,
                        "content_objects": [
                            {
                                "relation_id": content.relation_id,
                                "object_id": content.object_id,
                                "content_state": content.content_state,
                                "content_schema_id": content.content_schema_id,
                                "text_block_count": content.text_block_count,
                                "text_character_count": content.text_character_count,
                                "content_error": content.content_error,
                                "text_blocks": list(content.text_blocks),
                            }
                            for content in message.content_objects
                        ],
                    }
                    for message in result.messages
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_conversation_message_window_result(result: ConversationMessageWindowResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "conversation_id": result.conversation_id,
                "found": result.found,
                "brane_type": result.brane_type,
                "source_event_id": result.source_event_id,
                "created_at": result.created_at,
                "type_error": result.type_error,
                "limit": result.limit,
                "after_cursor": result.after_cursor,
                "returned_count": result.returned_count,
                "next_cursor": result.next_cursor,
                "has_more": result.has_more,
                "include_content": result.include_content,
                "messages": conversation_window_messages_to_json(result.messages),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_conversation_inspect_result(result: ConversationInspectResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "conversation_id": result.conversation_id,
                "found": result.found,
                "brane_type": result.brane_type,
                "source_event_id": result.source_event_id,
                "created_at": result.created_at,
                "type_error": result.type_error,
                "message_count": result.message_count,
                "messages": [
                    {
                        "relation_id": message.relation_id,
                        "relation_type": message.relation_type,
                        "source_event_id": message.source_event_id,
                        "created_at": message.created_at,
                        "message_id": message.message_id,
                        "relation_error": message.relation_error,
                    }
                    for message in result.messages
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_message_inspect_result(result: MessageInspectResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "message_id": result.message_id,
                "include_content": result.include_content,
                "found": result.found,
                "brane_type": result.brane_type,
                "source_event_id": result.source_event_id,
                "created_at": result.created_at,
                "type_error": result.type_error,
                "content_object_count": result.content_object_count,
                "content_objects": [
                    {
                        "relation_id": content.relation_id,
                        "relation_type": content.relation_type,
                        "source_event_id": content.source_event_id,
                        "created_at": content.created_at,
                        "object_id": content.object_id,
                        "content_state": content.content_state,
                        "size_bytes": content.size_bytes,
                        "content_error": content.content_error,
                        "content_schema_id": content.content_schema_id,
                        "text_blocks": list(content.text_blocks),
                    }
                    for content in result.content_objects
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_message_model_provenance_result(
    result: MessageModelProvenanceInspectResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "message_id": result.message_id,
                "found": result.found,
                "brane_type": result.brane_type,
                "source_event_id": result.source_event_id,
                "created_at": result.created_at,
                "type_error": result.type_error,
                "relation_count": result.relation_count,
                "relations": [
                    provenance_relation_payload(relation) for relation in result.relations
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_model_invocation_message_links_result(
    result: ModelInvocationMessageLinksInspectResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "terminal_event_id": result.terminal_event_id,
                "terminal_event": terminal_model_invocation_event_payload(
                    result.terminal_event,
                ),
                "relation_count": result.relation_count,
                "relations": [
                    provenance_relation_payload(relation) for relation in result.relations
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_message_capability_result_provenance_result(
    result: MessageCapabilityResultProvenanceInspectResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "message_id": result.message_id,
                "found": result.found,
                "brane_type": result.brane_type,
                "source_event_id": result.source_event_id,
                "created_at": result.created_at,
                "type_error": result.type_error,
                "relation_count": result.relation_count,
                "relations": [
                    capability_result_provenance_relation_payload(relation)
                    for relation in result.relations
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_capability_invocation_message_links_result(
    result: CapabilityInvocationMessageLinksInspectResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "trace_event_id": result.trace_event_id,
                "trace_event": capability_invocation_trace_event_payload(
                    result.trace_event,
                ),
                "relation_count": result.relation_count,
                "relations": [
                    capability_result_provenance_relation_payload(relation)
                    for relation in result.relations
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_model_invocation_capability_request_links_result(
    result: ModelInvocationCapabilityRequestLinksInspectResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "model_invocation_event_id": result.model_invocation_event_id,
                "model_invocation_event": terminal_model_invocation_event_payload(
                    result.model_invocation_event,
                ),
                "relation_count": result.relation_count,
                "relations": [
                    model_capability_request_relation_payload(relation)
                    for relation in result.relations
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_capability_invocation_model_request_links_result(
    result: CapabilityInvocationModelRequestLinksInspectResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "capability_invocation_trace_event_id": (
                    result.capability_invocation_trace_event_id
                ),
                "trace_event": capability_invocation_trace_event_payload(
                    result.trace_event,
                ),
                "relation_count": result.relation_count,
                "relations": [
                    model_capability_request_relation_payload(relation)
                    for relation in result.relations
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )
