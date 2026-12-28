from __future__ import annotations

import argparse
from collections.abc import Callable
from typing import Any

from branespace.app.cli.commands.agentic import conversations
from branespace.app.services.agents.conversations import (
    DEFAULT_CONTEXT_MESSAGE_LIMIT,
    DEFAULT_CONTEXT_TEXT_CHARACTER_BUDGET,
)

ParserArgumentAdder = Callable[[argparse.ArgumentParser], None]


def register_conversation_parsers(
    subcommands: Any,
    *,
    add_home_argument: ParserArgumentAdder,
    add_plugin_source_roots_argument: ParserArgumentAdder,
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

    def add_group(name: str, *, dest: str, help_text: str) -> Any:
        parser = conversation_subcommands.add_parser(name, help=help_text)
        return parser.add_subparsers(dest=dest, required=True)

    def add_inspection(
        commands: Any,
        name: str,
        *,
        help_text: str,
        id_name: str,
        id_help: str,
        handler: Callable[..., int],
    ) -> None:
        parser = commands.add_parser(name, help=help_text)
        parser.add_argument(id_name, help=id_help)
        add_home_argument(parser)
        parser.set_defaults(func=handler)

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
    conversations_list_parser.set_defaults(func=conversations.run_conversations_list)

    add_inspection(
        conversation_subcommands,
        "inspect",
        help_text="Inspect one trusted local conversation graph entry.",
        id_name="conversation_id",
        id_help="Conversation brane id to inspect.",
        handler=conversations.run_conversations_inspect,
    )

    conversation_message_subcommands = add_group(
        "messages",
        dest="conversations_messages_command",
        help_text="Inspect trusted local conversation message graph entries.",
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
    _add_include_content(conversations_messages_inspect_parser)
    conversations_messages_inspect_parser.set_defaults(
        func=conversations.run_conversations_message_inspect
    )

    conversations_provenance_subcommands = add_group(
        "provenance",
        dest="conversations_provenance_command",
        help_text="Inspect trusted local conversation model-turn provenance metadata.",
    )
    add_inspection(
        conversations_provenance_subcommands,
        "message",
        help_text="Inspect model invocation provenance for one message brane.",
        id_name="message_id",
        id_help="Message brane id to inspect.",
        handler=conversations.run_conversations_provenance_message,
    )
    add_inspection(
        conversations_provenance_subcommands,
        "invocation",
        help_text="Inspect linked messages for one terminal model invocation event.",
        id_name="terminal_event_id",
        id_help="Terminal model invocation event id to inspect.",
        handler=conversations.run_conversations_provenance_invocation,
    )
    add_inspection(
        conversations_provenance_subcommands,
        "capability-result-message",
        help_text="Inspect capability result provenance for one message brane.",
        id_name="message_id",
        id_help="Capability result message brane id to inspect.",
        handler=conversations.run_conversations_provenance_capability_result_message,
    )
    add_inspection(
        conversations_provenance_subcommands,
        "capability-invocation",
        help_text="Inspect linked messages for one capability invocation trace event.",
        id_name="trace_event_id",
        id_help="Capability invocation trace event id to inspect.",
        handler=conversations.run_conversations_provenance_capability_invocation,
    )

    conversations_causality_subcommands = add_group(
        "causality",
        dest="conversations_causality_command",
        help_text="Inspect trusted local conversation causality metadata.",
    )
    add_inspection(
        conversations_causality_subcommands,
        "model-request",
        help_text="Inspect capabilities requested by one terminal model invocation event.",
        id_name="model_invocation_event_id",
        id_help="Terminal model invocation event id to inspect.",
        handler=conversations.run_conversations_causality_model_request,
    )
    add_inspection(
        conversations_causality_subcommands,
        "capability-request",
        help_text="Inspect model invocations that requested one capability invocation.",
        id_name="capability_invocation_trace_event_id",
        id_help="Capability invocation trace event id to inspect.",
        handler=conversations.run_conversations_causality_capability_request,
    )

    conversations_turn_step_subcommands = add_group(
        "turn-step",
        dest="conversations_turn_step_command",
        help_text="Inspect trusted local turn-step chain metadata.",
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
    conversations_turn_step_inspect_parser.set_defaults(
        func=conversations.run_conversations_turn_step_inspect
    )

    conversations_main_subcommands = add_group(
        "main",
        dest="conversations_main_command",
        help_text="Ensure and inspect the trusted local main conversation.",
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
    conversations_main_ensure_parser.set_defaults(func=conversations.run_conversations_main_ensure)

    conversations_main_inspect_parser = conversations_main_subcommands.add_parser(
        "inspect",
        help="Inspect the local main conversation designation.",
    )
    add_home_argument(conversations_main_inspect_parser)
    conversations_main_inspect_parser.set_defaults(
        func=conversations.run_conversations_main_inspect
    )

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
    _add_include_content(conversations_main_window_parser)
    conversations_main_window_parser.set_defaults(func=conversations.run_conversations_main_window)

    conversations_context_subcommands = add_group(
        "context",
        dest="conversations_context_command",
        help_text="Preview bounded trusted local conversation context.",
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
        func=conversations.run_conversations_context_preview,
    )

    def add_writer(
        name: str, help_text: str, *, conversation_help: str | None = None
    ) -> argparse.ArgumentParser:
        parser = conversation_subcommands.add_parser(name, help=help_text)
        if conversation_help is not None:
            parser.add_argument("conversation_id", help=conversation_help)
        add_home_argument(parser)
        add_plugin_source_roots_argument(parser)
        return parser

    create = add_writer(
        "create-text-message",
        "Create one conversation, one message, and one text content object.",
    )
    _add_message_input(
        create,
        text_help="Text content to store. If omitted, stdin is read.",
        actor_help="Optional local actor id recording who created the message.",
    )
    create.set_defaults(func=conversations.run_conversations_create_text_message)

    append = add_writer(
        "append-text-message",
        "Append one text message to an existing trusted local conversation.",
        conversation_help="Conversation brane id to append to.",
    )
    _add_message_input(
        append,
        text_help="Text content to store. If omitted, stdin is read.",
        actor_help="Optional local actor id recording who appended the message.",
    )
    append.set_defaults(func=conversations.run_conversations_append_text_message)

    result = add_writer(
        "append-capability-result-message",
        "Append one trusted local capability result message to a conversation.",
        conversation_help="Conversation brane id to append to.",
    )
    result.add_argument(
        "--trace-event-id",
        required=True,
        help="Existing kernel.capability.invocation.traced event id to link.",
    )
    _add_message_input(
        result,
        text_help="Sanitized result text to store. If omitted, stdin is read.",
        actor_help="Optional local actor id recording who appended the message.",
    )
    result.set_defaults(func=conversations.run_conversations_append_capability_result_message)

    request = add_writer(
        "record-model-capability-request",
        "Record explicit model-to-capability request causality.",
    )
    request.add_argument(
        "--model-invocation-event-id",
        required=True,
        help="Existing completed kernel.model.invocation.completed event id.",
    )
    request.add_argument(
        "--capability-invocation-trace-event-id",
        required=True,
        help="Existing kernel.capability.invocation.traced event id.",
    )
    request.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who asserted the causality relation.",
    )
    request.set_defaults(func=conversations.run_conversations_record_model_capability_request)

    turn = add_writer(
        "model-turn",
        "Run one trusted local conversation model turn.",
        conversation_help="Conversation brane id to append the trusted local model turn to.",
    )
    _add_model_turn_arguments(turn, with_context=False)
    turn.set_defaults(func=conversations.run_conversations_model_turn)

    context_turn = add_writer(
        "context-model-turn",
        "Run one trusted local context-bound conversation model turn.",
        conversation_help="Conversation brane id to append the trusted local context-bound model turn to.",
    )
    _add_model_turn_arguments(context_turn, with_context=True)
    context_turn.set_defaults(func=conversations.run_conversations_context_model_turn)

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
    _add_include_content(conversations_window_parser)
    conversations_window_parser.set_defaults(func=conversations.run_conversations_window)


def _add_include_content(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--include-content",
        action="store_true",
        help="Reveal valid text blocks from referenced message content objects.",
    )


def _add_message_input(parser: argparse.ArgumentParser, *, text_help: str, actor_help: str) -> None:
    parser.add_argument("--text", default=None, help=text_help)
    parser.add_argument("--actor-id", default=None, help=actor_help)


def _add_model_turn_arguments(parser: argparse.ArgumentParser, *, with_context: bool) -> None:
    for flag, help_text in (
        ("--caller-plugin-id", "Caller plugin id requesting trusted local model inference."),
        ("--provider-id", "Explicit model provider id for the trusted local turn."),
        ("--model-id", "Explicit model id for the trusted local turn."),
    ):
        parser.add_argument(flag, required=True, help=help_text)
    if with_context:
        parser.add_argument(
            "--message-limit",
            default=str(DEFAULT_CONTEXT_MESSAGE_LIMIT),
            help="Maximum prior messages to consider for context.",
        )
        parser.add_argument(
            "--text-character-budget",
            default=str(DEFAULT_CONTEXT_TEXT_CHARACTER_BUDGET),
            help="Maximum prior context text characters to include.",
        )
    _add_message_input(
        parser,
        text_help="Text content to submit. If omitted, stdin is read.",
        actor_help="Optional local actor id recording who submitted the input message.",
    )
    parser.add_argument(
        "--reveal-output",
        action="store_true",
        help="Reveal model output text blocks in trusted local CLI JSON.",
    )
