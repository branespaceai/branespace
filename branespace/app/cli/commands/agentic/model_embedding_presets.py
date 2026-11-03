from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from typing import Any

from branespace.app.cli.commands.common.administration import parse_positive_cli_int
from branespace.app.cli.presenters.rendering_agents import (
    print_model_embedding_target_preset_default_mutation_result,
    print_model_embedding_target_preset_list_result,
    print_model_embedding_target_preset_mutation_result,
    print_model_embedding_target_preset_result,
)
from branespace.app.services.models.embedding_presets import (
    ModelEmbeddingTargetPresetCommandError,
    ModelEmbeddingTargetPresetQueryError,
    clear_default_model_embedding_target_preset,
    create_model_embedding_target_preset,
    delete_model_embedding_target_preset,
    get_model_embedding_target_preset,
    list_model_embedding_target_presets,
    replace_model_embedding_target_preset,
    set_default_model_embedding_target_preset,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

CommandHandler = Callable[[argparse.Namespace], int]
ParserArgumentAdder = Callable[[argparse.ArgumentParser], None]


def register_model_embedding_target_preset_parsers(
    model_embedding_subcommands: Any,
    *,
    add_home_argument: ParserArgumentAdder,
) -> None:
    presets_parser = model_embedding_subcommands.add_parser(
        "presets",
        help="Manage independent model embedding target presets.",
    )
    subcommands = presets_parser.add_subparsers(
        dest="model_embedding_preset_command",
        required=True,
    )

    list_parser = subcommands.add_parser("list", help="List active embedding presets.")
    add_home_argument(list_parser)
    list_parser.add_argument("--limit", default="50", help="Maximum presets (1-100).")
    list_parser.add_argument("--after-preset-id", default=None)
    list_parser.set_defaults(func=run_model_embedding_presets_list)

    show_parser = subcommands.add_parser("show", help="Show one active or deleted preset.")
    show_parser.add_argument("preset_id")
    add_home_argument(show_parser)
    show_parser.set_defaults(func=run_model_embedding_presets_show)

    create_parser = subcommands.add_parser("create", help="Create an embedding preset.")
    add_home_argument(create_parser)
    _add_document_arguments(create_parser)
    _add_actor_argument(create_parser)
    create_parser.set_defaults(func=run_model_embedding_presets_create)

    replace_parser = subcommands.add_parser("replace", help="Replace a preset by revision.")
    replace_parser.add_argument("preset_id")
    replace_parser.add_argument("--expected-revision", required=True)
    add_home_argument(replace_parser)
    _add_document_arguments(replace_parser)
    _add_actor_argument(replace_parser)
    replace_parser.set_defaults(func=run_model_embedding_presets_replace)

    delete_parser = subcommands.add_parser("delete", help="Tombstone a preset by revision.")
    delete_parser.add_argument("preset_id")
    delete_parser.add_argument("--expected-revision", required=True)
    add_home_argument(delete_parser)
    _add_actor_argument(delete_parser)
    delete_parser.set_defaults(func=run_model_embedding_presets_delete)

    set_default_parser = subcommands.add_parser(
        "set-default",
        help="Set the explicit embedding target default.",
    )
    set_default_parser.add_argument("preset_id")
    set_default_parser.add_argument("--expected-revision", required=True)
    add_home_argument(set_default_parser)
    _add_actor_argument(set_default_parser)
    set_default_parser.set_defaults(func=run_model_embedding_presets_set_default)

    clear_default_parser = subcommands.add_parser(
        "clear-default",
        help="Clear the explicit embedding target default.",
    )
    clear_default_parser.add_argument("--expected-preset-id", default=None)
    clear_default_parser.add_argument("--expected-preset-revision", default=None)
    add_home_argument(clear_default_parser)
    _add_actor_argument(clear_default_parser)
    clear_default_parser.set_defaults(func=run_model_embedding_presets_clear_default)


def run_model_embedding_presets_list(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = list_model_embedding_target_presets(
            home=args.home,
            storage_provider=storage_provider,
            limit=parse_positive_cli_int("limit", args.limit, max_value=100),
            after_preset_id=args.after_preset_id,
        )
    except (ModelEmbeddingTargetPresetQueryError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print_model_embedding_target_preset_list_result(result)
    return 0


def run_model_embedding_presets_show(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = get_model_embedding_target_preset(
            home=args.home,
            storage_provider=storage_provider,
            preset_id=args.preset_id,
        )
    except (ModelEmbeddingTargetPresetQueryError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print_model_embedding_target_preset_result(result)
    return 0


def run_model_embedding_presets_create(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = create_model_embedding_target_preset(
            home=args.home,
            storage_provider=storage_provider,
            **_document_from_args(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (ModelEmbeddingTargetPresetCommandError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print_model_embedding_target_preset_mutation_result(result)
    return 0


def run_model_embedding_presets_replace(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = replace_model_embedding_target_preset(
            home=args.home,
            storage_provider=storage_provider,
            preset_id=args.preset_id,
            expected_revision=args.expected_revision,
            **_document_from_args(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (ModelEmbeddingTargetPresetCommandError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print_model_embedding_target_preset_mutation_result(result)
    return 0


def run_model_embedding_presets_delete(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = delete_model_embedding_target_preset(
            home=args.home,
            storage_provider=storage_provider,
            preset_id=args.preset_id,
            expected_revision=args.expected_revision,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (ModelEmbeddingTargetPresetCommandError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print_model_embedding_target_preset_mutation_result(result)
    return 0


def run_model_embedding_presets_set_default(
    args: argparse.Namespace, *, storage_provider=None
) -> int:
    try:
        result = set_default_model_embedding_target_preset(
            home=args.home,
            storage_provider=storage_provider,
            preset_id=args.preset_id,
            expected_revision=args.expected_revision,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (ModelEmbeddingTargetPresetCommandError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print_model_embedding_target_preset_default_mutation_result(result)
    return 0


def run_model_embedding_presets_clear_default(
    args: argparse.Namespace, *, storage_provider=None
) -> int:
    if (args.expected_preset_id is None) != (args.expected_preset_revision is None):
        print("default embedding preset identity must be supplied together.", file=sys.stderr)
        return 1
    try:
        result = clear_default_model_embedding_target_preset(
            home=args.home,
            storage_provider=storage_provider,
            expected_preset_id=args.expected_preset_id,
            expected_preset_revision=args.expected_preset_revision,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (ModelEmbeddingTargetPresetCommandError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print_model_embedding_target_preset_default_mutation_result(result)
    return 0


def _add_document_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--display-name", required=True)
    parser.add_argument("--embedding-provider-id", required=True)
    parser.add_argument("--embedding-provider-plugin-id", required=True)
    parser.add_argument("--embedding-model-id", required=True)


def _add_actor_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--actor-id", default=None)


def _document_from_args(args: argparse.Namespace) -> dict[str, str]:
    return {
        "display_name": args.display_name,
        "embedding_provider_id": args.embedding_provider_id,
        "embedding_provider_plugin_id": args.embedding_provider_plugin_id,
        "embedding_model_id": args.embedding_model_id,
    }
