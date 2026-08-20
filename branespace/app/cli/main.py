from __future__ import annotations

import argparse
import platform
import sys
from collections.abc import Sequence
from pathlib import Path

from branespace import __version__
from branespace.app.cli import (
    administration,
    agents,
    capabilities,
    computer_executions,
    conversation_parsers,
    conversations,
    memory,
    sequential_agent_runs,
)
from branespace.app.cli.administration import plugin_source_roots_from_args
from branespace.app.cli.computer_executions import (
    has_malformed_computer_execution_leaf,
    is_computer_execution_cli_argv,
)
from branespace.app.runtime.environment import (
    REQUIRED_PYTHON_SERIES,
    is_virtual_environment,
    python_target_status,
    tls_trust_store_status,
)
from branespace.app.runtime.status import local_kernel_status
from branespace.app.server.application.main import (
    DEFAULT_SERVER_HOST,
    DEFAULT_SERVER_PORT,
    SHELL_AUTHORITY_HANDOFF_CODE_ERROR,
    SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR,
    ServerDependencyError,
    ShellAuthorityHandoffCodeError,
    ShellAuthorityHandoffLaunchUrlError,
    run_server,
)
from branespace.app.services.backups.commands import (
    create_node_snapshot,
    restore_node_snapshot,
)
from branespace.app.services.backups.dtos import NodeSnapshotError
from branespace.app.services.backups.queries import verify_node_snapshot
from branespace.bootstrap.home.paths import (
    BRANESPACE_HOME_DIRS,
    ensure_home,
    expected_directories,
    resolve_home,
)
from branespace.data_layer.sqlite.database.manager import (
    MIGRATION_TABLE,
    database_path,
    initialize_database_with_result,
)


def register_backup_parsers(
    subcommands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    backup_parser = subcommands.add_parser(
        "backup",
        help="Create, verify, or restore a stopped-node local snapshot.",
    )
    backup_subcommands = backup_parser.add_subparsers(dest="backup_command", required=True)

    create_parser = backup_subcommands.add_parser(
        "create",
        help="Create a private snapshot after every node process is stopped.",
    )
    add_home_argument(create_parser)
    create_parser.add_argument(
        "--destination",
        type=Path,
        required=True,
        help="Absent output directory to publish atomically.",
    )
    create_parser.add_argument(
        "--confirm-stopped",
        action="store_true",
        required=True,
        help=(
            "Confirm that every Branespace node process using this home is stopped. "
            "Idle processes cannot always be detected mechanically."
        ),
    )
    create_parser.add_argument(
        "--compatibility-lock",
        type=Path,
        default=None,
        help="Optional exact release compatibility lock to bind by SHA-256.",
    )
    create_parser.set_defaults(func=run_backup_create)

    verify_parser = backup_subcommands.add_parser(
        "verify",
        help="Verify a snapshot manifest, inventory, databases, and objects.",
    )
    verify_parser.add_argument(
        "--snapshot",
        type=Path,
        required=True,
        help="Snapshot directory to verify without modifying it.",
    )
    verify_parser.set_defaults(func=run_backup_verify)

    restore_parser = backup_subcommands.add_parser(
        "restore",
        help="Restore a verified snapshot into an absent home.",
    )
    restore_parser.add_argument(
        "--snapshot",
        type=Path,
        required=True,
        help="Snapshot directory to verify and restore.",
    )
    add_home_argument(restore_parser)
    restore_parser.set_defaults(func=run_backup_restore)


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

    init_parser = subcommands.add_parser(
        "init",
        help="Create the local Branespace home directory scaffold.",
    )
    add_home_argument(init_parser)
    init_parser.set_defaults(func=run_init)

    dev_parser = subcommands.add_parser(
        "dev",
        help="Prepare for the local development server.",
    )
    add_home_argument(dev_parser)
    add_plugin_source_roots_argument(dev_parser)
    dev_parser.set_defaults(func=run_dev)

    doctor_parser = subcommands.add_parser(
        "doctor",
        help="Report local Branespace environment status.",
    )
    add_home_argument(doctor_parser)
    add_plugin_source_roots_argument(doctor_parser)
    doctor_parser.set_defaults(func=run_doctor)

    serve_parser = subcommands.add_parser(
        "serve",
        help="Run the local Branespace HTTP status surface.",
    )
    add_home_argument(serve_parser)
    add_plugin_source_roots_argument(serve_parser)
    serve_parser.add_argument(
        "--host",
        default=DEFAULT_SERVER_HOST,
        help="HTTP bind host. Defaults to loopback only.",
    )
    serve_parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_SERVER_PORT,
        help="HTTP bind port.",
    )
    serve_parser.add_argument(
        "--shell-url",
        default=None,
        help=(
            "Print a trusted Web Shell launch URL containing a one-time "
            "handoff code. The authority token is never printed."
        ),
    )
    serve_parser.set_defaults(func=run_serve)

    register_backup_parsers(subcommands)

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
        run_conversations_create_text_message=(conversations.run_conversations_create_text_message),
        run_conversations_append_text_message=(conversations.run_conversations_append_text_message),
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
        add_memory_aware_agent_run_profile_arguments=(add_memory_aware_agent_run_profile_arguments),
        add_memory_aware_agent_run_authority_arguments=(
            add_memory_aware_agent_run_authority_arguments
        ),
        run_agent_runs_invoke=agents.run_agent_runs_invoke,
        run_agent_runs_sequential_invoke=(sequential_agent_runs.run_agent_runs_sequential_invoke),
        run_agent_runs_sequential_approve=(sequential_agent_runs.run_agent_runs_sequential_approve),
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
        run_capability_invocations_preflight=(capabilities.run_capability_invocations_preflight),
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
    return (command == "secrets" and subcommand in {"store", "update", "delete"}) or (
        command == "connections" and subcommand == "onboard"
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
        "-h",
        "--help",
    }:
        return True
    if argv[1] == "presets":
        if len(argv) < 3:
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
        or is_memory_command_argv(argv)
        or is_model_inference_authority_command_argv(argv)
        or is_model_embedding_authority_command_argv(argv)
        or is_conversation_command_argv(argv)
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
        if has_malformed_memory_leaf(argv):
            raise_sanitized_parse_error()
        if has_malformed_model_inference_authority_leaf(argv):
            raise_sanitized_parse_error()
        if has_malformed_model_embedding_authority_leaf(argv):
            raise_sanitized_parse_error()
        if has_malformed_conversation_leaf(argv):
            raise_sanitized_parse_error()
        if has_inline_secret_stdin_value(argv):
            raise_sanitized_parse_error()
        args, unknown = parser.parse_known_args(argv)
        if unknown:
            raise_sanitized_parse_error()
        return args
    return parser.parse_args(argv)


def run_init(args: argparse.Namespace) -> int:
    app_home = resolve_home(args.home)
    already_initialized = app_home.exists()
    ensure_home(app_home)
    database = initialize_database_with_result(app_home)

    state = "already initialized" if already_initialized else "initialized"
    print(f"Branespace home {state} at {app_home}")
    print("Expected directories:")
    for relative_dir in BRANESPACE_HOME_DIRS:
        print(f"  - {relative_dir}")
    print(f"SQLite database initialized at {database.path}")
    print(f"Migration table: {MIGRATION_TABLE}")
    print(f"Applied migrations: {database.applied_count}")
    return 0


def run_dev(args: argparse.Namespace) -> int:
    app_home = resolve_home(args.home)
    ensure_home(app_home)
    database = initialize_database_with_result(app_home)
    status = local_kernel_status(
        app_home,
        plugin_source_roots=plugin_source_roots_from_args(args),
    )
    status_label = "healthy" if status.healthy else "unhealthy"

    print(f"Branespace development home ready at {app_home}")
    print(f"SQLite database: {database.path}")
    print(f"Applied migrations this run: {database.applied_count}")
    print(f"Kernel status: {status_label}")
    for check in status.checks:
        print(f"  - {check.name}: {check.state.value} ({check.detail})")
    print("No HTTP server started by this command.")
    print(f"Run local HTTP status surface: branespace serve --home {app_home}")
    return 0 if status.healthy else 1


def run_doctor(args: argparse.Namespace) -> int:
    app_home = resolve_home(args.home)
    print(f"Branespace version: {__version__}")
    print(f"Python version: {platform.python_version()}")
    print(f"Required Python: {REQUIRED_PYTHON_SERIES}")
    print(f"Python target: {python_target_status()}")
    venv_state = "active" if is_virtual_environment() else "inactive"
    print(f"Virtual environment: {venv_state}")
    print(f"Python TLS trust store: {tls_trust_store_status()}")
    print(f"Branespace home: {app_home}")

    if not app_home.exists():
        print("Status: not initialized (run `branespace init`).")
        return 0

    missing_dirs = [
        relative_dir
        for relative_dir, directory in zip(
            BRANESPACE_HOME_DIRS,
            expected_directories(app_home),
            strict=True,
        )
        if not directory.is_dir()
    ]
    if missing_dirs:
        print("Status: incomplete initialization.")
        print("Missing directories:")
        for relative_dir in missing_dirs:
            print(f"  - {relative_dir}")
    else:
        print("Status: initialized.")

    db_path = database_path(app_home)
    database_state = "present" if db_path.exists() else "not created yet"
    print(f"SQLite database: {database_state}")
    status = local_kernel_status(
        app_home,
        plugin_source_roots=plugin_source_roots_from_args(args),
    )
    status_label = "healthy" if status.healthy else "unhealthy"
    print(f"Kernel status: {status_label}")
    for check in status.checks:
        print(f"  - {check.name}: {check.state.value} ({check.detail})")
    return 0


def run_serve(args: argparse.Namespace) -> int:
    app_home = resolve_home(args.home)
    print(f"Starting Branespace HTTP server at http://{args.host}:{args.port}")
    print(f"Branespace home: {app_home}")
    try:
        return run_server(
            app_home=app_home,
            host=args.host,
            port=args.port,
            plugin_source_roots=plugin_source_roots_from_args(args),
            shell_launch_url=args.shell_url,
        )
    except ServerDependencyError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except ShellAuthorityHandoffLaunchUrlError:
        print(SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR, file=sys.stderr)
        return 1
    except ShellAuthorityHandoffCodeError:
        print(SHELL_AUTHORITY_HANDOFF_CODE_ERROR, file=sys.stderr)
        return 1


def run_backup_create(args: argparse.Namespace) -> int:
    try:
        result = create_node_snapshot(
            app_home=resolve_home(args.home),
            destination=args.destination,
            node_is_stopped=args.confirm_stopped,
            compatibility_lock_path=args.compatibility_lock,
        )
    except NodeSnapshotError as exc:
        print(f"Stopped-node snapshot creation failed: {exc}", file=sys.stderr)
        return 1
    print(f"Stopped-node snapshot created at {result.snapshot_path}")
    print(f"Files: {result.file_count}")
    print(f"SQLite databases: {result.database_count}")
    print(f"Payload bytes: {result.total_bytes}")
    print("Excluded content: logs, runs, secrets")
    print("Reprovision separately: plugin sources and Keychain/environment secret values")
    return 0


def run_backup_verify(args: argparse.Namespace) -> int:
    try:
        inspection = verify_node_snapshot(args.snapshot)
    except NodeSnapshotError as exc:
        print(f"Stopped-node snapshot verification failed: {exc}", file=sys.stderr)
        return 1
    print(f"Stopped-node snapshot verified at {inspection.snapshot_path}")
    print("Format: branespace.offline_node_snapshot.v1")
    print(f"Core version: {inspection.core_version}")
    print(f"Files: {len(inspection.files)}")
    print(f"SQLite databases: {len(inspection.databases)}")
    print(f"Payload bytes: {inspection.total_bytes}")
    return 0


def run_backup_restore(args: argparse.Namespace) -> int:
    try:
        result = restore_node_snapshot(
            snapshot_path=args.snapshot,
            app_home=resolve_home(args.home),
        )
    except NodeSnapshotError as exc:
        print(f"Stopped-node snapshot restore failed: {exc}", file=sys.stderr)
        return 1
    print(f"Stopped-node snapshot restored at {result.home_path}")
    print(f"Files: {result.file_count}")
    print(f"SQLite databases: {result.database_count}")
    print(f"Payload bytes: {result.total_bytes}")
    print("Reprovision plugin sources and Keychain/environment secret values before startup")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    resolved_argv = tuple(sys.argv[1:] if argv is None else argv)
    args = parse_args(resolved_argv)
    return args.func(args)
