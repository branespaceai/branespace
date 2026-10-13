from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from contextlib import suppress
from functools import partial
from pathlib import Path

from branespace import __version__
from branespace.app.cli.commands.agentic import (
    agent_sessions,
    agent_tools,
    agents,
    artifacts,
    capabilities,
    computer_executions,
    construction,
    conversation_parsers,
    conversations,
    memory,
)
from branespace.app.cli.commands.agentic.computer_executions import (
    has_malformed_computer_execution_leaf,
    is_computer_execution_cli_argv,
)
from branespace.app.cli.commands.common import (
    administration,
    channels,
    identity,
    managed_contexts,
    managed_service,
    oauth_authorizations,
    oauth_clients,
    onboarding,
    plugin_registries,
    spatial,
    web_shell,
)
from branespace.app.cli.main import backups, inspection, node, plugin_commands
from branespace.app.cli.main.storage import conversation_storage
from branespace.app.cli.sequential import function_tool_presets, sequential_agent_runs
from branespace.app.runtime.inspection.environment import tls_trust_store_status
from branespace.app.runtime.storage.selection import SelectedCoreStorage, select_core_storage
from branespace.app.server.application.main import run_server
from branespace.app.services.agents.conversations.turns.context_model_turns import (
    run_context_bound_conversation_model_turn,
)
from branespace.app.services.agents.conversations.turns.model_turns import (
    run_conversation_model_turn,
)
from branespace.app.services.agents.runs.core.authority_commands import (
    grant_agent_run_authority,
    revoke_agent_run_authority,
)
from branespace.app.services.agents.runs.memory_aware import foreground as memory_authority
from branespace.app.services.agents.runs.memory_aware.foreground import (
    invoke_memory_aware_agent_run_in_foreground_from_local_operator,
)
from branespace.app.services.agents.sequential_presets.function_tools import (
    FunctionToolPresetService,
)
from branespace.app.services.governance.authorizations.lifecycle.composition import (
    LocalOAuthCommandService,
)
from branespace.app.services.governance.capabilities.invocation_traces import (
    invoke_capability_provider_with_trace,
    list_capability_invocation_traces,
)
from branespace.app.services.governance.connections.lifecycle.composition import (
    ConnectionCommandService,
)
from branespace.app.services.governance.identity.managed import (
    inspect_local_managed_identity,
    run_local_managed_identity_command,
)
from branespace.app.services.governance.secrets.composition import compose_local_secret_commands
from branespace.app.services.models.embedding.authority_commands import (
    grant_model_embedding_authority,
    revoke_model_embedding_authority,
)
from branespace.app.services.models.inference import invoke_local_model_inference
from branespace.app.services.models.inference.authority_commands import (
    grant_model_inference_authority,
    revoke_model_inference_authority,
)
from branespace.app.services.onboarding import apply_onboarding, prepare_onboarding_provider
from branespace.app.services.onboarding.storage import (
    OnboardingStorage,
    onboarding_storage_from_selection,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


def register_backup_parsers(
    subcommands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    backups.register_backup_parsers(
        subcommands,
        add_home_argument=add_home_argument,
        run_backup_create=run_backup_create,
        run_backup_verify=run_backup_verify,
        run_backup_restore=run_backup_restore,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="branespace",
        description="Branespace local-first semantic operating substrate.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    subcommands = parser.add_subparsers(dest="command", required=True)

    node.register_node_parsers(
        subcommands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
        run_init=run_init,
        run_dev=run_dev,
        run_doctor=run_doctor,
        run_serve=run_serve,
    )

    register_backup_parsers(subcommands)
    identity.register_identity_parsers(subcommands, add_home_argument=add_home_argument)
    managed_contexts.register_managed_context_parsers(
        subcommands, add_home_argument=add_home_argument
    )
    managed_service.register_managed_service_parsers(
        subcommands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
    )

    channels.register_channel_parsers(
        subcommands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
    )

    agent_tools.register_agent_tool_parsers(
        subcommands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
    )

    artifacts.register_artifact_parsers(
        subcommands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
    )

    agent_sessions.register_agent_session_parsers(
        subcommands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
    )

    plugin_registries.register_plugin_registry_parsers(
        subcommands,
        add_home_argument=add_home_argument,
    )

    onboarding.register_onboarding_parsers(
        subcommands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
    )

    spatial.register_spatial_parsers(
        subcommands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
    )

    web_shell.register_web_shell_parsers(
        subcommands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
    )

    administration.register_admin_parsers(
        subcommands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
        run_plugins_list=administration.run_plugins_list,
        run_plugins_preflight=administration.run_plugins_preflight,
        run_plugins_activate=administration.run_plugins_activate,
        run_plugins_install=administration.run_plugins_install,
        run_plugins_enable=administration.run_plugins_enable,
        run_plugins_disable=administration.run_plugins_disable,
        run_plugin_settings_list=administration.run_plugin_settings_list,
        run_plugin_settings_read=administration.run_plugin_settings_read,
        run_plugin_settings_replace=administration.run_plugin_settings_replace,
        run_plugin_settings_schemas=administration.run_plugin_settings_schemas,
        run_secrets_store=administration.run_secrets_store,
        run_secrets_update=administration.run_secrets_update,
        run_secrets_delete=administration.run_secrets_delete,
        run_connections_create=administration.run_connections_create,
        run_connections_onboard=administration.run_connections_onboard,
        run_connections_update=administration.run_connections_update,
        run_connections_disable=administration.run_connections_disable,
        run_connections_delete=administration.run_connections_delete,
        run_connections_default_set=administration.run_connections_default_set,
        run_connections_list=administration.run_connections_list,
        run_connections_inspect=administration.run_connections_inspect,
    )

    capabilities.register_permission_and_capability_parsers(
        subcommands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
        run_permission_grants_list=capabilities.run_permission_grants_list,
        run_permission_grants_audit=capabilities.run_permission_grants_audit,
        run_permission_grants_grant=capabilities.run_permission_grants_grant,
        run_permission_grants_revoke=capabilities.run_permission_grants_revoke,
        run_permission_decisions_inspect=capabilities.run_permission_decisions_inspect,
        run_permission_prompts_inspect_system_gate=(
            capabilities.run_permission_prompts_inspect_system_gate
        ),
        run_permission_prompts_recover_system_gate=(
            capabilities.run_permission_prompts_recover_system_gate
        ),
        run_capability_admissions_inspect=capabilities.run_capability_admissions_inspect,
        run_capability_bindings_inspect=capabilities.run_capability_bindings_inspect,
    )

    construction.register_construction_parsers(
        subcommands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
    )

    conversation_parsers.register_conversation_parsers(
        subcommands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
        run_conversations_list=conversations.run_conversations_list,
        run_conversations_inspect=conversations.run_conversations_inspect,
        run_conversations_message_inspect=conversations.run_conversations_message_inspect,
        run_conversations_provenance_message=conversations.run_conversations_provenance_message,
        run_conversations_provenance_invocation=(
            conversations.run_conversations_provenance_invocation
        ),
        run_conversations_provenance_capability_result_message=(
            conversations.run_conversations_provenance_capability_result_message
        ),
        run_conversations_provenance_capability_invocation=(
            conversations.run_conversations_provenance_capability_invocation
        ),
        run_conversations_causality_model_request=(
            conversations.run_conversations_causality_model_request
        ),
        run_conversations_causality_capability_request=(
            conversations.run_conversations_causality_capability_request
        ),
        run_conversations_turn_step_inspect=conversations.run_conversations_turn_step_inspect,
        run_conversations_main_ensure=conversations.run_conversations_main_ensure,
        run_conversations_main_inspect=conversations.run_conversations_main_inspect,
        run_conversations_main_window=conversations.run_conversations_main_window,
        run_conversations_context_preview=conversations.run_conversations_context_preview,
        run_conversations_create_text_message=conversations.run_conversations_create_text_message,
        run_conversations_append_text_message=conversations.run_conversations_append_text_message,
        run_conversations_append_capability_result_message=(
            conversations.run_conversations_append_capability_result_message
        ),
        run_conversations_record_model_capability_request=(
            conversations.run_conversations_record_model_capability_request
        ),
        run_conversations_model_turn=conversations.run_conversations_model_turn,
        run_conversations_context_model_turn=conversations.run_conversations_context_model_turn,
        run_conversations_window=conversations.run_conversations_window,
    )

    computer_executions.register_computer_execution_parsers(
        subcommands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
    )

    memory.register_memory_parsers(
        subcommands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
        run_memory_revectorize_start=memory.run_memory_revectorize_start,
        run_memory_revectorize_cancel=memory.run_memory_revectorize_cancel,
        run_memory_revectorize_status=memory.run_memory_revectorize_status,
    )

    agents.register_agent_run_parsers(
        subcommands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
        add_agent_run_authority_arguments=add_agent_run_authority_arguments,
        add_memory_aware_agent_run_profile_arguments=add_memory_aware_agent_run_profile_arguments,
        add_memory_aware_agent_run_authority_arguments=(
            add_memory_aware_agent_run_authority_arguments
        ),
        run_agent_runs_invoke=agents.run_agent_runs_invoke,
        run_agent_runs_sequential_invoke=sequential_agent_runs.run_agent_runs_sequential_invoke,
        run_agent_runs_sequential_approve=sequential_agent_runs.run_agent_runs_sequential_approve,
        run_agent_runs_inspect=sequential_agent_runs.run_agent_runs_inspect,
        run_agent_runs_authority_grant=agents.run_agent_runs_authority_grant,
        run_agent_runs_authority_revoke=agents.run_agent_runs_authority_revoke,
        run_memory_aware_agent_run_invoke=agents.run_memory_aware_agent_run_invoke,
        run_memory_aware_agent_run_authority_grant=(
            agents.run_memory_aware_agent_run_authority_grant
        ),
        run_memory_aware_agent_run_authority_revoke=(
            agents.run_memory_aware_agent_run_authority_revoke
        ),
        run_agent_run_presets_list=agents.run_agent_run_presets_list,
        run_agent_run_presets_show=agents.run_agent_run_presets_show,
        run_agent_run_presets_create=agents.run_agent_run_presets_create,
        run_agent_run_presets_replace=agents.run_agent_run_presets_replace,
        run_agent_run_presets_delete=agents.run_agent_run_presets_delete,
        run_agent_run_presets_set_default=agents.run_agent_run_presets_set_default,
        run_agent_run_presets_clear_default=agents.run_agent_run_presets_clear_default,
    )

    agents.register_model_parsers(
        subcommands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
        add_model_embedding_authority_arguments=add_model_embedding_authority_arguments,
        run_model_provider_options_list=agents.run_model_provider_options_list,
        run_model_provider_account_catalog_list=agents.run_model_provider_account_catalog_list,
        run_model_inference_invoke=agents.run_model_inference_invoke,
        run_model_inference_authority_grant=agents.run_model_inference_authority_grant,
        run_model_inference_authority_revoke=agents.run_model_inference_authority_revoke,
        run_model_embedding_authority_grant=agents.run_model_embedding_authority_grant,
        run_model_embedding_authority_revoke=agents.run_model_embedding_authority_revoke,
    )

    capabilities.register_capability_invocation_parsers(
        subcommands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
        run_capability_invocations_preflight=capabilities.run_capability_invocations_preflight,
        run_capability_invocations_invoke=capabilities.run_capability_invocations_invoke,
        run_capability_invocations_traces=capabilities.run_capability_invocations_traces,
    )

    capabilities.register_capability_route_parsers(
        subcommands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
        run_capability_routes_inspect=capabilities.run_capability_routes_inspect,
    )

    return parser


def add_home_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--home",
        type=Path,
        default=None,
        help="Override the Branespace home directory.",
    )


def add_plugin_source_roots_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--plugin-source-root",
        dest="plugin_source_roots",
        action="append",
        type=Path,
        default=None,
        help="Explicit plugin source catalog root to inspect. May be repeated.",
    )


def add_agent_run_authority_arguments(parser: argparse.ArgumentParser) -> None:
    add_home_argument(parser)
    add_plugin_source_roots_argument(parser)
    parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id whose exact agent-run authority should change.",
    )
    parser.add_argument(
        "--agent-provider-id",
        required=True,
        help="Exact active agent provider id in the authority scope.",
    )
    parser.add_argument(
        "--model-provider-id",
        required=True,
        help="Exact active leaf model provider id in the authority scope.",
    )
    parser.add_argument(
        "--model-id",
        required=True,
        help="Exact leaf provider model id in the authority scope.",
    )
    parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who changed authority.",
    )


def add_memory_aware_agent_run_profile_arguments(parser: argparse.ArgumentParser) -> None:
    add_home_argument(parser)
    add_plugin_source_roots_argument(parser)
    parser.add_argument(
        "--agent-provider-id",
        required=True,
        help="Exact active Memory-aware agent provider id to invoke.",
    )
    parser.add_argument(
        "--model-provider-id",
        required=True,
        help="Exact active final model provider id to bind.",
    )
    parser.add_argument(
        "--model-id",
        required=True,
        help="Exact final provider model id to bind.",
    )
    parser.add_argument(
        "--memory-recall",
        dest="memory_recall_selections",
        action="append",
        nargs=3,
        metavar=("PROVIDER_ID", "MEMORY_SCOPE_ID", "MODE"),
        help=(
            "Ordered Recall participant: exact provider, Memory scope, and "
            "required|optional. May be repeated."
        ),
    )
    parser.add_argument(
        "--memory-observe",
        dest="memory_observe_selections",
        action="append",
        nargs=3,
        metavar=("PROVIDER_ID", "MEMORY_SCOPE_ID", "MODE"),
        help=(
            "Ordered Observe participant: exact provider, Memory scope, and "
            "required|optional. May be repeated."
        ),
    )


def add_memory_aware_agent_run_authority_arguments(parser: argparse.ArgumentParser) -> None:
    add_memory_aware_agent_run_profile_arguments(parser)
    parser.add_argument(
        "--memory-role",
        required=True,
        help="Exact target role: recall or observe.",
    )
    parser.add_argument(
        "--memory-provider-id",
        required=True,
        help="Exact selected Memory provider whose one role grant should change.",
    )
    parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who changed authority.",
    )


def add_model_embedding_authority_arguments(parser: argparse.ArgumentParser) -> None:
    add_home_argument(parser)
    add_plugin_source_roots_argument(parser)
    parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id whose exact model embedding authority should change.",
    )
    parser.add_argument(
        "--provider-id",
        required=True,
        help="Exact active model embedding provider id.",
    )
    parser.add_argument(
        "--model-id",
        required=True,
        help="Exact embedding model id.",
    )
    parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who changed authority.",
    )


def is_secret_bearing_command_argv(argv: Sequence[str]) -> bool:
    if len(argv) < 2:
        return False
    command, subcommand = argv[0], argv[1]
    return (
        (command == "secrets" and subcommand in {"store", "update", "delete"})
        or (command == "connections" and subcommand == "onboard")
        or (command == "onboarding" and subcommand in {"apply", "prepare-provider"})
    )


def is_model_inference_authority_command_argv(argv: Sequence[str]) -> bool:
    if len(argv) < 2:
        return False
    command, group = argv[0], argv[1]
    return command == "model-inference" and group == "authority"


def is_model_embedding_authority_command_argv(argv: Sequence[str]) -> bool:
    if len(argv) < 2:
        return False
    command, group = argv[0], argv[1]
    return command == "model-embedding" and group == "authority"


def is_model_embedding_preset_command_argv(argv: Sequence[str]) -> bool:
    if len(argv) < 2:
        return False
    command, group = argv[0], argv[1]
    return command == "model-embedding" and group == "presets"


def is_plugin_registry_command_argv(argv: Sequence[str]) -> bool:
    return bool(argv) and argv[0] == "plugin-registries"


def is_agent_runs_command_argv(argv: Sequence[str]) -> bool:
    return bool(argv) and argv[0] == "agent-runs"


def is_memory_command_argv(argv: Sequence[str]) -> bool:
    return bool(argv) and argv[0] == "memory"


def is_conversation_command_argv(argv: Sequence[str]) -> bool:
    return bool(argv) and argv[0] == "conversations"


def is_plugin_settings_replace_command_argv(argv: Sequence[str]) -> bool:
    return len(argv) >= 2 and argv[0] == "plugin-settings" and argv[1] == "replace"


def has_malformed_model_inference_authority_leaf(argv: Sequence[str]) -> bool:
    if not is_model_inference_authority_command_argv(argv) or len(argv) < 3:
        return False
    return argv[2] not in {"grant", "revoke", "-h", "--help"}


def has_malformed_model_embedding_authority_leaf(argv: Sequence[str]) -> bool:
    if not is_model_embedding_authority_command_argv(argv) or len(argv) < 3:
        return False
    return argv[2] not in {"grant", "revoke", "-h", "--help"}


def has_malformed_model_embedding_preset_leaf(argv: Sequence[str]) -> bool:
    if not is_model_embedding_preset_command_argv(argv) or len(argv) < 3:
        return False
    return argv[2] not in {
        "list",
        "show",
        "create",
        "replace",
        "delete",
        "set-default",
        "clear-default",
        "-h",
        "--help",
    }


def has_malformed_plugin_registry_leaf(argv: Sequence[str]) -> bool:
    if not is_plugin_registry_command_argv(argv) or len(argv) < 2:
        return False
    return argv[1] not in {
        "list",
        "inspect",
        "probe",
        "add",
        "replace",
        "delete",
        "catalog",
        "acquisition-probe",
        "trust",
        "install",
        "reconcile-install",
        "-h",
        "--help",
    }


def has_malformed_agent_runs_leaf(argv: Sequence[str]) -> bool:
    if not is_agent_runs_command_argv(argv) or len(argv) < 2:
        return False
    if argv[1] not in {
        "invoke",
        "sequential-invoke",
        "sequential-approve",
        "inspect",
        "authority",
        "memory-aware-invoke",
        "memory-authority",
        "presets",
        "sequential-presets",
        "function-tool-presets",
        "function-tool-inspect",
        "-h",
        "--help",
    }:
        return True
    if argv[1] == "function-tool-presets":
        return len(argv) >= 3 and argv[2] not in {"list", "show", "delete", "-h", "--help"}
    if argv[1] in {"presets", "sequential-presets"}:
        if len(argv) < 3:
            return False
        if argv[1] == "presets" and argv[2] in {"create", "replace"}:
            return False
        return argv[2] not in {
            "list",
            "show",
            "delete",
            "set-default",
            "clear-default",
            "-h",
            "--help",
        }
    if argv[1] not in {"authority", "memory-authority"} or len(argv) < 3:
        return False
    return argv[2] not in {"grant", "revoke", "-h", "--help"}


def has_malformed_memory_leaf(argv: Sequence[str]) -> bool:
    if not is_memory_command_argv(argv) or len(argv) < 2:
        return False
    if argv[1] not in {"revectorize", "-h", "--help"}:
        return True
    if argv[1] != "revectorize" or len(argv) < 3:
        return False
    return argv[2] not in {"start", "cancel", "status", "-h", "--help"}


def is_agent_session_command_argv(argv: Sequence[str]) -> bool:
    return bool(argv) and argv[0] == "agent-sessions"


def has_malformed_agent_session_leaf(argv: Sequence[str]) -> bool:
    if not is_agent_session_command_argv(argv) or len(argv) < 2:
        return False
    return argv[1] not in {
        "list",
        "create",
        "show",
        "turn",
        "tool-receipts",
        "submit",
        "run-tools",
        "rename",
        "archive",
        "restore",
        "cancel",
        "watch",
        "-h",
        "--help",
    }


def has_malformed_conversation_leaf(argv: Sequence[str]) -> bool:
    if not is_conversation_command_argv(argv) or len(argv) < 2:
        return False
    if argv[1] not in {
        "list",
        "inspect",
        "messages",
        "provenance",
        "causality",
        "turn-step",
        "main",
        "context",
        "create-text-message",
        "append-text-message",
        "append-capability-result-message",
        "record-model-capability-request",
        "model-turn",
        "context-model-turn",
        "window",
        "-h",
        "--help",
    }:
        return True
    if (
        argv[1]
        not in {
            "messages",
            "provenance",
            "causality",
            "turn-step",
            "main",
            "context",
        }
        or len(argv) < 3
    ):
        return False
    if argv[1] == "messages":
        return argv[2] not in {"inspect", "-h", "--help"}
    if argv[1] == "provenance":
        return argv[2] not in {
            "capability-invocation",
            "capability-result-message",
            "invocation",
            "message",
            "-h",
            "--help",
        }
    if argv[1] == "causality":
        return argv[2] not in {"capability-request", "model-request", "-h", "--help"}
    if argv[1] == "turn-step":
        return argv[2] not in {"inspect", "-h", "--help"}
    if argv[1] == "context":
        return argv[2] not in {"preview", "-h", "--help"}
    return argv[2] not in {"ensure", "inspect", "window", "-h", "--help"}


def requires_sanitized_parse_errors(argv: Sequence[str]) -> bool:
    return (
        is_secret_bearing_command_argv(argv)
        or is_computer_execution_cli_argv(argv)
        or is_agent_runs_command_argv(argv)
        or is_agent_session_command_argv(argv)
        or is_memory_command_argv(argv)
        or is_model_inference_authority_command_argv(argv)
        or is_model_embedding_authority_command_argv(argv)
        or is_model_embedding_preset_command_argv(argv)
        or is_plugin_registry_command_argv(argv)
        or is_conversation_command_argv(argv)
        or construction.is_construction_command_argv(argv)
        or is_plugin_settings_replace_command_argv(argv)
    )


def has_inline_secret_stdin_value(argv: Sequence[str]) -> bool:
    secret_stdin_flags = (
        "--secret-value-stdin",
        "--secret-values-json-stdin",
        "--settings-json-stdin",
    )
    for argument in argv:
        option, separator, _ = argument.partition("=")
        if separator and any(flag.startswith(option) for flag in secret_stdin_flags):
            return True
    return False


def raise_sanitized_parse_error() -> None:
    print(
        "branespace: error: unrecognized arguments for sensitive command.",
        file=sys.stderr,
    )
    raise SystemExit(2)


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = build_parser()
    if requires_sanitized_parse_errors(argv):
        if has_malformed_computer_execution_leaf(argv):
            raise_sanitized_parse_error()
        if has_malformed_agent_runs_leaf(argv):
            raise_sanitized_parse_error()
        if has_malformed_agent_session_leaf(argv):
            raise_sanitized_parse_error()
        if has_malformed_memory_leaf(argv):
            raise_sanitized_parse_error()
        if has_malformed_model_inference_authority_leaf(argv):
            raise_sanitized_parse_error()
        if has_malformed_model_embedding_authority_leaf(argv):
            raise_sanitized_parse_error()
        if has_malformed_model_embedding_preset_leaf(argv):
            raise_sanitized_parse_error()
        if has_malformed_plugin_registry_leaf(argv):
            raise_sanitized_parse_error()
        if has_malformed_conversation_leaf(argv):
            raise_sanitized_parse_error()
        if construction.has_malformed_construction_leaf(argv):
            raise_sanitized_parse_error()
        if has_inline_secret_stdin_value(argv):
            raise_sanitized_parse_error()
        args, unknown = parser.parse_known_args(argv)
        if unknown:
            raise_sanitized_parse_error()
        return args
    return parser.parse_args(argv)


run_init = node.run_init
run_dev = node.run_dev
validate_existing_database_before_serve = node.validate_existing_database_before_serve
warn_pending_plugin_release_replacements = node.warn_pending_plugin_release_replacements
plugin_release_replacement_command = node.plugin_release_replacement_command

run_backup_create = backups.run_backup_create
run_backup_verify = backups.run_backup_verify
run_backup_restore = backups.run_backup_restore


def run_doctor(args: argparse.Namespace) -> int:
    return node.run_doctor(
        args,
        tls_trust_store_status_reader=tls_trust_store_status,
    )


def run_serve(args: argparse.Namespace) -> int:
    return node.run_serve(args, server_runner=run_server)


def main(argv: Sequence[str] | None = None) -> int:
    resolved_argv = tuple(sys.argv[1:] if argv is None else argv)
    args = parse_args(resolved_argv)
    try:
        if getattr(args, "oauth_action", None) == "recover-tool-use":
            from branespace.bootstrap.home.paths import resolve_home
            from branespace.bootstrap.storage.runtime import personal_storage_runtime

            selected_home = resolve_home(args.home)
            with personal_storage_runtime(selected_home, require_existing=True):
                selected_storage = select_core_storage(selected_home)
            # Recovery later requires exclusive custody; release startup custody first.
            return _dispatch(args, selected_storage=selected_storage)
        if (
            hasattr(args, "home")
            and args.command
            not in {"storage-maintain", "storage-provider", "managed-service", "backup"}
            and not node.owns_native_runtime_admission(args)
        ):
            from branespace.bootstrap.home.paths import resolve_home
            from branespace.bootstrap.storage.runtime import personal_storage_runtime

            selected_home = resolve_home(args.home)
            if selected_home.exists():
                with personal_storage_runtime(selected_home):
                    selected_storage = (
                        None
                        if args.command in {"init", "dev", "doctor"}
                        else select_core_storage(selected_home)
                    )
                    return _dispatch(args, selected_storage=selected_storage)
        return _dispatch(args, selected_storage=None)
    except CoreStorageUnavailable as exc:
        print(f"Branespace storage recovery required: {exc}", file=sys.stderr)
        return 1


def _dispatch(args: argparse.Namespace, *, selected_storage: SelectedCoreStorage | None) -> int:
    from . import conversation_commands

    if args.func in conversation_commands.COMMANDS:
        return conversation_commands.dispatch(args, selected_storage=selected_storage)
    if args.func in plugin_commands.COMMANDS:
        return plugin_commands.dispatch(args, selected_storage=selected_storage)
    if args.func is identity.run_identity:
        provider = conversation_storage(selected_storage)
        return args.func(
            args,
            command=partial(run_local_managed_identity_command, provider=provider),
            inspector=partial(inspect_local_managed_identity, provider=provider),
        )
    if args.func is function_tool_presets.run:
        service = FunctionToolPresetService(
            home=args.home, storage_provider=conversation_storage(selected_storage)
        )
        return args.func(args, service=service)
    if args.func in inspection.COMMANDS:
        provider = conversation_storage(selected_storage)
        return args.func(
            args, inspector=partial(inspection.COMMANDS[args.func], storage_provider=provider)
        )
    if args.func in (
        administration.run_secrets_store,
        administration.run_secrets_update,
        administration.run_secrets_delete,
        administration.run_connections_onboard,
    ):
        if selected_storage is None:
            raise CoreStorageUnavailable("Core storage binding has not been initialized.")
        return args.func(
            args,
            secrets=compose_local_secret_commands(
                storage_provider=selected_storage.conversation_storage(),
            ),
        )
    if args.func in (
        administration.run_connections_create,
        administration.run_connections_update,
        administration.run_connections_disable,
        administration.run_connections_delete,
        administration.run_connections_default_set,
        administration.run_connections_list,
        administration.run_connections_inspect,
    ):
        if selected_storage is None:
            raise CoreStorageUnavailable("Core storage binding has not been initialized.")
        return args.func(
            args,
            connections=ConnectionCommandService(
                storage_provider=selected_storage.conversation_storage(),
            ),
        )
    if args.func in (
        oauth_clients.run_show,
        oauth_clients.run_register,
        oauth_clients.run_selection_show,
        oauth_clients.run_select,
        oauth_authorizations.run_show,
        oauth_authorizations.run_disconnect,
        oauth_authorizations.run_with_runtime,
        oauth_authorizations.run_recover_tool_use,
    ):
        if selected_storage is None:
            raise CoreStorageUnavailable("Core storage binding has not been initialized.")
        return args.func(
            args,
            oauth=LocalOAuthCommandService(
                storage_provider=selected_storage.conversation_storage(),
            ),
        )
    authority_commands = {
        agents.run_agent_runs_authority_grant: grant_agent_run_authority,
        agents.run_agent_runs_authority_revoke: revoke_agent_run_authority,
        agents.run_model_embedding_authority_grant: grant_model_embedding_authority,
        agents.run_model_embedding_authority_revoke: revoke_model_embedding_authority,
        agents.run_model_inference_authority_grant: grant_model_inference_authority,
        agents.run_model_inference_authority_revoke: revoke_model_inference_authority,
        agents.run_memory_aware_agent_run_authority_grant: {
            "recall": memory_authority.grant_memory_aware_agent_run_recall_authority_in_foreground,
            "observe": memory_authority.grant_memory_aware_agent_run_observe_authority_in_foreground,
        },
        agents.run_memory_aware_agent_run_authority_revoke: {
            "recall": memory_authority.revoke_memory_aware_agent_run_recall_authority_in_foreground,
            "observe": memory_authority.revoke_memory_aware_agent_run_observe_authority_in_foreground,
        },
    }
    if args.func in authority_commands:
        provider = conversation_storage(selected_storage)
        command = authority_commands[args.func]
        if isinstance(command, dict):
            command = command[args.memory_role]
        return args.func(args, command=partial(command, storage_provider=provider))
    onboarding_commands = {
        onboarding.run_onboarding_apply: apply_onboarding,
        onboarding.run_onboarding_prepare_provider: prepare_onboarding_provider,
    }
    if args.func in onboarding_commands:
        storage = (
            OnboardingStorage(conversation_storage(None))
            if selected_storage is None
            else onboarding_storage_from_selection(selected_storage)
        )
        return args.func(
            args, command=partial(onboarding_commands[args.func], storage_context=storage)
        )
    invocation_commands = {
        agents.run_memory_aware_agent_run_invoke: invoke_memory_aware_agent_run_in_foreground_from_local_operator,
        capabilities.run_capability_invocations_invoke: invoke_capability_provider_with_trace,
        agents.run_model_inference_invoke: invoke_local_model_inference,
        conversations.run_conversations_model_turn: run_conversation_model_turn,
        conversations.run_conversations_context_model_turn: run_context_bound_conversation_model_turn,
    }
    if args.func in invocation_commands:
        provider = conversation_storage(selected_storage)
        statistics = None
        if selected_storage is not None:
            with suppress(Exception):
                statistics = selected_storage.native_statistics_repository()
        return args.func(
            args,
            invoker=partial(
                invocation_commands[args.func],
                storage_provider=provider,
                native_stats_repository=statistics,
            ),
        )
    if args.func is capabilities.run_capability_invocations_traces:
        if selected_storage is None:
            raise CoreStorageUnavailable("Core storage binding has not been initialized.")
        return args.func(
            args,
            trace_reader=partial(
                list_capability_invocation_traces,
                storage_provider=selected_storage.conversation_storage(),
            ),
        )
    return args.func(args)
