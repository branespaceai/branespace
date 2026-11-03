from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from typing import Any

from branespace.app.cli.commands.common.administration import parse_positive_cli_int
from branespace.app.cli.sequential import function_tool_presets
from branespace.app.services.agents.sequential_presets import (
    SequentialAgentRunCompositionPresetCommandError,
    SequentialAgentRunCompositionPresetQueryError,
    clear_default_sequential_agent_run_composition_preset,
    delete_sequential_agent_run_composition_preset,
    get_sequential_agent_run_composition_preset,
    list_sequential_agent_run_composition_presets,
    set_default_sequential_agent_run_composition_preset,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

ParserArgumentAdder = Callable[[argparse.ArgumentParser], None]


def register_sequential_agent_run_preset_parsers(
    agent_runs_subcommands: Any,
    *,
    add_home_argument: ParserArgumentAdder,
) -> None:
    function_tool_presets.register_parsers(
        agent_runs_subcommands, add_home_argument=add_home_argument
    )
    parser = agent_runs_subcommands.add_parser(
        "sequential-presets",
        help="Manage durable sequential agent, model, Memory, and computer profiles.",
        description=(
            "Inspect and administer durable sequential profiles. "
            "Create and replace profiles through the hosted System Profiles surface."
        ),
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


def _add_actor_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--actor-id", default="local.node.operator")


def run_list(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = list_sequential_agent_run_composition_presets(
            home=args.home,
            storage_provider=storage_provider,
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



def run_show(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = get_sequential_agent_run_composition_preset(
            home=args.home,
            storage_provider=storage_provider,
            preset_id=args.preset_id,
        )
    except (SequentialAgentRunCompositionPresetQueryError, ValueError) as exc:
        return _error(exc)
    _print_preset(result)
    return 0



def run_delete(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = delete_sequential_agent_run_composition_preset(
            home=args.home,
            storage_provider=storage_provider,
            preset_id=args.preset_id,
            expected_revision=args.expected_revision,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (SequentialAgentRunCompositionPresetCommandError, ValueError) as exc:
        return _error(exc)
    _print_mutation(result)
    return 0



def run_set_default(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = set_default_sequential_agent_run_composition_preset(
            home=args.home,
            storage_provider=storage_provider,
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



def run_clear_default(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = clear_default_sequential_agent_run_composition_preset(
            home=args.home,
            storage_provider=storage_provider,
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
        (
            "computer_resource_reference",
            getattr(result, "computer_resource_reference", None),
        ),
        ("computer_selection_id", getattr(result, "computer_selection_id", None)),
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
