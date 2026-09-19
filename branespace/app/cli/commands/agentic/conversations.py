from __future__ import annotations

import argparse
import sys

from branespace.app.cli.commands.common.administration import (
    parse_positive_cli_int,
    plugin_source_roots_from_args,
)
from branespace.app.cli.presenters.rendering_conversations import (
    print_capability_invocation_message_links_result,
    print_capability_invocation_model_request_links_result,
    print_capability_result_message_append_result,
    print_context_bound_conversation_model_turn_result,
    print_context_preview_result,
    print_conversation_inspect_result,
    print_conversation_list_result,
    print_conversation_message_window_result,
    print_conversation_model_turn_result,
    print_local_main_conversation_result,
    print_local_main_conversation_window_result,
    print_message_capability_result_provenance_result,
    print_message_inspect_result,
    print_message_model_provenance_result,
    print_model_capability_request_causality_result,
    print_model_invocation_capability_request_links_result,
    print_model_invocation_message_links_result,
    print_text_message_append_result,
    print_text_message_creation_result,
)
from branespace.app.cli.presenters.rendering_invocations import print_turn_step_chain_inspect_result
from branespace.app.services.agents.conversations import (
    MAX_CONTEXT_MESSAGE_LIMIT,
    MAX_CONTEXT_TEXT_CHARACTER_BUDGET,
    ConversationCommandError,
    append_capability_result_message,
    append_text_message,
    create_text_message,
    ensure_local_main_conversation,
    inspect_capability_invocation_message_links,
    inspect_capability_invocation_model_request_links,
    inspect_conversation,
    inspect_local_main_conversation,
    inspect_message,
    inspect_message_capability_result_provenance,
    inspect_message_model_provenance,
    inspect_model_invocation_capability_request_links,
    inspect_model_invocation_message_links,
    inspect_turn_step_chain,
    list_conversations,
    preview_context_for_conversation,
    read_local_main_conversation_latest_window,
    read_local_main_conversation_older_window,
    record_model_capability_request_causality,
    run_context_bound_conversation_model_turn,
    run_conversation_model_turn,
    window_conversation_messages,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN


def run_conversations_main_ensure(args: argparse.Namespace) -> int:
    try:
        result = ensure_local_main_conversation(
            home=args.home,
            plugin_source_roots=plugin_source_roots_from_args(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except ConversationCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print_local_main_conversation_result(result)
    return 0


def run_conversations_main_inspect(args: argparse.Namespace) -> int:
    result = inspect_local_main_conversation(home=args.home)
    print_local_main_conversation_result(result)
    return 0


def run_conversations_main_window(args: argparse.Namespace) -> int:
    try:
        limit = parse_positive_cli_int("limit", args.limit, max_value=100)
        if args.mode not in {"latest", "older-before"}:
            print("mode must be latest or older-before.", file=sys.stderr)
            return 2
        if args.mode == "older-before":
            if args.before_cursor is None:
                print("before-cursor is required for older-before mode.", file=sys.stderr)
                return 2
            before_cursor = parse_positive_cli_int("before-cursor", args.before_cursor)
            result = read_local_main_conversation_older_window(
                home=args.home,
                before_cursor=before_cursor,
                limit=limit,
                include_content=args.include_content,
            )
        else:
            if args.before_cursor is not None:
                print("before-cursor is only accepted for older-before mode.", file=sys.stderr)
                return 2
            result = read_local_main_conversation_latest_window(
                home=args.home,
                limit=limit,
                include_content=args.include_content,
            )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print_local_main_conversation_window_result(result)
    return 0


def run_conversations_context_preview(args: argparse.Namespace) -> int:
    try:
        message_limit = parse_positive_cli_int(
            "message-limit",
            args.message_limit,
            max_value=MAX_CONTEXT_MESSAGE_LIMIT,
        )
        text_character_budget = parse_positive_cli_int(
            "text-character-budget",
            args.text_character_budget,
            max_value=MAX_CONTEXT_TEXT_CHARACTER_BUDGET,
        )
        result = preview_context_for_conversation(
            home=args.home,
            conversation_id=args.conversation_id,
            message_limit=message_limit,
            text_character_budget=text_character_budget,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            reveal_selected_text=args.reveal_selected_text,
        )
    except (ConversationCommandError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_context_preview_result(result)
    return 0


def run_conversations_create_text_message(args: argparse.Namespace) -> int:
    try:
        result = create_text_message(
            home=args.home,
            plugin_source_roots=plugin_source_roots_from_args(args),
            text=conversation_text_from_args(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except ConversationCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_text_message_creation_result(result)
    return 0


def run_conversations_append_text_message(args: argparse.Namespace) -> int:
    try:
        result = append_text_message(
            home=args.home,
            plugin_source_roots=plugin_source_roots_from_args(args),
            conversation_id=args.conversation_id,
            text=conversation_text_from_args(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except ConversationCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_text_message_append_result(result)
    return 0


def run_conversations_append_capability_result_message(args: argparse.Namespace) -> int:
    try:
        result = append_capability_result_message(
            home=args.home,
            plugin_source_roots=plugin_source_roots_from_args(args),
            conversation_id=args.conversation_id,
            trace_event_id=args.trace_event_id,
            text_blocks=(conversation_text_from_args(args),),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except ConversationCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_capability_result_message_append_result(result)
    return 0


def run_conversations_record_model_capability_request(args: argparse.Namespace) -> int:
    try:
        result = record_model_capability_request_causality(
            home=args.home,
            plugin_source_roots=plugin_source_roots_from_args(args),
            model_invocation_event_id=args.model_invocation_event_id,
            capability_invocation_trace_event_id=args.capability_invocation_trace_event_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except ConversationCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_model_capability_request_causality_result(result)
    return 0


def run_conversations_model_turn(args: argparse.Namespace) -> int:
    try:
        result = run_conversation_model_turn(
            home=args.home,
            plugin_source_roots=plugin_source_roots_from_args(args),
            conversation_id=args.conversation_id,
            input_text=conversation_text_from_args(args),
            caller_plugin_id=args.caller_plugin_id,
            provider_id=args.provider_id,
            model_id=args.model_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
            reveal_output=args.reveal_output,
        )
    except ConversationCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_conversation_model_turn_result(result)
    return 0 if result.state == "succeeded" else 1


def run_conversations_context_model_turn(args: argparse.Namespace) -> int:
    try:
        message_limit = parse_positive_cli_int(
            "message-limit",
            args.message_limit,
            max_value=MAX_CONTEXT_MESSAGE_LIMIT,
        )
        text_character_budget = parse_positive_cli_int(
            "text-character-budget",
            args.text_character_budget,
            max_value=MAX_CONTEXT_TEXT_CHARACTER_BUDGET,
        )
        result = run_context_bound_conversation_model_turn(
            home=args.home,
            plugin_source_roots=plugin_source_roots_from_args(args),
            conversation_id=args.conversation_id,
            input_text=conversation_text_from_args(args),
            caller_plugin_id=args.caller_plugin_id,
            provider_id=args.provider_id,
            model_id=args.model_id,
            message_limit=message_limit,
            text_character_budget=text_character_budget,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
            reveal_output=args.reveal_output,
        )
    except ConversationCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    print_context_bound_conversation_model_turn_result(result)
    return 0 if result.state == "succeeded" else 1


def run_conversations_window(args: argparse.Namespace) -> int:
    try:
        limit = int(args.limit)
    except ValueError:
        print("limit must be an integer.", file=sys.stderr)
        return 1

    try:
        after_cursor = None if args.after_cursor is None else int(args.after_cursor)
    except ValueError:
        print("after_cursor must be an integer.", file=sys.stderr)
        return 1

    try:
        result = window_conversation_messages(
            home=args.home,
            conversation_id=args.conversation_id,
            limit=limit,
            after_cursor=after_cursor,
            include_content=args.include_content,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_conversation_message_window_result(result)
    return 0


def run_conversations_list(args: argparse.Namespace) -> int:
    try:
        limit = int(args.limit)
    except ValueError:
        print("limit must be an integer.", file=sys.stderr)
        return 1

    try:
        result = list_conversations(home=args.home, limit=limit)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_conversation_list_result(result)
    return 0


def run_conversations_inspect(args: argparse.Namespace) -> int:
    try:
        result = inspect_conversation(
            home=args.home,
            conversation_id=args.conversation_id,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_conversation_inspect_result(result)
    return 0


def run_conversations_message_inspect(args: argparse.Namespace) -> int:
    try:
        result = inspect_message(
            home=args.home,
            message_id=args.message_id,
            include_content=args.include_content,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_message_inspect_result(result)
    return 0


def run_conversations_provenance_message(args: argparse.Namespace) -> int:
    try:
        result = inspect_message_model_provenance(
            home=args.home,
            message_id=args.message_id,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_message_model_provenance_result(result)
    return 0


def run_conversations_provenance_invocation(args: argparse.Namespace) -> int:
    try:
        result = inspect_model_invocation_message_links(
            home=args.home,
            terminal_event_id=args.terminal_event_id,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_model_invocation_message_links_result(result)
    return 0


def run_conversations_provenance_capability_result_message(args: argparse.Namespace) -> int:
    try:
        result = inspect_message_capability_result_provenance(
            home=args.home,
            message_id=args.message_id,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_message_capability_result_provenance_result(result)
    return 0


def run_conversations_provenance_capability_invocation(args: argparse.Namespace) -> int:
    try:
        result = inspect_capability_invocation_message_links(
            home=args.home,
            trace_event_id=args.trace_event_id,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_capability_invocation_message_links_result(result)
    return 0


def run_conversations_causality_model_request(args: argparse.Namespace) -> int:
    try:
        result = inspect_model_invocation_capability_request_links(
            home=args.home,
            model_invocation_event_id=args.model_invocation_event_id,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_model_invocation_capability_request_links_result(result)
    return 0


def run_conversations_causality_capability_request(args: argparse.Namespace) -> int:
    try:
        result = inspect_capability_invocation_model_request_links(
            home=args.home,
            capability_invocation_trace_event_id=args.capability_invocation_trace_event_id,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_capability_invocation_model_request_links_result(result)
    return 0


def run_conversations_turn_step_inspect(args: argparse.Namespace) -> int:
    try:
        result = inspect_turn_step_chain(
            home=args.home,
            model_invocation_event_id=args.model_invocation_event_id,
            capability_invocation_trace_event_id=args.capability_invocation_trace_event_id,
            capability_result_message_id=args.capability_result_message_id,
            follow_up_model_invocation_event_id=args.follow_up_model_invocation_event_id,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_turn_step_chain_inspect_result(result)
    return 0


def conversation_text_from_args(args: argparse.Namespace) -> str:
    if args.text is not None:
        return args.text
    return sys.stdin.read()
