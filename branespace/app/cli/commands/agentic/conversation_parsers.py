from __future__ import annotations

import argparse
from collections.abc import Callable
from typing import Any

from branespace.app.services.agents.conversations import (
    DEFAULT_CONTEXT_MESSAGE_LIMIT,
    DEFAULT_CONTEXT_TEXT_CHARACTER_BUDGET,
)

CommandHandler = Callable[[argparse.Namespace], int]
ParserArgumentAdder = Callable[[argparse.ArgumentParser], None]


def register_conversation_parsers(
    subcommands: Any,
    *,
    add_home_argument: ParserArgumentAdder,
    add_plugin_source_roots_argument: ParserArgumentAdder,
    run_conversations_list: CommandHandler,
    run_conversations_inspect: CommandHandler,
    run_conversations_message_inspect: CommandHandler,
    run_conversations_provenance_message: CommandHandler,
    run_conversations_provenance_invocation: CommandHandler,
    run_conversations_provenance_capability_result_message: CommandHandler,
    run_conversations_provenance_capability_invocation: CommandHandler,
    run_conversations_causality_model_request: CommandHandler,
    run_conversations_causality_capability_request: CommandHandler,
    run_conversations_turn_step_inspect: CommandHandler,
    run_conversations_main_ensure: CommandHandler,
    run_conversations_main_inspect: CommandHandler,
    run_conversations_main_window: CommandHandler,
    run_conversations_context_preview: CommandHandler,
    run_conversations_create_text_message: CommandHandler,
    run_conversations_append_text_message: CommandHandler,
    run_conversations_append_capability_result_message: CommandHandler,
    run_conversations_record_model_capability_request: CommandHandler,
    run_conversations_model_turn: CommandHandler,
    run_conversations_context_model_turn: CommandHandler,
    run_conversations_window: CommandHandler,
) -> None:
    conversations_parser = subcommands.add_parser(
        "conversations",
        description="Inspect and create trusted local conversation graph entries.",
        help="Inspect and create trusted local conversation graph entries.",
    )
    conversation_subcommands = conversations_parser.add_subparsers(
        dest="conversations_command",
        required=True,
    )
    conversations_list_parser = conversation_subcommands.add_parser(
        "list",
        help="List trusted local conversation graph metadata.",
    )
    add_home_argument(conversations_list_parser)
    conversations_list_parser.add_argument(
        "--limit",
        default="50",
        help="Maximum conversations to return. Defaults to 50.",
    )
    conversations_list_parser.set_defaults(func=run_conversations_list)

    conversations_inspect_parser = conversation_subcommands.add_parser(
        "inspect",
        help="Inspect one trusted local conversation graph entry.",
    )
    conversations_inspect_parser.add_argument(
        "conversation_id",
        help="Conversation brane id to inspect.",
    )
    add_home_argument(conversations_inspect_parser)
    conversations_inspect_parser.set_defaults(func=run_conversations_inspect)

    conversations_messages_parser = conversation_subcommands.add_parser(
        "messages",
        help="Inspect trusted local conversation message graph entries.",
    )
    conversation_message_subcommands = conversations_messages_parser.add_subparsers(
        dest="conversations_messages_command",
        required=True,
    )
    conversations_messages_inspect_parser = conversation_message_subcommands.add_parser(
        "inspect",
        help="Inspect one trusted local message graph entry.",
    )
    conversations_messages_inspect_parser.add_argument(
        "message_id",
        help="Message brane id to inspect.",
    )
    add_home_argument(conversations_messages_inspect_parser)
    conversations_messages_inspect_parser.add_argument(
        "--include-content",
        action="store_true",
        help="Reveal valid text blocks from referenced message content objects.",
    )
    conversations_messages_inspect_parser.set_defaults(func=run_conversations_message_inspect)

    conversations_provenance_parser = conversation_subcommands.add_parser(
        "provenance",
        help="Inspect trusted local conversation model-turn provenance metadata.",
    )
    conversations_provenance_subcommands = conversations_provenance_parser.add_subparsers(
        dest="conversations_provenance_command",
        required=True,
    )
    conversations_provenance_message_parser = conversations_provenance_subcommands.add_parser(
        "message",
        help="Inspect model invocation provenance for one message brane.",
    )
    conversations_provenance_message_parser.add_argument(
        "message_id",
        help="Message brane id to inspect.",
    )
    add_home_argument(conversations_provenance_message_parser)
    conversations_provenance_message_parser.set_defaults(func=run_conversations_provenance_message)
    conversations_provenance_invocation_parser = conversations_provenance_subcommands.add_parser(
        "invocation",
        help="Inspect linked messages for one terminal model invocation event.",
    )
    conversations_provenance_invocation_parser.add_argument(
        "terminal_event_id",
        help="Terminal model invocation event id to inspect.",
    )
    add_home_argument(conversations_provenance_invocation_parser)
    conversations_provenance_invocation_parser.set_defaults(
        func=run_conversations_provenance_invocation
    )
    conversations_provenance_capability_message_parser = (
        conversations_provenance_subcommands.add_parser(
            "capability-result-message",
            help="Inspect capability result provenance for one message brane.",
        )
    )
    conversations_provenance_capability_message_parser.add_argument(
        "message_id",
        help="Capability result message brane id to inspect.",
    )
    add_home_argument(conversations_provenance_capability_message_parser)
    conversations_provenance_capability_message_parser.set_defaults(
        func=run_conversations_provenance_capability_result_message
    )
    conversations_provenance_capability_invocation_parser = (
        conversations_provenance_subcommands.add_parser(
            "capability-invocation",
            help="Inspect linked messages for one capability invocation trace event.",
        )
    )
    conversations_provenance_capability_invocation_parser.add_argument(
        "trace_event_id",
        help="Capability invocation trace event id to inspect.",
    )
    add_home_argument(conversations_provenance_capability_invocation_parser)
    conversations_provenance_capability_invocation_parser.set_defaults(
        func=run_conversations_provenance_capability_invocation
    )

    conversations_causality_parser = conversation_subcommands.add_parser(
        "causality",
        help="Inspect trusted local conversation causality metadata.",
    )
    conversations_causality_subcommands = conversations_causality_parser.add_subparsers(
        dest="conversations_causality_command",
        required=True,
    )
    conversations_causality_model_request_parser = conversations_causality_subcommands.add_parser(
        "model-request",
        help="Inspect capabilities requested by one terminal model invocation event.",
    )
    conversations_causality_model_request_parser.add_argument(
        "model_invocation_event_id",
        help="Terminal model invocation event id to inspect.",
    )
    add_home_argument(conversations_causality_model_request_parser)
    conversations_causality_model_request_parser.set_defaults(
        func=run_conversations_causality_model_request
    )
    conversations_causality_capability_request_parser = (
        conversations_causality_subcommands.add_parser(
            "capability-request",
            help="Inspect model invocations that requested one capability invocation.",
        )
    )
    conversations_causality_capability_request_parser.add_argument(
        "capability_invocation_trace_event_id",
        help="Capability invocation trace event id to inspect.",
    )
    add_home_argument(conversations_causality_capability_request_parser)
    conversations_causality_capability_request_parser.set_defaults(
        func=run_conversations_causality_capability_request
    )

    conversations_turn_step_parser = conversation_subcommands.add_parser(
        "turn-step",
        help="Inspect trusted local turn-step chain metadata.",
    )
    conversations_turn_step_subcommands = conversations_turn_step_parser.add_subparsers(
        dest="conversations_turn_step_command",
        required=True,
    )
    conversations_turn_step_inspect_parser = conversations_turn_step_subcommands.add_parser(
        "inspect",
        help="Inspect an existing model-to-capability turn-step chain.",
    )
    add_home_argument(conversations_turn_step_inspect_parser)
    conversations_turn_step_inspect_parser.add_argument(
        "--model-invocation-event-id",
        required=True,
        help="Existing terminal model invocation event id.",
    )
    conversations_turn_step_inspect_parser.add_argument(
        "--capability-invocation-trace-event-id",
        required=True,
        help="Existing capability invocation trace event id.",
    )
    conversations_turn_step_inspect_parser.add_argument(
        "--capability-result-message-id",
        default=None,
        help="Optional capability result message brane id to verify in the chain.",
    )
    conversations_turn_step_inspect_parser.add_argument(
        "--follow-up-model-invocation-event-id",
        default=None,
        help="Optional follow-up terminal model invocation event id to inspect.",
    )
    conversations_turn_step_inspect_parser.set_defaults(func=run_conversations_turn_step_inspect)

    conversations_main_parser = conversation_subcommands.add_parser(
        "main",
        help="Ensure and inspect the trusted local main conversation.",
    )
    conversations_main_subcommands = conversations_main_parser.add_subparsers(
        dest="conversations_main_command",
        required=True,
    )
    conversations_main_ensure_parser = conversations_main_subcommands.add_parser(
        "ensure",
        help="Create or reuse the local main conversation.",
    )
    add_home_argument(conversations_main_ensure_parser)
    add_plugin_source_roots_argument(conversations_main_ensure_parser)
    conversations_main_ensure_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who ensured the main conversation.",
    )
    conversations_main_ensure_parser.set_defaults(func=run_conversations_main_ensure)

    conversations_main_inspect_parser = conversations_main_subcommands.add_parser(
        "inspect",
        help="Inspect the local main conversation designation.",
    )
    add_home_argument(conversations_main_inspect_parser)
    conversations_main_inspect_parser.set_defaults(func=run_conversations_main_inspect)

    conversations_main_window_parser = conversations_main_subcommands.add_parser(
        "window",
        help="Fetch a bounded local main conversation window.",
    )
    add_home_argument(conversations_main_window_parser)
    conversations_main_window_parser.add_argument(
        "--mode",
        default="latest",
        help="Window mode. Defaults to latest.",
    )
    conversations_main_window_parser.add_argument(
        "--before-cursor",
        default=None,
        help="Exclusive oldest loaded cursor for older-before mode.",
    )
    conversations_main_window_parser.add_argument(
        "--limit",
        default="50",
        help="Maximum messages to return. Defaults to 50.",
    )
    conversations_main_window_parser.add_argument(
        "--include-content",
        action="store_true",
        help="Reveal valid text blocks from referenced message content objects.",
    )
    conversations_main_window_parser.set_defaults(func=run_conversations_main_window)

    conversations_context_parser = conversation_subcommands.add_parser(
        "context",
        help="Preview bounded trusted local conversation context.",
    )
    conversations_context_subcommands = conversations_context_parser.add_subparsers(
        dest="conversations_context_command",
        required=True,
    )
    conversations_context_preview_parser = conversations_context_subcommands.add_parser(
        "preview",
        help="Preview selected conversation context without calling a provider.",
    )
    conversations_context_preview_parser.add_argument(
        "conversation_id",
        help="Conversation brane id to preview.",
    )
    add_home_argument(conversations_context_preview_parser)
    conversations_context_preview_parser.add_argument(
        "--message-limit",
        default=str(DEFAULT_CONTEXT_MESSAGE_LIMIT),
        help=f"Maximum candidate messages. Defaults to {DEFAULT_CONTEXT_MESSAGE_LIMIT}.",
    )
    conversations_context_preview_parser.add_argument(
        "--text-character-budget",
        default=str(DEFAULT_CONTEXT_TEXT_CHARACTER_BUDGET),
        help=(
            "Maximum selected text characters. "
            f"Defaults to {DEFAULT_CONTEXT_TEXT_CHARACTER_BUDGET}."
        ),
    )
    conversations_context_preview_parser.add_argument(
        "--reveal-selected-text",
        action="store_true",
        help="Reveal selected text blocks in trusted local CLI JSON.",
    )
    conversations_context_preview_parser.set_defaults(
        func=run_conversations_context_preview,
    )

    conversations_create_text_parser = conversation_subcommands.add_parser(
        "create-text-message",
        help="Create one conversation, one message, and one text content object.",
    )
    add_home_argument(conversations_create_text_parser)
    add_plugin_source_roots_argument(conversations_create_text_parser)
    conversations_create_text_parser.add_argument(
        "--text",
        default=None,
        help="Text content to store. If omitted, stdin is read.",
    )
    conversations_create_text_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who created the message.",
    )
    conversations_create_text_parser.set_defaults(func=run_conversations_create_text_message)

    conversations_append_text_parser = conversation_subcommands.add_parser(
        "append-text-message",
        help="Append one text message to an existing trusted local conversation.",
    )
    conversations_append_text_parser.add_argument(
        "conversation_id",
        help="Conversation brane id to append to.",
    )
    add_home_argument(conversations_append_text_parser)
    add_plugin_source_roots_argument(conversations_append_text_parser)
    conversations_append_text_parser.add_argument(
        "--text",
        default=None,
        help="Text content to store. If omitted, stdin is read.",
    )
    conversations_append_text_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who appended the message.",
    )
    conversations_append_text_parser.set_defaults(func=run_conversations_append_text_message)

    conversations_append_capability_result_parser = conversation_subcommands.add_parser(
        "append-capability-result-message",
        help="Append one trusted local capability result message to a conversation.",
    )
    conversations_append_capability_result_parser.add_argument(
        "conversation_id",
        help="Conversation brane id to append to.",
    )
    add_home_argument(conversations_append_capability_result_parser)
    add_plugin_source_roots_argument(conversations_append_capability_result_parser)
    conversations_append_capability_result_parser.add_argument(
        "--trace-event-id",
        required=True,
        help="Existing kernel.capability.invocation.traced event id to link.",
    )
    conversations_append_capability_result_parser.add_argument(
        "--text",
        default=None,
        help="Sanitized result text to store. If omitted, stdin is read.",
    )
    conversations_append_capability_result_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who appended the message.",
    )
    conversations_append_capability_result_parser.set_defaults(
        func=run_conversations_append_capability_result_message
    )

    conversations_model_capability_request_parser = conversation_subcommands.add_parser(
        "record-model-capability-request",
        help="Record explicit model-to-capability request causality.",
    )
    add_home_argument(conversations_model_capability_request_parser)
    add_plugin_source_roots_argument(conversations_model_capability_request_parser)
    conversations_model_capability_request_parser.add_argument(
        "--model-invocation-event-id",
        required=True,
        help="Existing completed kernel.model.invocation.completed event id.",
    )
    conversations_model_capability_request_parser.add_argument(
        "--capability-invocation-trace-event-id",
        required=True,
        help="Existing kernel.capability.invocation.traced event id.",
    )
    conversations_model_capability_request_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who asserted the causality relation.",
    )
    conversations_model_capability_request_parser.set_defaults(
        func=run_conversations_record_model_capability_request
    )

    conversations_model_turn_parser = conversation_subcommands.add_parser(
        "model-turn",
        help="Run one trusted local conversation model turn.",
    )
    conversations_model_turn_parser.add_argument(
        "conversation_id",
        help="Conversation brane id to append the trusted local model turn to.",
    )
    add_home_argument(conversations_model_turn_parser)
    add_plugin_source_roots_argument(conversations_model_turn_parser)
    conversations_model_turn_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id requesting trusted local model inference.",
    )
    conversations_model_turn_parser.add_argument(
        "--provider-id",
        required=True,
        help="Explicit model provider id for the trusted local turn.",
    )
    conversations_model_turn_parser.add_argument(
        "--model-id",
        required=True,
        help="Explicit model id for the trusted local turn.",
    )
    conversations_model_turn_parser.add_argument(
        "--text",
        default=None,
        help="Text content to submit. If omitted, stdin is read.",
    )
    conversations_model_turn_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who submitted the input message.",
    )
    conversations_model_turn_parser.add_argument(
        "--reveal-output",
        action="store_true",
        help="Reveal model output text blocks in trusted local CLI JSON.",
    )
    conversations_model_turn_parser.set_defaults(func=run_conversations_model_turn)

    conversations_context_model_turn_parser = conversation_subcommands.add_parser(
        "context-model-turn",
        help="Run one trusted local context-bound conversation model turn.",
    )
    conversations_context_model_turn_parser.add_argument(
        "conversation_id",
        help="Conversation brane id to append the trusted local context-bound model turn to.",
    )
    add_home_argument(conversations_context_model_turn_parser)
    add_plugin_source_roots_argument(conversations_context_model_turn_parser)
    conversations_context_model_turn_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id requesting trusted local model inference.",
    )
    conversations_context_model_turn_parser.add_argument(
        "--provider-id",
        required=True,
        help="Explicit model provider id for the trusted local turn.",
    )
    conversations_context_model_turn_parser.add_argument(
        "--model-id",
        required=True,
        help="Explicit model id for the trusted local turn.",
    )
    conversations_context_model_turn_parser.add_argument(
        "--message-limit",
        default=str(DEFAULT_CONTEXT_MESSAGE_LIMIT),
        help="Maximum prior messages to consider for context.",
    )
    conversations_context_model_turn_parser.add_argument(
        "--text-character-budget",
        default=str(DEFAULT_CONTEXT_TEXT_CHARACTER_BUDGET),
        help="Maximum prior context text characters to include.",
    )
    conversations_context_model_turn_parser.add_argument(
        "--text",
        default=None,
        help="Text content to submit. If omitted, stdin is read.",
    )
    conversations_context_model_turn_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who submitted the input message.",
    )
    conversations_context_model_turn_parser.add_argument(
        "--reveal-output",
        action="store_true",
        help="Reveal model output text blocks in trusted local CLI JSON.",
    )
    conversations_context_model_turn_parser.set_defaults(func=run_conversations_context_model_turn)

    conversations_window_parser = conversation_subcommands.add_parser(
        "window",
        help="Fetch a bounded trusted local conversation message window.",
    )
    conversations_window_parser.add_argument(
        "conversation_id",
        help="Conversation brane id to window.",
    )
    add_home_argument(conversations_window_parser)
    conversations_window_parser.add_argument(
        "--limit",
        default="50",
        help="Maximum messages to return. Defaults to 50.",
    )
    conversations_window_parser.add_argument(
        "--after-cursor",
        default=None,
        help="Return messages after this relation source event sequence.",
    )
    conversations_window_parser.add_argument(
        "--include-content",
        action="store_true",
        help="Reveal valid text blocks from referenced message content objects.",
    )
    conversations_window_parser.set_defaults(func=run_conversations_window)
