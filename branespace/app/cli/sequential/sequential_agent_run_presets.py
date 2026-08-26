from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from typing import Any

from branespace.app.cli.commands.administration import parse_positive_cli_int
from branespace.app.services.sequential_agent_run_composition_presets import (
    SequentialAgentRunCompositionPresetCommandError,
    SequentialAgentRunCompositionPresetQueryError,
    clear_default_sequential_agent_run_composition_preset,
    create_sequential_agent_run_composition_preset,
    delete_sequential_agent_run_composition_preset,
    get_sequential_agent_run_composition_preset,
    list_sequential_agent_run_composition_presets,
    replace_sequential_agent_run_composition_preset,
    set_default_sequential_agent_run_composition_preset,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

ParserArgumentAdder = Callable[[argparse.ArgumentParser], None]


def register_sequential_agent_run_preset_parsers(
    agent_runs_subcommands: Any,
    *,
    add_home_argument: ParserArgumentAdder,
) -> None:
    parser = agent_runs_subcommands.add_parser(
        "sequential-presets",
        help="Manage durable sequential agent, model, Memory, and computer profiles.",
    )
    subcommands = parser.add_subparsers(
        dest="sequential_agent_run_preset_command",
        required=True,
    )

    list_parser = subcommands.add_parser("list", help="List active sequential profiles.")
    add_home_argument(list_parser)
    list_parser.add_argument("--limit", default="50")
    list_parser.add_argument("--after-preset-id", default=None)
    list_parser.set_defaults(func=run_list)

    show_parser = subcommands.add_parser("show", help="Show one sequential profile.")
    show_parser.add_argument("preset_id")
    add_home_argument(show_parser)
    show_parser.set_defaults(func=run_show)

    create_parser = subcommands.add_parser("create", help="Create a sequential profile.")
    add_home_argument(create_parser)
    _add_document_arguments(create_parser)
    _add_actor_argument(create_parser)
    create_parser.set_defaults(func=run_create)

    replace_parser = subcommands.add_parser("replace", help="Replace a profile by revision.")
    replace_parser.add_argument("preset_id")
    replace_parser.add_argument("--expected-revision", required=True)
    add_home_argument(replace_parser)
    _add_document_arguments(replace_parser)
    _add_actor_argument(replace_parser)
    replace_parser.set_defaults(func=run_replace)

    delete_parser = subcommands.add_parser("delete", help="Tombstone a profile by revision.")
    delete_parser.add_argument("preset_id")
    delete_parser.add_argument("--expected-revision", required=True)
    add_home_argument(delete_parser)
    _add_actor_argument(delete_parser)
    delete_parser.set_defaults(func=run_delete)

    default_parser = subcommands.add_parser("set-default", help="Set the default profile.")
    default_parser.add_argument("preset_id")
    default_parser.add_argument("--expected-revision", required=True)
    add_home_argument(default_parser)
    _add_actor_argument(default_parser)
    default_parser.set_defaults(func=run_set_default)

    clear_parser = subcommands.add_parser("clear-default", help="Clear the default profile.")
    clear_parser.add_argument("--expected-preset-id", default=None)
    clear_parser.add_argument("--expected-preset-revision", default=None)
    add_home_argument(clear_parser)
    _add_actor_argument(clear_parser)
    clear_parser.set_defaults(func=run_clear_default)


def _add_document_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--display-name", required=True)
    parser.add_argument("--agent-provider-id", required=True)
    parser.add_argument("--agent-provider-plugin-id", required=True)
    parser.add_argument("--model-provider-id", required=True)
    parser.add_argument("--model-provider-plugin-id", required=True)
    parser.add_argument("--model-id", required=True)
    parser.add_argument(
        "--memory-mode",
        choices=("disabled", "bound"),
        default="disabled",
    )
    parser.add_argument("--memory-plugin-id", default=None)
    parser.add_argument("--memory-recall-provider-id", default=None)
    parser.add_argument("--memory-observe-provider-id", default=None)
    parser.add_argument("--memory-scope-id", default=None)
    parser.add_argument("--computer-resource-reference", required=True)


def _add_actor_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--actor-id", default="local.node.operator")


def run_list(args: argparse.Namespace) -> int:
    try:
        result = list_sequential_agent_run_composition_presets(
            home=args.home,
            limit=parse_positive_cli_int("limit", args.limit, max_value=100),
            after_preset_id=args.after_preset_id,
        )
    except (SequentialAgentRunCompositionPresetQueryError, ValueError) as exc:
        return _error(exc)
    print(f"family: {result.family}")
    print(f"execution_profile: {result.execution_profile}")
    print(f"returned_count: {result.returned_count}")
    print(f"next_after_preset_id: {result.next_after_preset_id or 'none'}")
    _print_default(result.default)
    if not result.presets:
        print("presets: none")
    for index, preset in enumerate(result.presets):
        print(f"preset_{index}:")
        _print_preset(preset, prefix="  ")
    return 0


def run_show(args: argparse.Namespace) -> int:
    try:
        result = get_sequential_agent_run_composition_preset(
            home=args.home,
            preset_id=args.preset_id,
        )
    except (SequentialAgentRunCompositionPresetQueryError, ValueError) as exc:
        return _error(exc)
    _print_preset(result)
    return 0


def run_create(args: argparse.Namespace) -> int:
    try:
        result = create_sequential_agent_run_composition_preset(
            home=args.home,
            **_document(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (SequentialAgentRunCompositionPresetCommandError, ValueError) as exc:
        return _error(exc)
    _print_mutation(result)
    return 0


def run_replace(args: argparse.Namespace) -> int:
    try:
        result = replace_sequential_agent_run_composition_preset(
            home=args.home,
            preset_id=args.preset_id,
            expected_revision=args.expected_revision,
            **_document(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (SequentialAgentRunCompositionPresetCommandError, ValueError) as exc:
        return _error(exc)
    _print_mutation(result)
    return 0


def run_delete(args: argparse.Namespace) -> int:
    try:
        result = delete_sequential_agent_run_composition_preset(
            home=args.home,
            preset_id=args.preset_id,
            expected_revision=args.expected_revision,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (SequentialAgentRunCompositionPresetCommandError, ValueError) as exc:
        return _error(exc)
    _print_mutation(result)
    return 0


def run_set_default(args: argparse.Namespace) -> int:
    try:
        result = set_default_sequential_agent_run_composition_preset(
            home=args.home,
            preset_id=args.preset_id,
            expected_revision=args.expected_revision,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (SequentialAgentRunCompositionPresetCommandError, ValueError) as exc:
        return _error(exc)
    print(f"changed: {'yes' if result.changed else 'no'}")
    _print_default(result.default)
    return 0


def run_clear_default(args: argparse.Namespace) -> int:
    try:
        result = clear_default_sequential_agent_run_composition_preset(
            home=args.home,
            expected_preset_id=args.expected_preset_id,
            expected_preset_revision=args.expected_preset_revision,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (SequentialAgentRunCompositionPresetCommandError, ValueError) as exc:
        return _error(exc)
    print(f"changed: {'yes' if result.changed else 'no'}")
    _print_default(result.default)
    return 0


def _document(args: argparse.Namespace) -> dict[str, str | None]:
    return {
        "display_name": args.display_name,
        "agent_provider_id": args.agent_provider_id,
        "agent_provider_plugin_id": args.agent_provider_plugin_id,
        "model_provider_id": args.model_provider_id,
        "model_provider_plugin_id": args.model_provider_plugin_id,
        "model_id": args.model_id,
        "memory_mode": args.memory_mode,
        "memory_plugin_id": args.memory_plugin_id,
        "memory_recall_provider_id": args.memory_recall_provider_id,
        "memory_observe_provider_id": args.memory_observe_provider_id,
        "memory_scope_id": args.memory_scope_id,
        "computer_resource_reference": args.computer_resource_reference,
    }


def _print_mutation(result) -> None:
    print(f"changed: {'yes' if result.changed else 'no'}")
    _print_preset(result.preset)


def _print_preset(result, *, prefix: str = "") -> None:
    values = (
        ("family", result.family),
        ("execution_profile", result.execution_profile),
        ("preset_id", result.preset_id),
        ("display_name", result.display_name),
        ("agent_provider_id", result.agent_provider_id),
        ("agent_provider_plugin_id", result.agent_provider_plugin_id),
        ("model_provider_id", result.model_provider_id),
        ("model_provider_plugin_id", result.model_provider_plugin_id),
        ("model_id", result.model_id),
        ("memory_mode", result.memory_mode),
        ("memory_plugin_id", result.memory_plugin_id),
        ("memory_recall_provider_id", result.memory_recall_provider_id),
        ("memory_observe_provider_id", result.memory_observe_provider_id),
        ("memory_scope_id", result.memory_scope_id),
        ("computer_resource_reference", result.computer_resource_reference),
        ("revision", result.revision),
        ("status", result.status),
    )
    for name, value in values:
        print(f"{prefix}{name}: {value if value is not None else 'none'}")


def _print_default(result) -> None:
    if result is None:
        print("default: none")
        return
    print(f"default_preset_id: {result.preset_id}")
    print(f"default_preset_revision: {result.preset_revision}")
    print(f"default_set_at: {result.set_at}")


def _error(exc: Exception) -> int:
    print(str(exc), file=sys.stderr)
    return 1
