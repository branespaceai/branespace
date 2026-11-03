from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from typing import Any

import branespace.app.services.agents.runs.memory_aware as memory_agent_runs
from branespace.app.cli.commands.agentic import (
    model_embedding_presets,
    model_provider_catalog,
)
from branespace.app.cli.commands.common.administration import (
    parse_positive_cli_int,
    plugin_source_roots_from_args,
)
from branespace.app.cli.presenters.rendering_agents import (
    print_agent_run_authority_command_result,
    print_agent_run_composition_preset_default_mutation_result,
    print_agent_run_composition_preset_list_result,
    print_agent_run_composition_preset_mutation_result,
    print_agent_run_composition_preset_result,
    print_agent_run_invocation_result,
    print_local_model_inference_result,
    print_memory_aware_agent_run_authority_result,
    print_model_embedding_authority_command_result,
    print_model_inference_authority_command_result,
)
from branespace.app.cli.sequential import (
    sequential_agent_run_presets,
    sequential_agent_runs,
)
from branespace.app.services.agents.composition_presets import (
    AgentRunCompositionPresetCommandError,
    AgentRunCompositionPresetQueryError,
    clear_default_agent_run_composition_preset,
    create_agent_run_composition_preset,
    delete_agent_run_composition_preset,
    get_agent_run_composition_preset,
    list_agent_run_composition_presets,
    replace_agent_run_composition_preset,
    set_default_agent_run_composition_preset,
)
from branespace.app.services.agents.runs.core import (
    invoke_agent_run,
    invoke_agent_run_from_local_operator,
)
from branespace.app.services.agents.runs.core.authority_commands import (
    AgentRunAuthorityOutcomeUnknown,
)
from branespace.app.services.governance.capabilities.invocation_traces import TRACE_FAILED_STATE
from branespace.app.services.memory.operation_authority.authority_commands import (
    MemoryOperationAuthorityOutcomeUnknown,
)
from branespace.app.services.models.embedding.authority_commands import (
    ModelEmbeddingAuthorityOutcomeUnknown,
)
from branespace.app.services.models.inference import (
    LocalModelInferenceInvocationResult,
    ModelInferenceAuthorityCommandError,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

CommandHandler = Callable[[argparse.Namespace], int]
ParserArgumentAdder = Callable[[argparse.ArgumentParser], None]


def register_agent_run_parsers(
    subcommands: Any,
    *,
    add_home_argument: ParserArgumentAdder,
    add_plugin_source_roots_argument: ParserArgumentAdder,
    add_agent_run_authority_arguments: ParserArgumentAdder,
    add_memory_aware_agent_run_profile_arguments: ParserArgumentAdder,
    add_memory_aware_agent_run_authority_arguments: ParserArgumentAdder,
    run_agent_runs_invoke: CommandHandler,
    run_agent_runs_sequential_invoke: CommandHandler,
    run_agent_runs_sequential_approve: CommandHandler,
    run_agent_runs_inspect: CommandHandler,
    run_agent_runs_authority_grant: CommandHandler,
    run_agent_runs_authority_revoke: CommandHandler,
    run_memory_aware_agent_run_invoke: CommandHandler,
    run_memory_aware_agent_run_authority_grant: CommandHandler,
    run_memory_aware_agent_run_authority_revoke: CommandHandler,
    run_agent_run_presets_list: CommandHandler,
    run_agent_run_presets_show: CommandHandler,
    run_agent_run_presets_create: CommandHandler,
    run_agent_run_presets_replace: CommandHandler,
    run_agent_run_presets_delete: CommandHandler,
    run_agent_run_presets_set_default: CommandHandler,
    run_agent_run_presets_clear_default: CommandHandler,
) -> None:
    agent_runs_parser = subcommands.add_parser(
        "agent-runs",
        description="Invoke and authorize bounded agent runs through trusted local commands.",
        help="Invoke and authorize bounded agent runs through trusted local commands.",
    )
    agent_runs_subcommands = agent_runs_parser.add_subparsers(
        dest="agent_runs_command",
        required=True,
    )
    agent_runs_invoke_parser = agent_runs_subcommands.add_parser(
        "invoke",
        help="Invoke one bounded agent run through the trusted local CLI path.",
    )
    add_home_argument(agent_runs_invoke_parser)
    add_plugin_source_roots_argument(agent_runs_invoke_parser)
    agent_runs_invoke_parser.add_argument(
        "--caller-plugin-id",
        help=(
            "Optional real caller plugin id for plugin-delegated invocation. "
            "Omit for a direct local-operator attempt."
        ),
    )
    agent_runs_invoke_parser.add_argument(
        "--agent-provider-id",
        required=True,
        help="Explicit active agent provider id to invoke.",
    )
    agent_runs_invoke_parser.add_argument(
        "--model-provider-id",
        required=True,
        help="Explicit active leaf model provider id to bind.",
    )
    agent_runs_invoke_parser.add_argument(
        "--model-id",
        required=True,
        help="Exact leaf provider model id to bind.",
    )
    agent_runs_invoke_parser.add_argument(
        "--goal-text",
        dest="goal_text_blocks",
        action="append",
        required=True,
        help="Ordered goal text block. May be repeated.",
    )
    agent_runs_invoke_parser.set_defaults(func=run_agent_runs_invoke)

    register_agent_run_composition_preset_parsers(
        agent_runs_subcommands,
        add_home_argument=add_home_argument,
        run_list=run_agent_run_presets_list,
        run_show=run_agent_run_presets_show,
        run_create=run_agent_run_presets_create,
        run_replace=run_agent_run_presets_replace,
        run_delete=run_agent_run_presets_delete,
        run_set_default=run_agent_run_presets_set_default,
        run_clear_default=run_agent_run_presets_clear_default,
    )

    sequential_agent_run_presets.register_sequential_agent_run_preset_parsers(
        agent_runs_subcommands,
        add_home_argument=add_home_argument,
    )

    sequential_agent_runs.register_sequential_agent_run_parsers(
        agent_runs_subcommands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
        run_agent_runs_sequential_invoke=run_agent_runs_sequential_invoke,
        run_agent_runs_sequential_approve=run_agent_runs_sequential_approve,
        run_agent_runs_inspect=run_agent_runs_inspect,
    )

    agent_runs_authority_parser = agent_runs_subcommands.add_parser(
        "authority",
        help="Grant or revoke exact trusted local agent-run authority.",
    )
    agent_runs_authority_subcommands = agent_runs_authority_parser.add_subparsers(
        dest="agent_runs_authority_command",
        required=True,
    )
    agent_runs_authority_grant_parser = agent_runs_authority_subcommands.add_parser(
        "grant",
        help="Grant exact authority for one caller, agent provider, and leaf model.",
    )
    add_agent_run_authority_arguments(agent_runs_authority_grant_parser)
    agent_runs_authority_grant_parser.set_defaults(func=run_agent_runs_authority_grant)

    agent_runs_authority_revoke_parser = agent_runs_authority_subcommands.add_parser(
        "revoke",
        help="Revoke exact authority for one caller, agent provider, and leaf model.",
    )
    add_agent_run_authority_arguments(agent_runs_authority_revoke_parser)
    agent_runs_authority_revoke_parser.set_defaults(func=run_agent_runs_authority_revoke)

    memory_aware_agent_run_parser = agent_runs_subcommands.add_parser(
        "memory-aware-invoke",
        help="Invoke one Memory-aware agent run with the prompt read only from stdin.",
    )
    add_memory_aware_agent_run_profile_arguments(memory_aware_agent_run_parser)
    memory_aware_agent_run_parser.set_defaults(func=run_memory_aware_agent_run_invoke)

    memory_agent_authority_parser = agent_runs_subcommands.add_parser(
        "memory-authority",
        help="Grant or revoke one exact Memory-aware agent-run lane.",
    )
    memory_agent_authority_subcommands = memory_agent_authority_parser.add_subparsers(
        dest="memory_agent_authority_command",
        required=True,
    )
    memory_agent_authority_grant_parser = memory_agent_authority_subcommands.add_parser(
        "grant",
        help="Grant one exact Recall or Observe lane in a complete Memory-aware profile.",
    )
    add_memory_aware_agent_run_authority_arguments(memory_agent_authority_grant_parser)
    memory_agent_authority_grant_parser.set_defaults(
        func=run_memory_aware_agent_run_authority_grant
    )
    memory_agent_authority_revoke_parser = memory_agent_authority_subcommands.add_parser(
        "revoke",
        help="Revoke one exact Recall or Observe lane in a complete Memory-aware profile.",
    )
    add_memory_aware_agent_run_authority_arguments(memory_agent_authority_revoke_parser)
    memory_agent_authority_revoke_parser.set_defaults(
        func=run_memory_aware_agent_run_authority_revoke
    )


def register_agent_run_composition_preset_parsers(
    agent_runs_subcommands: Any,
    *,
    add_home_argument: ParserArgumentAdder,
    run_list: CommandHandler,
    run_show: CommandHandler,
    run_create: CommandHandler,
    run_replace: CommandHandler,
    run_delete: CommandHandler,
    run_set_default: CommandHandler,
    run_clear_default: CommandHandler,
) -> None:
    presets_parser = agent_runs_subcommands.add_parser(
        "presets",
        help="Manage model-only Agent Run composition presets.",
    )
    preset_subcommands = presets_parser.add_subparsers(
        dest="agent_run_preset_command",
        required=True,
    )

    list_parser = preset_subcommands.add_parser(
        "list",
        help="List active model-only composition presets and the explicit default.",
    )
    add_home_argument(list_parser)
    list_parser.add_argument("--limit", default="50", help="Maximum presets to return (1-100).")
    list_parser.add_argument(
        "--after-preset-id",
        default=None,
        help="Optional exclusive preset id cursor.",
    )
    list_parser.set_defaults(func=run_list)

    show_parser = preset_subcommands.add_parser(
        "show",
        help="Show one active or deleted composition preset.",
    )
    show_parser.add_argument("preset_id", help="Opaque composition preset id.")
    add_home_argument(show_parser)
    show_parser.set_defaults(func=run_show)

    create_parser = preset_subcommands.add_parser(
        "create",
        help="Create one model-only composition preset.",
    )
    add_home_argument(create_parser)
    add_agent_run_composition_preset_document_arguments(create_parser)
    add_agent_run_composition_preset_actor_argument(create_parser)
    create_parser.set_defaults(func=run_create)

    replace_parser = preset_subcommands.add_parser(
        "replace",
        help="Replace one complete composition preset document by revision.",
    )
    replace_parser.add_argument("preset_id", help="Opaque composition preset id.")
    replace_parser.add_argument(
        "--expected-revision",
        required=True,
        help="Exact revision read before replacement.",
    )
    add_home_argument(replace_parser)
    add_agent_run_composition_preset_document_arguments(replace_parser)
    add_agent_run_composition_preset_actor_argument(replace_parser)
    replace_parser.set_defaults(func=run_replace)

    delete_parser = preset_subcommands.add_parser(
        "delete",
        help="Tombstone one composition preset by revision.",
    )
    delete_parser.add_argument("preset_id", help="Opaque composition preset id.")
    delete_parser.add_argument(
        "--expected-revision",
        required=True,
        help="Exact revision read before deletion.",
    )
    add_home_argument(delete_parser)
    add_agent_run_composition_preset_actor_argument(delete_parser)
    delete_parser.set_defaults(func=run_delete)

    set_default_parser = preset_subcommands.add_parser(
        "set-default",
        help="Set the explicit model-only composition default by revision.",
    )
    set_default_parser.add_argument("preset_id", help="Opaque composition preset id.")
    set_default_parser.add_argument(
        "--expected-revision",
        required=True,
        help="Exact active preset revision read before selection.",
    )
    add_home_argument(set_default_parser)
    add_agent_run_composition_preset_actor_argument(set_default_parser)
    set_default_parser.set_defaults(func=run_set_default)

    clear_default_parser = preset_subcommands.add_parser(
        "clear-default",
        help="Clear the explicit default using the last-read default identity.",
    )
    clear_default_parser.add_argument(
        "--expected-preset-id",
        default=None,
        help="Last-read default preset id; omit only to assert no default.",
    )
    clear_default_parser.add_argument(
        "--expected-preset-revision",
        default=None,
        help="Last-read default preset revision; omit only to assert no default.",
    )
    add_home_argument(clear_default_parser)
    add_agent_run_composition_preset_actor_argument(clear_default_parser)
    clear_default_parser.set_defaults(func=run_clear_default)


def add_agent_run_composition_preset_document_arguments(
    parser: argparse.ArgumentParser,
) -> None:
    parser.add_argument("--display-name", required=True, help="Human-readable preset name.")
    parser.add_argument(
        "--agent-provider-id",
        required=True,
        help="Exact active agent provider id intended by the preset.",
    )
    parser.add_argument(
        "--agent-provider-plugin-id",
        required=True,
        help="Exact plugin that must own the intended agent provider.",
    )
    parser.add_argument(
        "--model-provider-id",
        required=True,
        help="Exact leaf model provider id intended by the preset.",
    )
    parser.add_argument(
        "--model-provider-plugin-id",
        required=True,
        help="Exact plugin that must own the intended model provider.",
    )
    parser.add_argument("--model-id", required=True, help="Exact intended provider model id.")


def add_agent_run_composition_preset_actor_argument(
    parser: argparse.ArgumentParser,
) -> None:
    parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recorded on the canonical event.",
    )


def register_model_parsers(
    subcommands: Any,
    *,
    add_home_argument: ParserArgumentAdder,
    add_plugin_source_roots_argument: ParserArgumentAdder,
    add_model_embedding_authority_arguments: ParserArgumentAdder,
    run_model_provider_options_list: CommandHandler,
    run_model_provider_account_catalog_list: CommandHandler,
    run_model_inference_invoke: CommandHandler,
    run_model_inference_authority_grant: CommandHandler,
    run_model_inference_authority_revoke: CommandHandler,
    run_model_embedding_authority_grant: CommandHandler,
    run_model_embedding_authority_revoke: CommandHandler,
) -> None:
    model_provider_options_parser = subcommands.add_parser(
        "model-provider-options",
        description="List transient model options from one exact active provider.",
        help="List transient model options from one exact active provider.",
    )
    model_provider_options_subcommands = model_provider_options_parser.add_subparsers(
        dest="model_provider_options_command",
        required=True,
    )
    model_provider_options_list_parser = model_provider_options_subcommands.add_parser(
        "list",
        help="List bounded model.infer or model.embed options without invoking a model.",
    )
    add_home_argument(model_provider_options_list_parser)
    add_plugin_source_roots_argument(model_provider_options_list_parser)
    model_provider_options_list_parser.add_argument(
        "--provider-id",
        required=True,
        help="Exact active model provider id to inspect.",
    )
    model_provider_options_list_parser.add_argument(
        "--max-options",
        default=str(model_provider_catalog.MODEL_PROVIDER_OPTIONS_MAX_OPTIONS),
        help=(
            "Maximum options to return. Defaults to "
            f"{model_provider_catalog.MODEL_PROVIDER_OPTIONS_MAX_OPTIONS}."
        ),
    )
    model_provider_options_list_parser.set_defaults(func=run_model_provider_options_list)

    model_provider_account_catalog_parser = subcommands.add_parser(
        "model-provider-account-catalog",
        description="List account-visible models from one exact configured provider.",
        help="List account-visible models from one exact configured provider.",
    )
    model_provider_account_catalog_subcommands = (
        model_provider_account_catalog_parser.add_subparsers(
            dest="model_provider_account_catalog_command",
            required=True,
        )
    )
    model_provider_account_catalog_list_parser = (
        model_provider_account_catalog_subcommands.add_parser(
            "list",
            help="Perform one bounded provider-account model catalog read.",
        )
    )
    add_home_argument(model_provider_account_catalog_list_parser)
    add_plugin_source_roots_argument(model_provider_account_catalog_list_parser)
    model_provider_account_catalog_list_parser.add_argument(
        "--provider-id",
        required=True,
        help="Exact active model provider id to query.",
    )
    model_provider_account_catalog_list_parser.add_argument(
        "--max-models",
        default=str(model_provider_catalog.MODEL_PROVIDER_ACCOUNT_CATALOG_MAX_MODELS),
        help=(
            "Maximum account-visible models to return. Defaults to "
            f"{model_provider_catalog.MODEL_PROVIDER_ACCOUNT_CATALOG_MAX_MODELS}."
        ),
    )
    model_provider_account_catalog_list_parser.set_defaults(
        func=run_model_provider_account_catalog_list
    )

    model_inference_parser = subcommands.add_parser(
        "model-inference",
        description="Invoke models through trusted local model inference commands.",
        help="Invoke models through trusted local model inference commands.",
    )
    model_inference_subcommands = model_inference_parser.add_subparsers(
        dest="model_inference_command",
        required=True,
    )
    model_inference_invoke_parser = model_inference_subcommands.add_parser(
        "invoke",
        help="Invoke a model provider through the trusted local CLI path.",
    )
    add_home_argument(model_inference_invoke_parser)
    add_plugin_source_roots_argument(model_inference_invoke_parser)
    model_inference_invoke_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id requesting model inference.",
    )
    model_inference_invoke_parser.add_argument(
        "--provider-id",
        required=True,
        help="Active model provider id to invoke.",
    )
    model_inference_invoke_parser.add_argument(
        "--model-id",
        required=True,
        help="Provider model id to request.",
    )
    model_inference_invoke_parser.add_argument(
        "--input-text",
        default=None,
        help="Text input to send. If omitted, stdin is read.",
    )
    model_inference_invoke_parser.set_defaults(func=run_model_inference_invoke)

    model_inference_authority_parser = model_inference_subcommands.add_parser(
        "authority",
        help="Grant or revoke trusted local model provider authority.",
    )
    model_inference_authority_subcommands = model_inference_authority_parser.add_subparsers(
        dest="model_inference_authority_command",
        required=True,
    )
    model_inference_authority_grant_parser = model_inference_authority_subcommands.add_parser(
        "grant",
        help="Grant exact authority for one caller, provider, and model.",
    )
    add_home_argument(model_inference_authority_grant_parser)
    add_plugin_source_roots_argument(model_inference_authority_grant_parser)
    model_inference_authority_grant_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id receiving model inference authority.",
    )
    model_inference_authority_grant_parser.add_argument(
        "--provider-id",
        required=True,
        help="Active model provider id to authorize.",
    )
    model_inference_authority_grant_parser.add_argument(
        "--model-id",
        required=True,
        help="Exact provider model id to authorize.",
    )
    model_inference_authority_grant_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who granted authority.",
    )
    model_inference_authority_grant_parser.set_defaults(func=run_model_inference_authority_grant)

    model_inference_authority_revoke_parser = model_inference_authority_subcommands.add_parser(
        "revoke",
        help="Revoke exact authority for one caller, provider, and model.",
    )
    add_home_argument(model_inference_authority_revoke_parser)
    add_plugin_source_roots_argument(model_inference_authority_revoke_parser)
    model_inference_authority_revoke_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id whose model inference authority should be revoked.",
    )
    model_inference_authority_revoke_parser.add_argument(
        "--provider-id",
        required=True,
        help="Active model provider id whose authority should be revoked.",
    )
    model_inference_authority_revoke_parser.add_argument(
        "--model-id",
        required=True,
        help="Exact provider model id whose authority should be revoked.",
    )
    model_inference_authority_revoke_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who revoked authority.",
    )
    model_inference_authority_revoke_parser.set_defaults(func=run_model_inference_authority_revoke)

    model_embedding_parser = subcommands.add_parser(
        "model-embedding",
        description="Manage exact embedding targets and provider authority.",
        help="Manage exact embedding targets and provider authority.",
    )
    model_embedding_subcommands = model_embedding_parser.add_subparsers(
        dest="model_embedding_command",
        required=True,
    )
    model_embedding_presets.register_model_embedding_target_preset_parsers(
        model_embedding_subcommands,
        add_home_argument=add_home_argument,
    )
    model_embedding_authority_parser = model_embedding_subcommands.add_parser(
        "authority",
        help="Grant or revoke exact model embedding authority.",
    )
    model_embedding_authority_subcommands = model_embedding_authority_parser.add_subparsers(
        dest="model_embedding_authority_command",
        required=True,
    )
    model_embedding_authority_grant_parser = model_embedding_authority_subcommands.add_parser(
        "grant",
        help="Grant exact model embedding authority to one caller plugin.",
    )
    add_model_embedding_authority_arguments(model_embedding_authority_grant_parser)
    model_embedding_authority_grant_parser.set_defaults(func=run_model_embedding_authority_grant)
    model_embedding_authority_revoke_parser = model_embedding_authority_subcommands.add_parser(
        "revoke",
        help="Revoke exact model embedding authority from one caller plugin.",
    )
    add_model_embedding_authority_arguments(model_embedding_authority_revoke_parser)
    model_embedding_authority_revoke_parser.set_defaults(func=run_model_embedding_authority_revoke)


def run_agent_runs_invoke(
    args: argparse.Namespace, *, storage_provider=None, native_stats_repository=None
) -> int:
    try:
        arguments = {
            "home": args.home,
            "storage_provider": storage_provider,
            "native_stats_repository": native_stats_repository,
            "request_payload": agent_run_request_payload_from_args(args),
            "agent_provider_id": args.agent_provider_id,
            "model_provider_id": args.model_provider_id,
            "model_id": args.model_id,
            "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
            "plugin_source_roots": plugin_source_roots_from_args(args),
        }
        if args.caller_plugin_id is None:
            result = invoke_agent_run_from_local_operator(**arguments)
        else:
            result = invoke_agent_run(
                caller_plugin_id=args.caller_plugin_id,
                **arguments,
            )
    except OSError, RuntimeError, ValueError:
        print("Agent run invocation failed.", file=sys.stderr)
        return 1

    print_agent_run_invocation_result(result)
    return 0 if result.invocation_state == "succeeded" else 1


def run_agent_runs_authority_grant(args: argparse.Namespace, *, command) -> int:
    return run_agent_runs_authority_command(args, operation="grant", command=command)


def run_agent_runs_authority_revoke(args: argparse.Namespace, *, command) -> int:
    return run_agent_runs_authority_command(args, operation="revoke", command=command)


def run_agent_run_presets_list(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = list_agent_run_composition_presets(
            home=args.home,
            storage_provider=storage_provider,
            limit=parse_positive_cli_int("limit", args.limit, max_value=100),
            after_preset_id=args.after_preset_id,
        )
    except (AgentRunCompositionPresetQueryError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print_agent_run_composition_preset_list_result(result)
    return 0


def run_agent_run_presets_show(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = get_agent_run_composition_preset(
            home=args.home,
            storage_provider=storage_provider,
            preset_id=args.preset_id,
        )
    except (AgentRunCompositionPresetQueryError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print_agent_run_composition_preset_result(result)
    return 0


def run_agent_run_presets_create(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = create_agent_run_composition_preset(
            home=args.home,
            storage_provider=storage_provider,
            **agent_run_composition_preset_document_from_args(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (AgentRunCompositionPresetCommandError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print_agent_run_composition_preset_mutation_result(result)
    return 0


def run_agent_run_presets_replace(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = replace_agent_run_composition_preset(
            home=args.home,
            storage_provider=storage_provider,
            preset_id=args.preset_id,
            expected_revision=args.expected_revision,
            **agent_run_composition_preset_document_from_args(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (AgentRunCompositionPresetCommandError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print_agent_run_composition_preset_mutation_result(result)
    return 0


def run_agent_run_presets_delete(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = delete_agent_run_composition_preset(
            home=args.home,
            storage_provider=storage_provider,
            preset_id=args.preset_id,
            expected_revision=args.expected_revision,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (AgentRunCompositionPresetCommandError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print_agent_run_composition_preset_mutation_result(result)
    return 0


def run_agent_run_presets_set_default(args: argparse.Namespace, *, storage_provider=None) -> int:
    try:
        result = set_default_agent_run_composition_preset(
            home=args.home,
            storage_provider=storage_provider,
            preset_id=args.preset_id,
            expected_revision=args.expected_revision,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (AgentRunCompositionPresetCommandError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print_agent_run_composition_preset_default_mutation_result(result)
    return 0


def run_agent_run_presets_clear_default(args: argparse.Namespace, *, storage_provider=None) -> int:
    if (args.expected_preset_id is None) != (args.expected_preset_revision is None):
        print("default preset identity must be supplied together.", file=sys.stderr)
        return 1
    try:
        result = clear_default_agent_run_composition_preset(
            home=args.home,
            storage_provider=storage_provider,
            expected_preset_id=args.expected_preset_id,
            expected_preset_revision=args.expected_preset_revision,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (AgentRunCompositionPresetCommandError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print_agent_run_composition_preset_default_mutation_result(result)
    return 0


def agent_run_composition_preset_document_from_args(
    args: argparse.Namespace,
) -> dict[str, str]:
    return {
        "display_name": args.display_name,
        "agent_provider_id": args.agent_provider_id,
        "agent_provider_plugin_id": args.agent_provider_plugin_id,
        "model_provider_id": args.model_provider_id,
        "model_provider_plugin_id": args.model_provider_plugin_id,
        "model_id": args.model_id,
    }


def run_agent_runs_authority_command(
    args: argparse.Namespace,
    *,
    operation: str,
    command,
) -> int:
    try:
        result = command(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            agent_provider_id=args.agent_provider_id,
            model_provider_id=args.model_provider_id,
            model_id=args.model_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=plugin_source_roots_from_args(args),
            actor_id=args.actor_id,
        )
    except AgentRunAuthorityOutcomeUnknown:
        print(f"Agent run authority {operation} outcome is unknown.", file=sys.stderr)
        return 1
    except OSError, RuntimeError, ValueError:
        print(f"Agent run authority {operation} failed.", file=sys.stderr)
        return 1

    print_agent_run_authority_command_result(result)
    return 0


def run_memory_aware_agent_run_invoke(args: argparse.Namespace, *, invoker) -> int:
    try:
        prompt = sys.stdin.read()
        if not prompt:
            raise ValueError
        profile_plan = memory_aware_agent_run_profile_from_args(args)
        request_payload = {
            "schema_version": 1,
            "goal": [{"type": "text", "text": prompt}],
            "metadata": {},
        }
        result = invoker(
            home=args.home,
            request_payload=request_payload,
            profile_plan=profile_plan,
            agent_provider_id=args.agent_provider_id,
            model_provider_id=args.model_provider_id,
            model_id=args.model_id,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except OSError, RuntimeError, TypeError, ValueError:
        print("Memory-aware agent run invocation failed.", file=sys.stderr)
        return 1

    print_agent_run_invocation_result(result)
    return 0 if result.invocation_state == "succeeded" else 1


def run_memory_aware_agent_run_authority_grant(args: argparse.Namespace, *, command) -> int:
    return run_memory_aware_agent_run_authority_command(args, operation="grant", command=command)


def run_memory_aware_agent_run_authority_revoke(args: argparse.Namespace, *, command) -> int:
    return run_memory_aware_agent_run_authority_command(args, operation="revoke", command=command)


def run_memory_aware_agent_run_authority_command(
    args: argparse.Namespace,
    *,
    operation: str,
    command,
) -> int:
    try:
        profile_plan = memory_aware_agent_run_profile_from_args(args)
        result = command(
            home=args.home,
            profile_plan=profile_plan,
            memory_provider_id=args.memory_provider_id,
            agent_provider_id=args.agent_provider_id,
            model_provider_id=args.model_provider_id,
            model_id=args.model_id,
            plugin_source_roots=plugin_source_roots_from_args(args),
            actor_id=args.actor_id,
        )
    except MemoryOperationAuthorityOutcomeUnknown:
        print(f"Memory-aware agent run authority {operation} outcome is unknown.", file=sys.stderr)
        return 1
    except KeyError, OSError, RuntimeError, TypeError, ValueError:
        print(f"Memory-aware agent run authority {operation} failed.", file=sys.stderr)
        return 1

    print_memory_aware_agent_run_authority_result(result)
    return 0


def run_model_provider_options_list(
    args: argparse.Namespace, *, storage_provider=None, native_stats_repository=None
) -> int:
    return model_provider_catalog.run_model_provider_options_list(
        args, storage_provider=storage_provider, native_stats_repository=native_stats_repository
    )


def run_model_provider_account_catalog_list(
    args: argparse.Namespace, *, storage_provider=None, native_stats_repository=None
) -> int:
    return model_provider_catalog.run_model_provider_account_catalog_list(
        args, storage_provider=storage_provider, native_stats_repository=native_stats_repository
    )


def run_model_inference_invoke(args: argparse.Namespace, *, invoker) -> int:
    try:
        result = invoker(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            provider_id=args.provider_id,
            model_id=args.model_id,
            input_text=model_inference_input_text_from_args(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_local_model_inference_result(result)
    return 0 if local_model_inference_cli_succeeded(result) else 1


def run_model_inference_authority_grant(args: argparse.Namespace, *, command) -> int:
    try:
        result = command(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            provider_id=args.provider_id,
            model_id=args.model_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=plugin_source_roots_from_args(args),
            actor_id=args.actor_id,
        )
    except ModelInferenceAuthorityCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_model_inference_authority_command_result(result)
    return 0


def run_model_inference_authority_revoke(args: argparse.Namespace, *, command) -> int:
    try:
        result = command(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            provider_id=args.provider_id,
            model_id=args.model_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=plugin_source_roots_from_args(args),
            actor_id=args.actor_id,
        )
    except ModelInferenceAuthorityCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_model_inference_authority_command_result(result)
    return 0


def run_model_embedding_authority_grant(args: argparse.Namespace, *, command) -> int:
    return run_model_embedding_authority_command(args, operation="grant", command=command)


def run_model_embedding_authority_revoke(args: argparse.Namespace, *, command) -> int:
    return run_model_embedding_authority_command(args, operation="revoke", command=command)


def run_model_embedding_authority_command(
    args: argparse.Namespace,
    *,
    operation: str,
    command,
) -> int:
    try:
        result = command(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            provider_id=args.provider_id,
            model_id=args.model_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=plugin_source_roots_from_args(args),
            actor_id=args.actor_id,
        )
    except ModelEmbeddingAuthorityOutcomeUnknown:
        print(f"Model embedding authority {operation} outcome is unknown.", file=sys.stderr)
        return 1
    except OSError, RuntimeError, TypeError, ValueError:
        print(f"Model embedding authority {operation} failed.", file=sys.stderr)
        return 1

    print_model_embedding_authority_command_result(result)
    return 0


def model_inference_input_text_from_args(args: argparse.Namespace) -> str:
    if args.input_text is not None:
        return args.input_text
    return sys.stdin.read()


def agent_run_request_payload_from_args(args: argparse.Namespace) -> dict[str, object]:
    return {
        "schema_version": 1,
        "goal": [{"type": "text", "text": text} for text in args.goal_text_blocks],
        "metadata": {},
    }


def memory_aware_agent_run_profile_from_args(
    args: argparse.Namespace,
) -> memory_agent_runs.MemoryAwareAgentRunProfilePlan:
    def required(mode: object) -> bool:
        if mode == "required":
            return True
        if mode == "optional":
            return False
        raise ValueError

    recall = tuple(
        memory_agent_runs.AgentRunMemoryRecallSelection(
            provider_id=selection[0],
            memory_scope_id=selection[1],
            required=required(selection[2]),
        )
        for selection in (args.memory_recall_selections or ())
    )
    observe = tuple(
        memory_agent_runs.AgentRunMemoryObserveSelection(
            provider_id=selection[0],
            memory_scope_id=selection[1],
            required=required(selection[2]),
        )
        for selection in (args.memory_observe_selections or ())
    )
    return memory_agent_runs.MemoryAwareAgentRunProfilePlan(recall=recall, observe=observe)


def local_model_inference_cli_succeeded(result: LocalModelInferenceInvocationResult) -> bool:
    return result.invocation_state == "succeeded" and result.trace_state != TRACE_FAILED_STATE
