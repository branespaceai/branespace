"""Bind conversation presentation callbacks to the CLI root's admitted storage."""

from functools import partial

from branespace.app.cli.commands.agentic import conversations
from branespace.app.cli.main.storage import conversation_storage
from branespace.app.services.agents import conversations as services

COMMANDS = {
    conversations.run_conversations_record_model_capability_request: services.record_model_capability_request_causality,
    conversations.run_conversations_provenance_message: services.inspect_message_model_provenance,
    conversations.run_conversations_provenance_invocation: services.inspect_model_invocation_message_links,
    conversations.run_conversations_causality_model_request: services.inspect_model_invocation_capability_request_links,
    conversations.run_conversations_causality_capability_request: (
        services.inspect_capability_invocation_model_request_links
    ),
    conversations.run_conversations_append_capability_result_message: services.append_capability_result_message,
    conversations.run_conversations_provenance_capability_result_message: (
        services.inspect_message_capability_result_provenance
    ),
    conversations.run_conversations_provenance_capability_invocation: (
        services.inspect_capability_invocation_message_links
    ),
    conversations.run_conversations_turn_step_inspect: services.inspect_turn_step_chain,
    conversations.run_conversations_main_ensure: services.ensure_local_main_conversation,
    conversations.run_conversations_main_inspect: services.inspect_local_main_conversation,
    conversations.run_conversations_context_preview: services.preview_context_for_conversation,
    conversations.run_conversations_create_text_message: services.create_text_message,
    conversations.run_conversations_append_text_message: services.append_text_message,
    conversations.run_conversations_window: services.window_conversation_messages,
    conversations.run_conversations_list: services.list_conversations,
    conversations.run_conversations_inspect: services.inspect_conversation,
    conversations.run_conversations_message_inspect: services.inspect_message,
    conversations.run_conversations_main_window: None,
}


def dispatch(args, *, selected_storage):
    provider = conversation_storage(selected_storage)
    if args.func is conversations.run_conversations_main_window:
        return args.func(
            args,
            latest_reader=partial(
                services.read_local_main_conversation_latest_window, storage_provider=provider
            ),
            older_reader=partial(
                services.read_local_main_conversation_older_window, storage_provider=provider
            ),
        )
    return args.func(args, command=partial(COMMANDS[args.func], storage_provider=provider))
