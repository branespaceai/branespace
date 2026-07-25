from __future__ import annotations

import argparse
import json
import platform
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from branespace import __version__
from branespace.app.cli.computer_executions import (
    has_malformed_computer_execution_leaf,
    is_computer_execution_cli_argv,
    register_computer_execution_parsers,
)
from branespace.app.runtime.environment import (
    REQUIRED_PYTHON_SERIES,
    is_virtual_environment,
    python_target_status,
    tls_trust_store_status,
)
from branespace.app.runtime.status import local_kernel_status
from branespace.app.server.main import (
    DEFAULT_SERVER_HOST,
    DEFAULT_SERVER_PORT,
    SHELL_AUTHORITY_HANDOFF_CODE_ERROR,
    SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR,
    ServerDependencyError,
    ShellAuthorityHandoffCodeError,
    ShellAuthorityHandoffLaunchUrlError,
    run_server,
)
from branespace.app.services.agent_runs import (
    AgentRunAuthorityCommandResult,
    AgentRunInspectionResult,
    AgentRunInvocationResult,
    AgentRunMemoryObserveSelection,
    AgentRunMemoryRecallSelection,
    MemoryAwareAgentRunInvocationResult,
    MemoryAwareAgentRunProfilePlan,
    grant_agent_run_authority,
    grant_memory_aware_agent_run_observe_authority_in_foreground,
    grant_memory_aware_agent_run_recall_authority_in_foreground,
    inspect_agent_run,
    invoke_agent_run,
    invoke_agent_run_from_local_operator,
    invoke_memory_aware_agent_run_in_foreground_from_local_operator,
    revoke_agent_run_authority,
    revoke_memory_aware_agent_run_observe_authority_in_foreground,
    revoke_memory_aware_agent_run_recall_authority_in_foreground,
)
from branespace.app.services.capability_admissions import (
    CapabilityAdmissionInspectionResult,
    inspect_capability_admission,
)
from branespace.app.services.capability_bindings import (
    CapabilityBindingInspectionResult,
    inspect_capability_bindings,
)
from branespace.app.services.capability_invocation_preflights import (
    CapabilityInvocationPreflightInspectionResult,
    inspect_capability_invocation_preflight,
)
from branespace.app.services.capability_invocation_traces import (
    TRACE_FAILED_STATE,
    CapabilityInvocationTraceListResult,
    CapabilityProviderTracedInvocationResult,
    invoke_capability_provider_with_trace,
    list_capability_invocation_traces,
)
from branespace.app.services.capability_invocations import CapabilityProviderInvocationResult
from branespace.app.services.capability_routes import (
    CapabilityRouteInspectionResult,
    inspect_capability_route,
)
from branespace.app.services.connections import (
    ConnectionCommandError,
    ConnectionCommandResult,
    ConnectionDefaultResult,
    ConnectionInspectResult,
    ConnectionListResult,
    ConnectionOnboardingResult,
    ConnectionQueryError,
    ConnectionRecordResult,
    create_connection,
    delete_connection,
    disable_connection,
    get_connection,
    list_connections,
    onboard_connection,
    set_global_default_connection,
    update_connection,
)
from branespace.app.services.conversations import (
    DEFAULT_CONTEXT_MESSAGE_LIMIT,
    DEFAULT_CONTEXT_TEXT_CHARACTER_BUDGET,
    MAX_CONTEXT_MESSAGE_LIMIT,
    MAX_CONTEXT_TEXT_CHARACTER_BUDGET,
    CapabilityInvocationMessageLinksInspectResult,
    CapabilityInvocationModelRequestLinksInspectResult,
    CapabilityInvocationTraceInspectResult,
    CapabilityResultMessageAppendResult,
    ContextBoundConversationModelTurnResult,
    ContextPreviewResult,
    ConversationCommandError,
    ConversationInspectResult,
    ConversationListResult,
    ConversationMessageWindowResult,
    ConversationModelTurnResult,
    ConversationWindowMessageResult,
    LocalMainConversationResult,
    LocalMainConversationWindowResult,
    MessageCapabilityResultProvenanceInspectResult,
    MessageCapabilityResultProvenanceRelationResult,
    MessageInspectResult,
    MessageModelProvenanceInspectResult,
    MessageModelProvenanceRelationResult,
    ModelCapabilityRequestCausalityRecordResult,
    ModelCapabilityRequestCausalityRelationResult,
    ModelInvocationCapabilityRequestLinksInspectResult,
    ModelInvocationMessageLinksInspectResult,
    TerminalModelInvocationEventInspectResult,
    TextMessageAppendResult,
    TextMessageCreationResult,
    TurnStepChainInspectResult,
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
from branespace.app.services.memory_operations import MemoryOperationAuthorityCommandResult
from branespace.app.services.memory_operations.authority_commands import (
    MEMORY_OPERATION_AUTHORITY_GRANT_COMMAND,
    MEMORY_OPERATION_AUTHORITY_REVOKE_COMMAND,
)
from branespace.app.services.memory_revectorizations import (
    MemoryRevectorizationCancelResult,
    MemoryRevectorizationStartResult,
    MemoryRevectorizationStatusResult,
    cancel_and_drive_memory_revectorization_from_local_operator,
    get_memory_revectorization_status,
    start_and_drive_memory_revectorization_from_local_operator,
)
from branespace.app.services.model_embedding import (
    ModelEmbeddingAuthorityCommandResult,
    grant_model_embedding_authority,
    revoke_model_embedding_authority,
)
from branespace.app.services.model_inference import (
    LocalModelInferenceInvocationResult,
    ModelInferenceAuthorityCommandError,
    ModelInferenceAuthorityCommandResult,
    grant_model_inference_authority,
    invoke_local_model_inference,
    revoke_model_inference_authority,
)
from branespace.app.services.model_provider_options import (
    MODEL_PROVIDER_OPTIONS_MAX_OPTIONS,
    ModelProviderOptionsResult,
    list_model_provider_options_from_local_operator,
)
from branespace.app.services.permissions import (
    PermissionDecisionInspectionResult,
    PermissionGrantAuditListResult,
    PermissionGrantListResult,
    PermissionGrantResult,
    PermissionPromptabilityInspectionResult,
    PermissionRecoveryCommandError,
    PermissionRecoveryCommandResult,
    inspect_permission_decision,
    inspect_system_permission_gate_promptability,
    list_permission_grant_audit_entries,
    list_permission_grants,
    recover_system_permission_gate_prompt,
)
from branespace.app.services.permissions.commands import (
    PermissionGrantCommandError,
    grant_permission,
    revoke_permission,
)
from branespace.app.services.permissions.dtos import (
    PermissionGrantCommandResult,
    PermissionRevokeCommandResult,
)
from branespace.app.services.plugin_settings import (
    PluginSettingsCommandError,
    PluginSettingsListResult,
    PluginSettingsQueryError,
    PluginSettingsSnapshotResult,
    get_plugin_settings,
    list_plugin_settings,
    replace_plugin_settings,
)
from branespace.app.services.plugin_settings_schemas import (
    PluginSettingsSchemaCatalogResult,
    list_plugin_settings_schemas,
)
from branespace.app.services.plugins import (
    PluginActivationCommandError,
    PluginActivationCommandResult,
    PluginInstallError,
    PluginLifecycleChangeError,
    PluginLifecycleChangeResult,
    PluginListEntry,
    PluginPreflightEntry,
    PluginPreflightResult,
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
    list_plugins,
    preflight_plugins,
)
from branespace.app.services.secrets import (
    SecretCommandError,
    SecretCommandResult,
    delete_secret,
    store_secret,
    update_secret,
)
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
from branespace.kernel.domain.agent_runs import (
    AGENT_RUN_AUTHORITY_GRANT_COMMAND,
    AGENT_RUN_AUTHORITY_REVOKE_COMMAND,
)
from branespace.kernel.domain.capability_binding import CapabilityRoleBindingRequirement
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.json_values import (
    json_object_without_duplicate_keys,
    to_json_compatible,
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

    plugins_parser = subcommands.add_parser(
        "plugins",
        help="Inspect local plugin source and lifecycle state.",
    )
    plugin_subcommands = plugins_parser.add_subparsers(
        dest="plugin_command",
        required=True,
    )
    plugins_list_parser = plugin_subcommands.add_parser(
        "list",
        help="List source-discovered and durable plugin lifecycle state.",
    )
    add_home_argument(plugins_list_parser)
    add_plugin_source_roots_argument(plugins_list_parser)
    plugins_list_parser.set_defaults(func=run_plugins_list)

    plugins_preflight_parser = plugin_subcommands.add_parser(
        "preflight",
        help="Report read-only activation preflight diagnostics for durable plugins.",
    )
    add_home_argument(plugins_preflight_parser)
    add_plugin_source_roots_argument(plugins_preflight_parser)
    plugins_preflight_parser.set_defaults(func=run_plugins_preflight)

    plugins_activate_parser = plugin_subcommands.add_parser(
        "activate",
        help="Record durable activation of an enabled plugin's contracts.",
    )
    plugins_activate_parser.add_argument("plugin_id", help="Canonical plugin id to activate.")
    add_home_argument(plugins_activate_parser)
    add_plugin_source_roots_argument(plugins_activate_parser)
    plugins_activate_parser.set_defaults(func=run_plugins_activate)

    plugins_install_parser = plugin_subcommands.add_parser(
        "install",
        help="Install a source-discovered plugin into durable local lifecycle state.",
    )
    plugins_install_parser.add_argument("plugin_id", help="Canonical plugin id to install.")
    add_home_argument(plugins_install_parser)
    add_plugin_source_roots_argument(plugins_install_parser)
    plugins_install_parser.set_defaults(func=run_plugins_install)

    plugins_enable_parser = plugin_subcommands.add_parser(
        "enable",
        help="Record durable local intent to enable an installed plugin.",
    )
    plugins_enable_parser.add_argument("plugin_id", help="Canonical plugin id to enable.")
    add_home_argument(plugins_enable_parser)
    plugins_enable_parser.set_defaults(func=run_plugins_enable)

    plugins_disable_parser = plugin_subcommands.add_parser(
        "disable",
        help="Record durable local intent to disable an enabled plugin.",
    )
    plugins_disable_parser.add_argument("plugin_id", help="Canonical plugin id to disable.")
    add_home_argument(plugins_disable_parser)
    plugins_disable_parser.set_defaults(func=run_plugins_disable)

    plugin_settings_parser = subcommands.add_parser(
        "plugin-settings",
        help="Read and replace activated plugin settings snapshots.",
    )
    plugin_settings_subcommands = plugin_settings_parser.add_subparsers(
        dest="plugin_settings_command",
        required=True,
    )
    plugin_settings_list_parser = plugin_settings_subcommands.add_parser(
        "list",
        help="List durable plugin settings snapshots.",
    )
    add_home_argument(plugin_settings_list_parser)
    plugin_settings_list_parser.set_defaults(func=run_plugin_settings_list)

    plugin_settings_read_parser = plugin_settings_subcommands.add_parser(
        "read",
        help="Read one durable plugin settings snapshot.",
    )
    plugin_settings_read_parser.add_argument(
        "plugin_id",
        help="Canonical activated plugin id whose settings should be read.",
    )
    add_home_argument(plugin_settings_read_parser)
    plugin_settings_read_parser.set_defaults(func=run_plugin_settings_read)

    plugin_settings_replace_parser = plugin_settings_subcommands.add_parser(
        "replace",
        help="Replace one activated plugin's complete settings snapshot.",
    )
    plugin_settings_replace_parser.add_argument(
        "plugin_id",
        help="Canonical activated plugin id whose settings should be replaced.",
    )
    add_home_argument(plugin_settings_replace_parser)
    add_plugin_source_roots_argument(plugin_settings_replace_parser)
    plugin_settings_replace_parser.add_argument(
        "--settings-json-stdin",
        action="store_true",
        required=True,
        help="Read the complete replacement settings JSON object from stdin.",
    )
    plugin_settings_revision_group = plugin_settings_replace_parser.add_mutually_exclusive_group(
        required=True
    )
    plugin_settings_revision_group.add_argument(
        "--expected-revision",
        default=None,
        help="Exact current settings revision required for replacement.",
    )
    plugin_settings_revision_group.add_argument(
        "--expect-absent",
        action="store_true",
        help="Require that the plugin has no existing settings snapshot.",
    )
    plugin_settings_replace_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who replaced the settings.",
    )
    plugin_settings_replace_parser.set_defaults(func=run_plugin_settings_replace)

    plugin_settings_schemas_parser = plugin_settings_subcommands.add_parser(
        "schemas",
        help="List source-declared plugin settings schemas and inert actions.",
    )
    add_plugin_source_roots_argument(plugin_settings_schemas_parser)
    plugin_settings_schemas_parser.set_defaults(func=run_plugin_settings_schemas)

    secrets_parser = subcommands.add_parser(
        "secrets",
        help="Manage local secret material through configured vault backends.",
    )
    secret_subcommands = secrets_parser.add_subparsers(
        dest="secrets_command",
        required=True,
    )
    secrets_store_parser = secret_subcommands.add_parser(
        "store",
        help="Store secret material read from stdin behind a secret ref.",
    )
    add_home_argument(secrets_store_parser)
    secrets_store_parser.add_argument(
        "--secret-ref",
        required=True,
        help="Compact secret ref to store, such as os:example.name.",
    )
    secrets_store_parser.add_argument(
        "--secret-value-stdin",
        action="store_true",
        required=True,
        help="Read the raw secret value from stdin.",
    )
    secrets_store_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who stored the secret.",
    )
    secrets_store_parser.set_defaults(func=run_secrets_store)

    secrets_update_parser = secret_subcommands.add_parser(
        "update",
        help="Update secret material read from stdin for a secret ref.",
    )
    add_home_argument(secrets_update_parser)
    secrets_update_parser.add_argument(
        "--secret-ref",
        required=True,
        help="Compact secret ref to update, such as os:example.name.",
    )
    secrets_update_parser.add_argument(
        "--secret-value-stdin",
        action="store_true",
        required=True,
        help="Read the replacement raw secret value from stdin.",
    )
    secrets_update_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who updated the secret.",
    )
    secrets_update_parser.set_defaults(func=run_secrets_update)

    secrets_delete_parser = secret_subcommands.add_parser(
        "delete",
        help="Delete secret material behind a secret ref.",
    )
    add_home_argument(secrets_delete_parser)
    secrets_delete_parser.add_argument(
        "--secret-ref",
        required=True,
        help="Compact secret ref to delete, such as os:example.name.",
    )
    secrets_delete_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who deleted the secret.",
    )
    secrets_delete_parser.set_defaults(func=run_secrets_delete)

    connections_parser = subcommands.add_parser(
        "connections",
        help="Manage durable local connection metadata.",
    )
    connection_subcommands = connections_parser.add_subparsers(
        dest="connections_command",
        required=True,
    )
    connections_create_parser = connection_subcommands.add_parser(
        "create",
        help="Create a durable local connection from an activated connection type.",
    )
    add_home_argument(connections_create_parser)
    add_plugin_source_roots_argument(connections_create_parser)
    connections_create_parser.add_argument(
        "--connection-type-id",
        required=True,
        help="Activated source connection type id.",
    )
    connections_create_parser.add_argument(
        "--display-name",
        required=True,
        help="Local display name for the connection.",
    )
    connections_create_parser.add_argument(
        "--settings-json",
        required=True,
        help="JSON object containing non-secret connection settings.",
    )
    connections_create_parser.add_argument(
        "--secret-refs-json",
        required=True,
        help="JSON object mapping required secret names to compact secret refs.",
    )
    connections_create_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who created the connection.",
    )
    connections_create_parser.set_defaults(func=run_connections_create)

    connections_onboard_parser = connection_subcommands.add_parser(
        "onboard",
        help="Store required secrets and create a durable local connection.",
    )
    add_home_argument(connections_onboard_parser)
    add_plugin_source_roots_argument(connections_onboard_parser)
    connections_onboard_parser.add_argument(
        "--connection-type-id",
        required=True,
        help="Activated source connection type id.",
    )
    connections_onboard_parser.add_argument(
        "--display-name",
        required=True,
        help="Local display name for the connection.",
    )
    connections_onboard_parser.add_argument(
        "--settings-json",
        required=True,
        help="JSON object containing non-secret connection settings.",
    )
    connections_onboard_parser.add_argument(
        "--secret-values-json-stdin",
        action="store_true",
        help="Read a JSON object of secret requirement values from stdin.",
    )
    connections_onboard_parser.add_argument(
        "--secret-refs-json",
        default=None,
        help="JSON object mapping secret requirement names to compact refs.",
    )
    connections_onboard_parser.add_argument(
        "--set-default",
        action="store_true",
        help="Set the created connection as the global default for its type.",
    )
    connections_onboard_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who onboarded the connection.",
    )
    connections_onboard_parser.set_defaults(func=run_connections_onboard)

    connections_update_parser = connection_subcommands.add_parser(
        "update",
        help="Replace a durable local connection settings snapshot.",
    )
    connections_update_parser.add_argument("connection_id", help="Connection id to update.")
    add_home_argument(connections_update_parser)
    add_plugin_source_roots_argument(connections_update_parser)
    connections_update_parser.add_argument(
        "--display-name",
        required=True,
        help="Replacement local display name for the connection.",
    )
    connections_update_parser.add_argument(
        "--settings-json",
        required=True,
        help="Replacement JSON object containing non-secret settings.",
    )
    connections_update_parser.add_argument(
        "--secret-refs-json",
        required=True,
        help="Replacement JSON object mapping secret names to compact refs.",
    )
    connections_update_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who updated the connection.",
    )
    connections_update_parser.set_defaults(func=run_connections_update)

    connections_disable_parser = connection_subcommands.add_parser(
        "disable",
        help="Disable an active durable local connection.",
    )
    connections_disable_parser.add_argument("connection_id", help="Connection id to disable.")
    add_home_argument(connections_disable_parser)
    connections_disable_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who disabled the connection.",
    )
    connections_disable_parser.set_defaults(func=run_connections_disable)

    connections_delete_parser = connection_subcommands.add_parser(
        "delete",
        help="Delete a durable local connection tombstone.",
    )
    connections_delete_parser.add_argument("connection_id", help="Connection id to delete.")
    add_home_argument(connections_delete_parser)
    connections_delete_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who deleted the connection.",
    )
    connections_delete_parser.set_defaults(func=run_connections_delete)

    connections_default_set_parser = connection_subcommands.add_parser(
        "default-set",
        help="Set the global default connection for a connection type.",
    )
    add_home_argument(connections_default_set_parser)
    connections_default_set_parser.add_argument(
        "--connection-type-id",
        required=True,
        help="Connection type id for the default pointer.",
    )
    connections_default_set_parser.add_argument(
        "--connection-id",
        required=True,
        help="Active connection id to make default.",
    )
    connections_default_set_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who set the default.",
    )
    connections_default_set_parser.set_defaults(func=run_connections_default_set)

    connections_list_parser = connection_subcommands.add_parser(
        "list",
        help="List durable local connections.",
    )
    add_home_argument(connections_list_parser)
    connections_list_parser.set_defaults(func=run_connections_list)

    connections_inspect_parser = connection_subcommands.add_parser(
        "inspect",
        help="Inspect one durable local connection.",
    )
    connections_inspect_parser.add_argument("connection_id", help="Connection id to inspect.")
    add_home_argument(connections_inspect_parser)
    connections_inspect_parser.set_defaults(func=run_connections_inspect)

    permission_grants_parser = subcommands.add_parser(
        "permission-grants",
        help="Inspect and manage durable local permission grant state.",
    )
    permission_grant_subcommands = permission_grants_parser.add_subparsers(
        dest="permission_grants_command",
        required=True,
    )
    permission_grants_list_parser = permission_grant_subcommands.add_parser(
        "list",
        help="List durable local permission grants.",
    )
    add_home_argument(permission_grants_list_parser)
    permission_grants_list_parser.add_argument(
        "--caller-plugin-id",
        default=None,
        help="Filter grants by caller plugin id.",
    )
    permission_grants_list_parser.add_argument(
        "--capability-name",
        default=None,
        help="Filter grants by capability name.",
    )
    permission_grants_list_parser.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Maximum grants to return. Defaults to 50.",
    )
    permission_grants_list_parser.set_defaults(func=run_permission_grants_list)

    permission_grants_audit_parser = permission_grant_subcommands.add_parser(
        "audit",
        help="Inspect durable local permission grant lifecycle events.",
    )
    add_home_argument(permission_grants_audit_parser)
    permission_grants_audit_parser.add_argument(
        "--after-sequence",
        type=int,
        default=0,
        help="Return permission grant audit events after this ledger sequence.",
    )
    permission_grants_audit_parser.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Maximum audit entries to return. Defaults to 50.",
    )
    permission_grants_audit_parser.add_argument(
        "--caller-plugin-id",
        default=None,
        help="Filter valid audit entries by caller plugin id.",
    )
    permission_grants_audit_parser.add_argument(
        "--capability-name",
        default=None,
        help="Filter valid audit entries by capability name.",
    )
    permission_grants_audit_parser.set_defaults(func=run_permission_grants_audit)

    permission_grants_grant_parser = permission_grant_subcommands.add_parser(
        "grant",
        help="Create or reuse a durable local permission grant.",
    )
    add_home_argument(permission_grants_grant_parser)
    permission_grants_grant_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id receiving the grant.",
    )
    permission_grants_grant_parser.add_argument(
        "--capability-name",
        required=True,
        help="Capability name to grant.",
    )
    permission_grants_grant_parser.add_argument(
        "--risk-class",
        required=True,
        help="Provider-declared capability risk class.",
    )
    permission_grants_grant_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who granted permission.",
    )
    permission_grants_grant_parser.set_defaults(func=run_permission_grants_grant)

    permission_grants_revoke_parser = permission_grant_subcommands.add_parser(
        "revoke",
        help="Revoke a durable local permission grant.",
    )
    add_home_argument(permission_grants_revoke_parser)
    permission_grants_revoke_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id whose grant should be revoked.",
    )
    permission_grants_revoke_parser.add_argument(
        "--capability-name",
        required=True,
        help="Capability name to revoke.",
    )
    permission_grants_revoke_parser.add_argument(
        "--risk-class",
        required=True,
        help="Provider-declared capability risk class.",
    )
    permission_grants_revoke_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who revoked permission.",
    )
    permission_grants_revoke_parser.set_defaults(func=run_permission_grants_revoke)

    permission_decisions_parser = subcommands.add_parser(
        "permission-decisions",
        help="Inspect read-only capability permission decisions.",
    )
    permission_decision_subcommands = permission_decisions_parser.add_subparsers(
        dest="permission_decisions_command",
        required=True,
    )
    permission_decisions_inspect_parser = permission_decision_subcommands.add_parser(
        "inspect",
        help="Inspect whether a caller may request an active capability.",
    )
    add_home_argument(permission_decisions_inspect_parser)
    add_plugin_source_roots_argument(permission_decisions_inspect_parser)
    permission_decisions_inspect_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id requesting the capability.",
    )
    permission_decisions_inspect_parser.add_argument(
        "--capability-name",
        required=True,
        help="Capability name to inspect.",
    )
    permission_decisions_inspect_parser.set_defaults(func=run_permission_decisions_inspect)

    permission_prompts_parser = subcommands.add_parser(
        "permission-prompts",
        help="Inspect promptability diagnostics and run fixed trusted recovery.",
    )
    permission_prompt_subcommands = permission_prompts_parser.add_subparsers(
        dest="permission_prompts_command",
        required=True,
    )
    permission_prompts_inspect_parser = permission_prompt_subcommands.add_parser(
        "inspect-system-gate",
        help="Inspect promptability for the fixed permission gate dogfood path.",
        description="Inspect promptability for the fixed permission gate dogfood path.",
    )
    add_home_argument(permission_prompts_inspect_parser)
    add_plugin_source_roots_argument(permission_prompts_inspect_parser)
    permission_prompts_inspect_parser.set_defaults(
        func=run_permission_prompts_inspect_system_gate,
    )
    permission_prompts_recover_parser = permission_prompt_subcommands.add_parser(
        "recover-system-gate",
        help="Recover the fixed permission gate dogfood path when promptable.",
        description="Recover the fixed permission gate dogfood path when promptable.",
    )
    add_home_argument(permission_prompts_recover_parser)
    add_plugin_source_roots_argument(permission_prompts_recover_parser)
    permission_prompts_recover_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who recovered permission.",
    )
    permission_prompts_recover_parser.set_defaults(
        func=run_permission_prompts_recover_system_gate,
    )

    capability_admissions_parser = subcommands.add_parser(
        "capability-admissions",
        help="Inspect read-only capability request admission.",
    )
    capability_admission_subcommands = capability_admissions_parser.add_subparsers(
        dest="capability_admissions_command",
        required=True,
    )
    capability_admissions_inspect_parser = capability_admission_subcommands.add_parser(
        "inspect",
        help="Inspect whether a caller request would be admitted.",
    )
    add_home_argument(capability_admissions_inspect_parser)
    add_plugin_source_roots_argument(capability_admissions_inspect_parser)
    capability_admissions_inspect_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id requesting the capability.",
    )
    capability_admissions_inspect_parser.add_argument(
        "--capability-name",
        required=True,
        help="Capability name to inspect.",
    )
    capability_admissions_inspect_parser.add_argument(
        "--provider-id",
        default=None,
        help="Optional active provider id to inspect.",
    )
    capability_admissions_inspect_parser.set_defaults(func=run_capability_admissions_inspect)

    capability_bindings_parser = subcommands.add_parser(
        "capability-bindings",
        description="Inspect deterministic capability role bindings.",
        help="Inspect deterministic capability role bindings.",
    )
    capability_binding_subcommands = capability_bindings_parser.add_subparsers(
        dest="capability_bindings_command",
        required=True,
    )
    capability_bindings_inspect_parser = capability_binding_subcommands.add_parser(
        "inspect",
        help="Inspect one operation role binding without executing it.",
    )
    add_home_argument(capability_bindings_inspect_parser)
    add_plugin_source_roots_argument(capability_bindings_inspect_parser)
    capability_bindings_inspect_parser.add_argument(
        "--capability-name",
        default=None,
        help="Capability role name to bind.",
    )
    capability_bindings_inspect_parser.add_argument(
        "--provider-id",
        default=None,
        help="Optional explicit active provider id for the role.",
    )
    capability_bindings_inspect_parser.add_argument(
        "--requirements-json",
        default=None,
        help=(
            "JSON array of role requirements with capability_name, optional provider_id, "
            "and optional required."
        ),
    )
    capability_bindings_inspect_parser.set_defaults(func=run_capability_bindings_inspect)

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

    register_computer_execution_parsers(
        subcommands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
    )

    memory_parser = subcommands.add_parser(
        "memory",
        description="Run trusted local Memory operations.",
        help="Run trusted local Memory operations.",
    )
    memory_subcommands = memory_parser.add_subparsers(
        dest="memory_command",
        required=True,
    )
    memory_revectorize_parser = memory_subcommands.add_parser(
        "revectorize",
        help="Start, cancel, or inspect durable Memory revectorization.",
    )
    memory_revectorize_subcommands = memory_revectorize_parser.add_subparsers(
        dest="memory_revectorize_command",
        required=True,
    )

    memory_revectorize_start_parser = memory_revectorize_subcommands.add_parser(
        "start",
        help="Start and foreground-drive one durable Memory revectorization Job.",
    )
    add_home_argument(memory_revectorize_start_parser)
    add_plugin_source_roots_argument(memory_revectorize_start_parser)
    memory_revectorize_start_parser.add_argument(
        "--memory-provider-id",
        required=True,
        help="Exact active Memory provider id whose corpus should be revectorized.",
    )
    memory_revectorize_start_parser.add_argument(
        "--memory-scope-id",
        required=True,
        help="Exact Memory scope id whose active generation should be revectorized.",
    )
    memory_revectorize_start_parser.add_argument(
        "--expected-settings-revision",
        required=True,
        help="Exact desired Memory settings revision expected by this start.",
    )
    memory_revectorize_start_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who started revectorization.",
    )
    memory_revectorize_start_parser.set_defaults(func=run_memory_revectorize_start)

    memory_revectorize_cancel_parser = memory_revectorize_subcommands.add_parser(
        "cancel",
        help="Cancel and foreground-drive one durable Memory revectorization Job.",
    )
    memory_revectorize_cancel_parser.add_argument(
        "job_id",
        help="Exact durable Memory revectorization Job id to cancel.",
    )
    add_home_argument(memory_revectorize_cancel_parser)
    add_plugin_source_roots_argument(memory_revectorize_cancel_parser)
    memory_revectorize_cancel_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who requested cancellation.",
    )
    memory_revectorize_cancel_parser.set_defaults(func=run_memory_revectorize_cancel)

    memory_revectorize_status_parser = memory_revectorize_subcommands.add_parser(
        "status",
        help="Inspect one durable Memory revectorization Job without loading plugins.",
    )
    memory_revectorize_status_parser.add_argument(
        "job_id",
        help="Exact durable Memory revectorization Job id to inspect.",
    )
    add_home_argument(memory_revectorize_status_parser)
    memory_revectorize_status_parser.set_defaults(func=run_memory_revectorize_status)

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

    agent_runs_inspect_parser = agent_runs_subcommands.add_parser(
        "inspect",
        help="Inspect one durable agent run through a fresh read-only connection.",
    )
    agent_runs_inspect_parser.add_argument(
        "job_id",
        help="Exact durable agent-run Job id to inspect.",
    )
    add_home_argument(agent_runs_inspect_parser)
    agent_runs_inspect_parser.set_defaults(func=run_agent_runs_inspect)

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
        default=str(MODEL_PROVIDER_OPTIONS_MAX_OPTIONS),
        help=(f"Maximum options to return. Defaults to {MODEL_PROVIDER_OPTIONS_MAX_OPTIONS}."),
    )
    model_provider_options_list_parser.set_defaults(func=run_model_provider_options_list)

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
        description="Authorize exact model embedding providers through trusted local commands.",
        help="Authorize exact model embedding providers through trusted local commands.",
    )
    model_embedding_subcommands = model_embedding_parser.add_subparsers(
        dest="model_embedding_command",
        required=True,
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

    capability_invocations_parser = subcommands.add_parser(
        "capability-invocations",
        description=("Inspect capability invocation preflight and run trusted local invocations."),
        help="Inspect capability invocation preflight and run trusted local invocations.",
    )
    capability_invocation_subcommands = capability_invocations_parser.add_subparsers(
        dest="capability_invocations_command",
        required=True,
    )
    capability_invocations_preflight_parser = capability_invocation_subcommands.add_parser(
        "preflight",
        help="Inspect whether a future capability invocation would be ready.",
    )
    add_home_argument(capability_invocations_preflight_parser)
    add_plugin_source_roots_argument(capability_invocations_preflight_parser)
    capability_invocations_preflight_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id requesting the capability.",
    )
    capability_invocations_preflight_parser.add_argument(
        "--capability-name",
        required=True,
        help="Capability name to preflight.",
    )
    capability_invocations_preflight_parser.add_argument(
        "--provider-id",
        default=None,
        help="Optional active provider id to preflight.",
    )
    capability_invocations_preflight_parser.set_defaults(func=run_capability_invocations_preflight)

    capability_invocations_invoke_parser = capability_invocation_subcommands.add_parser(
        "invoke",
        help="Invoke a capability provider through the trusted local CLI path.",
    )
    add_home_argument(capability_invocations_invoke_parser)
    add_plugin_source_roots_argument(capability_invocations_invoke_parser)
    capability_invocations_invoke_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id requesting the capability.",
    )
    capability_invocations_invoke_parser.add_argument(
        "--capability-name",
        required=True,
        help="Capability name to invoke.",
    )
    capability_invocations_invoke_parser.add_argument(
        "--provider-id",
        default=None,
        help="Optional active provider id to invoke.",
    )
    capability_invocations_invoke_parser.add_argument(
        "--payload-json",
        required=True,
        help="JSON object payload to pass to the selected provider.",
    )
    capability_invocations_invoke_parser.set_defaults(func=run_capability_invocations_invoke)

    capability_invocations_traces_parser = capability_invocation_subcommands.add_parser(
        "traces",
        help="Inspect durable capability invocation trace events.",
    )
    add_home_argument(capability_invocations_traces_parser)
    capability_invocations_traces_parser.add_argument(
        "--after-sequence",
        type=int,
        default=0,
        help="Only include trace events after this ledger sequence.",
    )
    capability_invocations_traces_parser.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Maximum number of trace events to inspect.",
    )
    capability_invocations_traces_parser.set_defaults(func=run_capability_invocations_traces)

    capability_routes_parser = subcommands.add_parser(
        "capability-routes",
        help="Inspect read-only capability provider routes.",
    )
    capability_route_subcommands = capability_routes_parser.add_subparsers(
        dest="capability_routes_command",
        required=True,
    )
    capability_routes_inspect_parser = capability_route_subcommands.add_parser(
        "inspect",
        help="Inspect which active provider would satisfy a capability.",
    )
    add_home_argument(capability_routes_inspect_parser)
    add_plugin_source_roots_argument(capability_routes_inspect_parser)
    capability_routes_inspect_parser.add_argument(
        "--capability-name",
        required=True,
        help="Capability name to inspect.",
    )
    capability_routes_inspect_parser.add_argument(
        "--provider-id",
        default=None,
        help="Optional active provider id to inspect.",
    )
    capability_routes_inspect_parser.set_defaults(func=run_capability_routes_inspect)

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


def plugin_source_roots_from_args(args: argparse.Namespace) -> tuple[Path, ...]:
    return tuple(args.plugin_source_roots or ())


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
        "inspect",
        "authority",
        "memory-aware-invoke",
        "memory-authority",
        "-h",
        "--help",
    }:
        return True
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


def parse_json_object_argument(value: str, *, label: str) -> dict[str, object]:
    try:
        parsed = json.loads(
            value,
            object_pairs_hook=json_object_without_duplicate_keys,
            parse_constant=reject_json_constant,
        )
    except (json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise ValueError(f"{label} must be a JSON object.") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"{label} must be a JSON object.")
    return parsed


def parse_capability_binding_requirements_json(
    value: str,
) -> tuple[CapabilityRoleBindingRequirement, ...]:
    try:
        parsed = json.loads(
            value,
            object_pairs_hook=json_object_without_duplicate_keys,
            parse_constant=reject_json_constant,
        )
    except (json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise ValueError("requirements-json must be a JSON array of objects.") from exc
    if not isinstance(parsed, list):
        raise ValueError("requirements-json must be a JSON array of objects.")
    if not parsed:
        raise ValueError("requirements-json must contain at least one requirement.")

    return tuple(
        capability_binding_requirement_from_json_item(item, index=index)
        for index, item in enumerate(parsed)
    )


def capability_binding_requirement_from_json_item(
    item: object,
    *,
    index: int,
) -> CapabilityRoleBindingRequirement:
    if not isinstance(item, dict):
        raise ValueError(f"requirements-json item {index} must be a JSON object.")
    allowed_fields = frozenset(("capability_name", "provider_id", "required"))
    unsupported_fields = sorted(str(field) for field in set(item) - allowed_fields)
    if unsupported_fields:
        raise ValueError(
            f"requirements-json item {index} has unsupported field: {unsupported_fields[0]}."
        )
    if "capability_name" not in item:
        raise ValueError(f"requirements-json item {index} requires capability_name.")
    capability_name = item["capability_name"]
    if not isinstance(capability_name, str):
        raise ValueError(f"requirements-json item {index} capability_name must be a string.")
    provider_id = item.get("provider_id")
    if provider_id is not None and not isinstance(provider_id, str):
        raise ValueError(f"requirements-json item {index} provider_id must be a string.")
    required = item.get("required", True)
    if not isinstance(required, bool):
        raise ValueError(f"requirements-json item {index} required must be a bool.")
    try:
        return CapabilityRoleBindingRequirement(
            capability_name=capability_name,
            provider_id=provider_id,
            required=required,
        )
    except ValueError as exc:
        raise ValueError(f"requirements-json item {index}: {exc}") from exc


def capability_binding_requirements_from_args(
    args: argparse.Namespace,
) -> tuple[CapabilityRoleBindingRequirement, ...]:
    if args.requirements_json is not None:
        if args.capability_name is not None or args.provider_id is not None:
            raise ValueError("provide either --capability-name or --requirements-json, not both.")
        return parse_capability_binding_requirements_json(args.requirements_json)
    if args.capability_name is None:
        raise ValueError("provide --capability-name or --requirements-json.")
    return (
        CapabilityRoleBindingRequirement(
            capability_name=args.capability_name,
            provider_id=args.provider_id,
        ),
    )


def parse_positive_cli_int(label: str, value: str, *, max_value: int | None = None) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ValueError(f"{label} must be an integer.") from exc
    if parsed < 1:
        raise ValueError(f"{label} must be greater than zero.")
    if max_value is not None and parsed > max_value:
        raise ValueError(f"{label} must not exceed {max_value}.")
    return parsed


def read_json_object_from_stdin(*, label: str) -> Mapping[str, Any]:
    return parse_json_object_argument(sys.stdin.read(), label=label)


def read_secret_value_from_stdin() -> str:
    return sys.stdin.read()


def reject_json_constant(value: str) -> None:
    raise ValueError(f"non-standard JSON constant is not allowed: {value}")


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


def run_plugins_list(args: argparse.Namespace) -> int:
    result = list_plugins(
        home=args.home,
        plugin_source_roots=plugin_source_roots_from_args(args),
    )

    print(f"Branespace home: {result.app_home}")
    if result.source_roots:
        print("Plugin source roots:")
        for source_root in result.source_roots:
            print(f"  - {source_root}")
    else:
        print("Plugin source roots: none")

    print(
        "Source manifests: "
        f"{result.source_discovered_count} discovered, "
        f"{result.source_error_count} invalid, "
        f"{result.source_conflict_count} conflicts"
    )
    for error in result.source_errors:
        print(f"  invalid: {error.manifest_path} ({error.message})")
    for conflict in result.source_conflicts:
        print(f"  conflict: {conflict.canonical_id}")
        for manifest_path in conflict.manifest_paths:
            print(f"    - {manifest_path}")

    if result.lifecycle_error is None:
        print(
            "Lifecycle registry: "
            f"{result.lifecycle_record_count} durable {record_word(result.lifecycle_record_count)}"
        )
    else:
        print(f"Lifecycle registry: unavailable ({result.lifecycle_error})")

    if result.activation_error is None:
        print("Activation registry: available")
    else:
        print(f"Activation registry: unavailable ({result.activation_error})")

    if not result.entries:
        print("No plugins found.")
        return 0

    print("Plugins:")
    for entry in result.entries:
        print_plugin_entry(entry)
    return 0


def run_plugins_preflight(args: argparse.Namespace) -> int:
    result = preflight_plugins(
        home=args.home,
        plugin_source_roots=plugin_source_roots_from_args(args),
    )

    print_plugin_preflight_result(result)
    return 0


def run_plugins_install(args: argparse.Namespace) -> int:
    try:
        result = install_plugin(
            home=args.home,
            plugin_id=args.plugin_id,
            plugin_source_roots=plugin_source_roots_from_args(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
    except PluginInstallError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if result.release_replaced:
        print(f"Replaced plugin release: {result.plugin_id}")
    elif result.already_installed:
        print(f"Plugin already installed: {result.plugin_id}")
    else:
        print(f"Installed plugin: {result.plugin_id}")
    print(f"name: {result.name}")
    print(f"version: {result.version}")
    print(f"state: {result.state}")
    enabled = "yes" if result.enabled else "no"
    print(f"enabled: {enabled}")
    print("activated: no")
    print("runtime_loaded: no")
    return 0


def run_plugins_activate(args: argparse.Namespace) -> int:
    try:
        result = activate_plugin(
            home=args.home,
            plugin_id=args.plugin_id,
            plugin_source_roots=plugin_source_roots_from_args(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
    except PluginActivationCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_plugin_activation_result(result)
    return 0 if result.activated else 1


def run_plugins_enable(args: argparse.Namespace) -> int:
    try:
        result = enable_plugin(
            home=args.home,
            plugin_id=args.plugin_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
    except PluginLifecycleChangeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if result.changed:
        print(f"Enabled plugin: {result.plugin_id}")
    else:
        print(f"Plugin already enabled: {result.plugin_id}")
    print_plugin_lifecycle_change_result(result)
    return 0


def run_plugins_disable(args: argparse.Namespace) -> int:
    try:
        result = disable_plugin(
            home=args.home,
            plugin_id=args.plugin_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
    except PluginLifecycleChangeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if result.changed:
        print(f"Disabled plugin: {result.plugin_id}")
    else:
        print(f"Plugin already disabled: {result.plugin_id}")
    print_plugin_lifecycle_change_result(result)
    return 0


def run_plugin_settings_list(args: argparse.Namespace) -> int:
    try:
        result = list_plugin_settings(home=args.home)
    except (PluginSettingsQueryError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_plugin_settings_list_result(result)
    return 0


def run_plugin_settings_read(args: argparse.Namespace) -> int:
    try:
        result = get_plugin_settings(
            home=args.home,
            plugin_id=args.plugin_id,
        )
    except (PluginSettingsQueryError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_plugin_settings_snapshot(result.snapshot)
    return 0


def run_plugin_settings_replace(args: argparse.Namespace) -> int:
    try:
        settings = read_json_object_from_stdin(label="settings-json-stdin")
        result = replace_plugin_settings(
            home=args.home,
            plugin_source_roots=plugin_source_roots_from_args(args),
            plugin_id=args.plugin_id,
            settings=settings,
            expected_revision=args.expected_revision,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (PluginSettingsCommandError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_plugin_settings_snapshot(result)
    return 0


def run_plugin_settings_schemas(args: argparse.Namespace) -> int:
    result = list_plugin_settings_schemas(
        plugin_source_roots=plugin_source_roots_from_args(args),
    )
    print_plugin_settings_schema_catalog_result(result)
    return 0


def run_secrets_store(args: argparse.Namespace) -> int:
    try:
        result = store_secret(
            home=args.home,
            secret_ref=args.secret_ref,
            secret_value=read_secret_value_from_stdin(),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (SecretCommandError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_secret_command_result(result, action="stored")
    return 0


def run_secrets_update(args: argparse.Namespace) -> int:
    try:
        result = update_secret(
            home=args.home,
            secret_ref=args.secret_ref,
            secret_value=read_secret_value_from_stdin(),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (SecretCommandError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_secret_command_result(result, action="updated")
    return 0


def run_secrets_delete(args: argparse.Namespace) -> int:
    try:
        result = delete_secret(
            home=args.home,
            secret_ref=args.secret_ref,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (SecretCommandError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_secret_command_result(result, action="deleted")
    return 0


def run_connections_create(args: argparse.Namespace) -> int:
    try:
        settings = parse_json_object_argument(args.settings_json, label="settings-json")
        secret_refs = parse_json_object_argument(args.secret_refs_json, label="secret-refs-json")
        result = create_connection(
            home=args.home,
            plugin_source_roots=plugin_source_roots_from_args(args),
            connection_type_id=args.connection_type_id,
            display_name=args.display_name,
            settings=settings,
            secret_refs=secret_refs,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (ConnectionCommandError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_connection_command_result(result, action="created")
    return 0


def run_connections_onboard(args: argparse.Namespace) -> int:
    try:
        settings = parse_json_object_argument(args.settings_json, label="settings-json")
        secret_values = (
            read_json_object_from_stdin(label="secret-values-json-stdin")
            if args.secret_values_json_stdin
            else {}
        )
        explicit_secret_refs = (
            parse_json_object_argument(args.secret_refs_json, label="secret-refs-json")
            if args.secret_refs_json is not None
            else {}
        )
        result = onboard_connection(
            home=args.home,
            plugin_source_roots=plugin_source_roots_from_args(args),
            connection_type_id=args.connection_type_id,
            display_name=args.display_name,
            settings=settings,
            secret_values=secret_values,
            explicit_secret_refs=explicit_secret_refs,
            set_default=args.set_default,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (ConnectionCommandError, SecretCommandError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_connection_onboarding_result(result)
    return 0


def run_connections_update(args: argparse.Namespace) -> int:
    try:
        settings = parse_json_object_argument(args.settings_json, label="settings-json")
        secret_refs = parse_json_object_argument(args.secret_refs_json, label="secret-refs-json")
        result = update_connection(
            home=args.home,
            plugin_source_roots=plugin_source_roots_from_args(args),
            connection_id=args.connection_id,
            display_name=args.display_name,
            settings=settings,
            secret_refs=secret_refs,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (ConnectionCommandError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_connection_command_result(result, action="updated")
    return 0


def run_connections_disable(args: argparse.Namespace) -> int:
    try:
        result = disable_connection(
            home=args.home,
            connection_id=args.connection_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (ConnectionCommandError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if result.already_deleted:
        action = "already deleted"
    elif result.already_disabled:
        action = "already disabled"
    else:
        action = "disabled"
    print_connection_command_result(result, action=action)
    return 0


def run_connections_delete(args: argparse.Namespace) -> int:
    try:
        result = delete_connection(
            home=args.home,
            connection_id=args.connection_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (ConnectionCommandError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    action = "already deleted" if result.already_deleted else "deleted"
    print_connection_command_result(result, action=action)
    return 0


def run_connections_default_set(args: argparse.Namespace) -> int:
    try:
        result = set_global_default_connection(
            home=args.home,
            connection_type_id=args.connection_type_id,
            connection_id=args.connection_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (ConnectionCommandError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_connection_default_result(result)
    return 0


def run_connections_list(args: argparse.Namespace) -> int:
    try:
        result = list_connections(home=args.home)
    except (ConnectionQueryError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_connection_list_result(result)
    return 0


def run_connections_inspect(args: argparse.Namespace) -> int:
    try:
        result = get_connection(home=args.home, connection_id=args.connection_id)
    except (ConnectionQueryError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_connection_inspect_result(result)
    return 0


def run_permission_grants_list(args: argparse.Namespace) -> int:
    try:
        result = list_permission_grants(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            capability_name=args.capability_name,
            limit=args.limit,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_permission_grant_list_result(result)
    return 0


def run_permission_grants_audit(args: argparse.Namespace) -> int:
    try:
        result = list_permission_grant_audit_entries(
            home=args.home,
            after_sequence=args.after_sequence,
            limit=args.limit,
            caller_plugin_id=args.caller_plugin_id,
            capability_name=args.capability_name,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_permission_grant_audit_list_result(result)
    return 0


def run_permission_grants_grant(args: argparse.Namespace) -> int:
    try:
        result = grant_permission(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            capability_name=args.capability_name,
            risk_class=args.risk_class,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except PermissionGrantCommandError as exc:
        message = str(exc)
        app_home = resolve_home(args.home)
        if not app_home.exists():
            message = f"{message} app_home does not exist: {app_home}"
        print(message, file=sys.stderr)
        return 1

    print_permission_grant_command_result(result)
    return 0


def run_permission_grants_revoke(args: argparse.Namespace) -> int:
    try:
        result = revoke_permission(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            capability_name=args.capability_name,
            risk_class=args.risk_class,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except PermissionGrantCommandError as exc:
        message = str(exc)
        app_home = resolve_home(args.home)
        if not app_home.exists():
            message = f"{message} app_home does not exist: {app_home}"
        print(message, file=sys.stderr)
        return 1

    print_permission_revoke_command_result(result)
    return 0


def run_permission_decisions_inspect(args: argparse.Namespace) -> int:
    try:
        result = inspect_permission_decision(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            capability_name=args.capability_name,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_permission_decision_inspection_result(result)
    return 0


def run_permission_prompts_inspect_system_gate(args: argparse.Namespace) -> int:
    result = inspect_system_permission_gate_promptability(
        home=args.home,
        plugin_source_roots=plugin_source_roots_from_args(args),
    )

    print_permission_promptability_inspection_result(result)
    return 0


def run_permission_prompts_recover_system_gate(args: argparse.Namespace) -> int:
    try:
        result = recover_system_permission_gate_prompt(
            home=args.home,
            plugin_source_roots=plugin_source_roots_from_args(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except PermissionRecoveryCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_permission_recovery_command_result(result)
    return 0 if result.recovery_state == "recovered" else 1


def run_capability_admissions_inspect(args: argparse.Namespace) -> int:
    try:
        result = inspect_capability_admission(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            capability_name=args.capability_name,
            provider_id=args.provider_id,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_capability_admission_inspection_result(result)
    return 0


def run_capability_bindings_inspect(args: argparse.Namespace) -> int:
    try:
        requirements = capability_binding_requirements_from_args(args)
        result = inspect_capability_bindings(
            home=args.home,
            requirements=requirements,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_capability_binding_inspection_result(result)
    return 0


def run_capability_invocations_preflight(args: argparse.Namespace) -> int:
    try:
        result = inspect_capability_invocation_preflight(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            capability_name=args.capability_name,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            provider_id=args.provider_id,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_capability_invocation_preflight_result(result)
    return 0


def run_memory_revectorize_start(args: argparse.Namespace) -> int:
    source_roots = plugin_source_roots_from_args(args)
    try:
        result, status = start_and_drive_memory_revectorization_from_local_operator(
            home=args.home,
            memory_provider_id=args.memory_provider_id,
            memory_scope_id=args.memory_scope_id,
            expected_settings_revision=args.expected_settings_revision,
            plugin_source_roots=source_roots,
            actor_id=args.actor_id,
        )
    except Exception:
        print("Memory revectorization start failed.", file=sys.stderr)
        return 1
    if type(result) is not MemoryRevectorizationStartResult or (
        status is not None and type(status) is not MemoryRevectorizationStatusResult
    ):
        print("Memory revectorization start failed.", file=sys.stderr)
        return 1
    print_memory_revectorization_start_result(result)
    if status is not None:
        print_memory_revectorization_status_result(status)
    elif result.job_id is not None and result.job_state in {"queued", "running"}:
        print("Memory revectorization foreground drive unavailable.", file=sys.stderr)
    return 0 if memory_revectorization_start_cli_succeeded(result, status=status) else 1


def run_memory_revectorize_cancel(args: argparse.Namespace) -> int:
    source_roots = plugin_source_roots_from_args(args)
    try:
        result, status = cancel_and_drive_memory_revectorization_from_local_operator(
            home=args.home,
            job_id=args.job_id,
            plugin_source_roots=source_roots,
            actor_id=args.actor_id,
        )
    except Exception:
        print("Memory revectorization cancellation failed.", file=sys.stderr)
        return 1
    if type(result) is not MemoryRevectorizationCancelResult or (
        status is not None and type(status) is not MemoryRevectorizationStatusResult
    ):
        print("Memory revectorization cancellation failed.", file=sys.stderr)
        return 1
    print_memory_revectorization_cancel_result(result)
    if status is not None:
        print_memory_revectorization_status_result(status)
    elif result.job_id is not None and result.job_state in {"queued", "running"}:
        print("Memory revectorization foreground drive unavailable.", file=sys.stderr)
    return 0 if memory_revectorization_cancel_cli_succeeded(result, status=status) else 1


def run_memory_revectorize_status(args: argparse.Namespace) -> int:
    try:
        result = get_memory_revectorization_status(
            app_home=args.home,
            job_id=args.job_id,
        )
    except Exception:
        print("Memory revectorization status failed.", file=sys.stderr)
        return 1
    if type(result) is not MemoryRevectorizationStatusResult:
        print("Memory revectorization status failed.", file=sys.stderr)
        return 1
    print_memory_revectorization_status_result(result)
    return 0 if result.result_state == "found" else 1


def run_agent_runs_invoke(args: argparse.Namespace) -> int:
    try:
        arguments = {
            "home": args.home,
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


def run_agent_runs_inspect(args: argparse.Namespace) -> int:
    try:
        result = inspect_agent_run(home=args.home, job_id=args.job_id)
    except OSError, RuntimeError, ValueError:
        print("Agent run inspection failed.", file=sys.stderr)
        return 1

    state = sanitized_agent_run_inspection_state(result.inspection_state)
    print_agent_run_inspection_result(result, state=state)
    return 0 if state in {"interrupted", "completed", "failed"} else 1


def run_agent_runs_authority_grant(args: argparse.Namespace) -> int:
    return run_agent_runs_authority_command(args, operation="grant")


def run_agent_runs_authority_revoke(args: argparse.Namespace) -> int:
    return run_agent_runs_authority_command(args, operation="revoke")


def run_agent_runs_authority_command(
    args: argparse.Namespace,
    *,
    operation: str,
) -> int:
    command = grant_agent_run_authority if operation == "grant" else revoke_agent_run_authority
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
    except OSError, RuntimeError, ValueError:
        print(f"Agent run authority {operation} failed.", file=sys.stderr)
        return 1

    print_agent_run_authority_command_result(result)
    return 0


def run_memory_aware_agent_run_invoke(args: argparse.Namespace) -> int:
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
        result = invoke_memory_aware_agent_run_in_foreground_from_local_operator(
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


def run_memory_aware_agent_run_authority_grant(args: argparse.Namespace) -> int:
    return run_memory_aware_agent_run_authority_command(args, operation="grant")


def run_memory_aware_agent_run_authority_revoke(args: argparse.Namespace) -> int:
    return run_memory_aware_agent_run_authority_command(args, operation="revoke")


def run_memory_aware_agent_run_authority_command(
    args: argparse.Namespace,
    *,
    operation: str,
) -> int:
    try:
        profile_plan = memory_aware_agent_run_profile_from_args(args)
        commands = {
            (
                "grant",
                "recall",
            ): grant_memory_aware_agent_run_recall_authority_in_foreground,
            (
                "grant",
                "observe",
            ): grant_memory_aware_agent_run_observe_authority_in_foreground,
            (
                "revoke",
                "recall",
            ): revoke_memory_aware_agent_run_recall_authority_in_foreground,
            (
                "revoke",
                "observe",
            ): revoke_memory_aware_agent_run_observe_authority_in_foreground,
        }
        command = commands[(operation, args.memory_role)]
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
    except KeyError, OSError, RuntimeError, TypeError, ValueError:
        print(f"Memory-aware agent run authority {operation} failed.", file=sys.stderr)
        return 1

    print_memory_aware_agent_run_authority_result(result)
    return 0


def run_model_provider_options_list(args: argparse.Namespace) -> int:
    try:
        max_options = parse_positive_cli_int(
            "max-options",
            args.max_options,
            max_value=MODEL_PROVIDER_OPTIONS_MAX_OPTIONS,
        )
        result = list_model_provider_options_from_local_operator(
            home=args.home,
            plugin_source_roots=plugin_source_roots_from_args(args),
            provider_id=args.provider_id,
            max_options=max_options,
        )
    except OSError, RuntimeError, TypeError, ValueError:
        print("Model provider options listing failed.", file=sys.stderr)
        return 1

    print_model_provider_options_result(result)
    return 0 if result.state == "ready" else 1


def run_model_inference_invoke(args: argparse.Namespace) -> int:
    try:
        result = invoke_local_model_inference(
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


def run_model_inference_authority_grant(args: argparse.Namespace) -> int:
    try:
        result = grant_model_inference_authority(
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


def run_model_inference_authority_revoke(args: argparse.Namespace) -> int:
    try:
        result = revoke_model_inference_authority(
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


def run_model_embedding_authority_grant(args: argparse.Namespace) -> int:
    return run_model_embedding_authority_command(args, operation="grant")


def run_model_embedding_authority_revoke(args: argparse.Namespace) -> int:
    return run_model_embedding_authority_command(args, operation="revoke")


def run_model_embedding_authority_command(
    args: argparse.Namespace,
    *,
    operation: str,
) -> int:
    command = (
        grant_model_embedding_authority
        if operation == "grant"
        else revoke_model_embedding_authority
    )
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
    except OSError, RuntimeError, TypeError, ValueError:
        print(f"Model embedding authority {operation} failed.", file=sys.stderr)
        return 1

    print_model_embedding_authority_command_result(result)
    return 0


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
) -> MemoryAwareAgentRunProfilePlan:
    def required(mode: object) -> bool:
        if mode == "required":
            return True
        if mode == "optional":
            return False
        raise ValueError

    recall = tuple(
        AgentRunMemoryRecallSelection(
            provider_id=selection[0],
            memory_scope_id=selection[1],
            required=required(selection[2]),
        )
        for selection in (args.memory_recall_selections or ())
    )
    observe = tuple(
        AgentRunMemoryObserveSelection(
            provider_id=selection[0],
            memory_scope_id=selection[1],
            required=required(selection[2]),
        )
        for selection in (args.memory_observe_selections or ())
    )
    return MemoryAwareAgentRunProfilePlan(recall=recall, observe=observe)


def conversation_text_from_args(args: argparse.Namespace) -> str:
    if args.text is not None:
        return args.text
    return sys.stdin.read()


def local_model_inference_cli_succeeded(
    result: LocalModelInferenceInvocationResult,
) -> bool:
    return result.invocation_state == "succeeded" and result.trace_state != TRACE_FAILED_STATE


def run_capability_invocations_invoke(args: argparse.Namespace) -> int:
    try:
        payload = json.loads(
            args.payload_json,
            object_pairs_hook=json_object_without_duplicate_keys,
            parse_constant=reject_json_constant,
        )
    except json.JSONDecodeError, ValueError, RecursionError:
        print("payload_json must be valid JSON.", file=sys.stderr)
        return 1

    try:
        result = invoke_capability_provider_with_trace(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            capability_name=args.capability_name,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            payload=payload,
            provider_id=args.provider_id,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_capability_provider_traced_invocation_result(result)
    if result.trace_state == TRACE_FAILED_STATE:
        return 1
    return 0


def run_capability_invocations_traces(args: argparse.Namespace) -> int:
    try:
        result = list_capability_invocation_traces(
            home=args.home,
            after_sequence=args.after_sequence,
            limit=args.limit,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_capability_invocation_trace_list_result(result)
    return 0


def run_capability_routes_inspect(args: argparse.Namespace) -> int:
    try:
        result = inspect_capability_route(
            home=args.home,
            capability_name=args.capability_name,
            provider_id=args.provider_id,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_capability_route_inspection_result(result)
    return 0


def print_connection_command_result(result: ConnectionCommandResult, *, action: str) -> None:
    print(f"{connection_action_heading(action)}: {format_cli_value(result.display_name)}")
    print_connection_record_fields(result)


def print_connection_onboarding_result(result: ConnectionOnboardingResult) -> None:
    print_connection_command_result(result, action="created")
    if result.secret_event_types:
        print("secret_event_types:")
        for event_type in result.secret_event_types:
            print(f"  - {event_type}")
    else:
        print("secret_event_types: none")
    print(f"default_set: {yes_no(result.default_set)}")


def print_secret_command_result(result: SecretCommandResult, *, action: str) -> None:
    print(secret_action_heading(action))
    print(f"secret_ref: {result.secret_ref}")
    print(f"namespace: {result.namespace}")
    print(f"event_type: {result.event_type}")
    print(f"Branespace home: {result.app_home}")


def print_connection_default_result(result: ConnectionDefaultResult) -> None:
    print("Set default connection")
    print(f"connection_type_id: {result.connection_type_id}")
    print(f"connection_id: {result.connection_id}")
    print(f"set_at: {result.set_at}")


def print_connection_list_result(result: ConnectionListResult) -> None:
    print(f"Branespace home: {result.app_home}")
    print(f"Connections: {len(result.connections)}")
    if not result.connections:
        print("No connections found.")
        return

    for connection in result.connections:
        print(connection.connection_id)
        print(f"  display_name: {format_cli_value(connection.display_name)}")
        print(f"  connection_type_id: {connection.connection_type_id}")
        print(f"  declaring_plugin_id: {connection.declaring_plugin_id}")
        print(f"  status: {connection.status}")
        print(f"  updated_at: {connection.updated_at}")


def print_connection_inspect_result(result: ConnectionInspectResult) -> None:
    print(f"Branespace home: {result.app_home}")
    print("Connection:")
    print_connection_record_fields(result.connection)


def print_connection_record_fields(result: ConnectionRecordResult) -> None:
    print(f"connection_id: {result.connection_id}")
    print(f"connection_type_id: {result.connection_type_id}")
    print(f"display_name: {format_cli_value(result.display_name)}")
    print(f"declaring_plugin_id: {result.declaring_plugin_id}")
    print(f"connection_type_digest: {result.connection_type_digest}")
    print(f"status: {result.status}")
    print(f"created_at: {result.created_at}")
    print(f"updated_at: {result.updated_at}")
    print(f"disabled_at: {result.disabled_at or 'none'}")
    print(f"deleted_at: {result.deleted_at or 'none'}")
    print_json_map("settings", result.settings)
    print_json_map("secret_refs", result.secret_refs)


def print_json_map(label: str, values: object) -> None:
    if not isinstance(values, Mapping) or not values:
        print(f"{label}: none")
        return

    print(f"{label}:")
    for key in sorted(values, key=lambda item: str(item)):
        print(f"  {format_cli_value(str(key))}: {format_cli_value(values[key])}")


def format_cli_value(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    return json.dumps(to_json_compatible(value), sort_keys=True, separators=(",", ":"))


def connection_action_heading(action: str) -> str:
    if action == "created":
        return "Created connection"
    if action == "updated":
        return "Updated connection"
    if action == "disabled":
        return "Disabled connection"
    if action == "deleted":
        return "Deleted connection"
    if action == "already disabled":
        return "Connection already disabled"
    if action == "already deleted":
        return "Connection already deleted"
    return "Connection"


def secret_action_heading(action: str) -> str:
    if action == "stored":
        return "Stored secret"
    if action == "updated":
        return "Updated secret"
    if action == "deleted":
        return "Deleted secret"
    return "Secret"


def print_permission_grant_list_result(result: PermissionGrantListResult) -> None:
    print(f"Branespace home: {result.app_home}")
    print("Filters:")
    print(f"  caller_plugin_id: {result.caller_plugin_id or 'all'}")
    print(f"  capability_name: {result.capability_name or 'all'}")

    if result.database_error is not None:
        print(f"Permission grant registry: unavailable ({result.database_error})")
        return

    print(f"Permission grants: {result.returned_count} returned (limit {result.limit})")
    if not result.grants:
        print("No permission grants found.")
        return

    print("Grants:")
    for grant in result.grants:
        print_permission_grant(grant)


def print_permission_grant_audit_list_result(
    result: PermissionGrantAuditListResult,
) -> None:
    print(f"Branespace home: {result.app_home}")
    print("Filters:")
    print(f"  caller_plugin_id: {result.caller_plugin_id or 'all'}")
    print(f"  capability_name: {result.capability_name or 'all'}")
    print(f"after_sequence: {result.after_sequence}")
    print(f"database_error: {result.database_error or 'none'}")

    print(f"Permission grant audit entries: {len(result.entries)} returned (limit {result.limit})")
    print(f"returned_count: {result.returned_count}")
    print(f"invalid_entry_count: {result.invalid_entry_count}")
    if result.database_error is not None:
        return

    if result.entries:
        print("entries:")
        for entry in result.entries:
            print(f"  - sequence: {entry.sequence}")
            print(f"    event_id: {entry.event_id}")
            print(f"    created_at: {entry.created_at}")
            print(f"    actor_id: {entry.actor_id or 'none'}")
            print(f"    source: {entry.source}")
            print(f"    action: {entry.action}")
            print(f"    caller_plugin_id: {entry.caller_plugin_id}")
            print(f"    capability_name: {entry.capability_name}")
            print(f"    risk_class: {entry.risk_class}")
    else:
        print("entries: none")

    if result.invalid_entries:
        print("invalid_entries:")
        for entry in result.invalid_entries:
            print(f"  - sequence: {entry.sequence}")
            print(f"    event_id: {entry.event_id}")
            print(f"    created_at: {entry.created_at}")
            print(f"    event_type: {entry.event_type}")
            print(f"    error: {entry.error}")
    else:
        print("invalid_entries: none")


def print_permission_grant_command_result(result: PermissionGrantCommandResult) -> None:
    if result.reactivated:
        print(f"Reactivated permission: {result.caller_plugin_id}")
    elif result.already_granted:
        print(f"Permission already granted: {result.caller_plugin_id}")
    else:
        print(f"Granted permission: {result.caller_plugin_id}")
    print(f"capability: {result.capability_name}")
    print(f"risk_class: {result.risk_class}")
    print(f"granted_by: {result.granted_by or 'unknown'}")
    print(f"granted_at: {result.granted_at}")
    print(f"status: {result.status}")
    print(f"revoked_by: {result.revoked_by or 'unknown'}")
    print(f"revoked_at: {result.revoked_at or 'none'}")
    already_granted = "yes" if result.already_granted else "no"
    print(f"already_granted: {already_granted}")
    reactivated = "yes" if result.reactivated else "no"
    print(f"reactivated: {reactivated}")


def print_permission_revoke_command_result(result: PermissionRevokeCommandResult) -> None:
    if result.already_revoked:
        print(f"Permission already revoked: {result.caller_plugin_id}")
    else:
        print(f"Revoked permission: {result.caller_plugin_id}")
    print(f"capability: {result.capability_name}")
    print(f"risk_class: {result.risk_class}")
    print(f"status: {result.status}")
    print(f"revoked_by: {result.revoked_by or 'unknown'}")
    print(f"revoked_at: {result.revoked_at or 'none'}")
    grant_found = "yes" if result.grant_found else "no"
    print(f"grant_found: {grant_found}")
    already_revoked = "yes" if result.already_revoked else "no"
    print(f"already_revoked: {already_revoked}")


def print_permission_recovery_command_result(
    result: PermissionRecoveryCommandResult,
) -> None:
    print(f"Permission recovery: {result.recovery_state}")
    print(f"reason: {result.recovery_reason}")
    print(f"caller_plugin_id: {result.caller_plugin_id}")
    print(f"capability: {result.capability_name}")
    print(f"selected_provider_id: {result.selected_provider_id or 'none'}")
    print(f"selected_risk_class: {result.selected_risk_class or 'none'}")
    print(f"promptability: {result.promptability}")
    print(f"promptability_reason: {result.promptability_reason}")
    print(f"effective_grant_state_before: {result.effective_grant_state_before}")
    print(f"grant_status: {result.grant_status or 'none'}")
    print(f"granted_by: {result.granted_by or 'unknown'}")
    print(f"granted_at: {result.granted_at or 'none'}")
    print(f"already_granted: {yes_no(result.already_granted)}")
    print(f"reactivated: {yes_no(result.reactivated)}")
    if result.actor_id is not None:
        print(f"actor_id: {result.actor_id}")


def print_permission_grant(grant: PermissionGrantResult) -> None:
    print(grant.caller_plugin_id)
    print(f"  capability: {grant.capability_name}")
    print(f"  risk_class: {grant.risk_class}")
    print(f"  granted_by: {grant.granted_by or 'unknown'}")
    print(f"  granted_at: {grant.granted_at}")
    print(f"  status: {grant.status}")
    print(f"  revoked_by: {grant.revoked_by or 'none'}")
    print(f"  revoked_at: {grant.revoked_at or 'none'}")


def print_permission_decision_inspection_result(
    result: PermissionDecisionInspectionResult,
) -> None:
    print(f"Branespace home: {result.app_home}")
    if not result.decision_available:
        print("Permission decision: unavailable")
        print(f"reason: {permission_decision_unavailable_reason(result)}")
    else:
        decision = "allowed" if result.allowed else "denied"
        print(f"Permission decision: {decision}")
        print(f"reason: {result.reason}")

    print(f"caller_plugin_id: {result.caller_plugin_id}")
    print(f"capability: {result.capability_name}")
    print(f"provider_status: {result.provider_status}")
    print(f"provider_count: {result.provider_count}")
    print(f"provider_id: {result.provider_id or 'none'}")
    print(f"provider_plugin_id: {result.provider_plugin_id or 'none'}")
    print(f"risk_class: {result.risk_class or 'none'}")
    print(f"caller_active: {yes_no(result.caller_active)}")
    print(f"caller_declares_capability: {yes_no(result.caller_declares_capability)}")
    print(f"source_error_count: {result.source_error_count}")
    print(f"source_conflict_count: {result.source_conflict_count}")
    print(f"runtime_lifecycle_error: {result.runtime_lifecycle_error or 'none'}")
    print(f"runtime_activation_error: {result.runtime_activation_error or 'none'}")
    print(f"runtime_failed_import_count: {result.runtime_failed_import_count}")
    print(f"runtime_failed_entrypoint_count: {result.runtime_failed_entrypoint_count}")
    print(
        "runtime_failed_provider_validation_count: "
        f"{result.runtime_failed_provider_validation_count}"
    )


def print_permission_promptability_inspection_result(
    result: PermissionPromptabilityInspectionResult,
) -> None:
    print(f"Branespace home: {result.app_home}")
    print(f"Permission promptability: {result.promptability}")
    print(f"reason: {result.promptability_reason}")
    print(f"source_surface: {result.source_surface}")
    print(f"diagnostic_source: {result.diagnostic_source}")
    print(f"caller_plugin_id: {result.caller_plugin_id}")
    print(f"capability: {result.capability_name}")
    print(f"requested_provider_id: {result.requested_provider_id or 'none'}")
    print(f"selected_provider_id: {result.selected_provider_id or 'none'}")
    print(f"selected_provider_plugin_id: {result.selected_provider_plugin_id or 'none'}")
    print(f"selected_capability: {result.selected_capability_name or 'none'}")
    print(f"selected_risk_class: {result.selected_risk_class or 'none'}")
    print(f"preflight_state: {result.preflight_state}")
    print(f"preflight_reason: {result.preflight_reason}")
    print(f"admission_state: {result.admission_state or 'none'}")
    print(f"admission_reason: {result.admission_reason or 'none'}")
    permission_allowed = (
        "none" if result.permission_allowed is None else yes_no(result.permission_allowed)
    )
    print(f"permission_allowed: {permission_allowed}")
    print(f"permission_reason: {result.permission_reason or 'none'}")
    print(f"caller_active: {yes_no(result.caller_active)}")
    print(f"caller_declares_capability: {yes_no(result.caller_declares_capability)}")
    handler_ready = "none" if result.handler_ready is None else yes_no(result.handler_ready)
    print(f"handler_ready: {handler_ready}")
    print(f"effective_grant_state: {result.effective_grant_state}")
    missing = ", ".join(result.missing_subject_facts) if result.missing_subject_facts else "none"
    print(f"missing_subject_facts: {missing}")
    print(f"database_error: {result.database_error or 'none'}")
    print(f"grant_read_error: {result.grant_read_error or 'none'}")
    print(f"runtime_lifecycle_error: {result.runtime_lifecycle_error or 'none'}")
    print(f"runtime_activation_error: {result.runtime_activation_error or 'none'}")
    print(f"runtime_failed_import_count: {result.runtime_failed_import_count}")
    print(f"runtime_failed_entrypoint_count: {result.runtime_failed_entrypoint_count}")
    print(
        "runtime_failed_provider_validation_count: "
        f"{result.runtime_failed_provider_validation_count}"
    )
    print(f"source_error_count: {result.source_error_count}")
    print(f"source_conflict_count: {result.source_conflict_count}")


def permission_decision_unavailable_reason(
    result: PermissionDecisionInspectionResult,
) -> str:
    if result.database_error is not None:
        return f"database unavailable ({result.database_error})"
    if result.runtime_lifecycle_error is not None:
        return f"runtime lifecycle unavailable ({result.runtime_lifecycle_error})"
    if result.runtime_activation_error is not None:
        return f"runtime activation unavailable ({result.runtime_activation_error})"
    if (
        result.runtime_failed_import_count
        + result.runtime_failed_entrypoint_count
        + result.runtime_failed_provider_validation_count
    ) > 0:
        return (
            "runtime loading unavailable "
            f"(failed_import_count={result.runtime_failed_import_count}, "
            f"failed_entrypoint_count={result.runtime_failed_entrypoint_count}, "
            "failed_provider_validation_count="
            f"{result.runtime_failed_provider_validation_count})"
        )
    return "decision unavailable"


def print_capability_admission_inspection_result(
    result: CapabilityAdmissionInspectionResult,
) -> None:
    print(f"Branespace home: {result.app_home}")
    print(f"Capability admission: {result.admission_state}")
    if result.admission_reason is not None:
        print(f"reason: {result.admission_reason}")
    else:
        print(f"reason: {capability_admission_unavailable_reason(result)}")

    print(f"caller_plugin_id: {result.caller_plugin_id}")
    print(f"capability: {result.capability_name}")
    print(f"requested_provider_id: {result.requested_provider_id or 'none'}")
    print(f"route_state: {result.route_state or 'none'}")
    print(f"route_reason: {result.route_reason or 'none'}")
    print(f"provider_count: {result.provider_count}")
    print(f"provider_omitted_count: {result.provider_omitted_count}")
    print(f"selected_provider_id: {result.selected_provider_id or 'none'}")
    print(f"selected_provider_plugin_id: {result.selected_provider_plugin_id or 'none'}")
    print(f"selected_capability: {result.selected_capability_name or 'none'}")
    print(f"selected_risk_class: {result.selected_risk_class or 'none'}")
    permission_allowed = (
        "none" if result.permission_allowed is None else yes_no(result.permission_allowed)
    )
    print(f"permission_allowed: {permission_allowed}")
    print(f"permission_reason: {result.permission_reason or 'none'}")
    print(f"caller_active: {yes_no(result.caller_active)}")
    print(f"caller_declares_capability: {yes_no(result.caller_declares_capability)}")
    if result.providers:
        print("providers:")
        for provider in result.providers:
            print(f"  id: {provider.provider_id}")
            print(f"    plugin_id: {provider.provider_plugin_id}")
            print(f"    capability: {provider.capability_name}")
            print(f"    risk_class: {provider.risk_class}")
    else:
        print("providers: none")
    print(f"source_error_count: {result.source_error_count}")
    print(f"source_conflict_count: {result.source_conflict_count}")
    print(f"runtime_lifecycle_error: {result.runtime_lifecycle_error or 'none'}")
    print(f"runtime_activation_error: {result.runtime_activation_error or 'none'}")
    print(f"runtime_failed_import_count: {result.runtime_failed_import_count}")
    print(f"runtime_failed_entrypoint_count: {result.runtime_failed_entrypoint_count}")
    print(
        "runtime_failed_provider_validation_count: "
        f"{result.runtime_failed_provider_validation_count}"
    )
    print(f"grant_read_error: {result.grant_read_error or 'none'}")


def print_capability_binding_inspection_result(
    result: CapabilityBindingInspectionResult,
) -> None:
    print(f"Branespace home: {result.app_home}")
    if not result.binding_available:
        print("Capability binding plan: unavailable")
        print(f"reason: {capability_binding_unavailable_reason(result)}")
    else:
        print(f"Capability binding plan: {result.plan_state}")
        print(f"reason: {result.reason}")

    print(f"binding_count: {result.binding_count}")
    if result.bindings:
        print("bindings:")
        for binding in result.bindings:
            print(f"  capability: {binding.capability_name}")
            print(f"    required: {yes_no(binding.required)}")
            print(f"    requested_provider_id: {binding.requested_provider_id or 'none'}")
            print(f"    binding_state: {binding.binding_state}")
            print(f"    reason: {binding.reason}")
            print(f"    provider_count: {binding.provider_count}")
            print(f"    provider_omitted_count: {binding.provider_omitted_count}")
            print(f"    selected_provider_id: {binding.selected_provider_id or 'none'}")
            print(
                f"    selected_provider_plugin_id: {binding.selected_provider_plugin_id or 'none'}"
            )
            print(f"    selected_capability: {binding.selected_capability_name or 'none'}")
            print(f"    selected_risk_class: {binding.selected_risk_class or 'none'}")
            if binding.providers:
                print("    providers:")
                for provider in binding.providers:
                    print(f"      id: {provider.provider_id}")
                    print(f"        plugin_id: {provider.provider_plugin_id}")
                    print(f"        capability: {provider.capability_name}")
                    print(f"        risk_class: {provider.risk_class}")
            else:
                print("    providers: none")
    else:
        print("bindings: none")
    print(f"source_error_count: {result.source_error_count}")
    print(f"source_conflict_count: {result.source_conflict_count}")
    print(f"runtime_lifecycle_error: {result.runtime_lifecycle_error or 'none'}")
    print(f"runtime_activation_error: {result.runtime_activation_error or 'none'}")
    print(f"runtime_failed_import_count: {result.runtime_failed_import_count}")
    print(f"runtime_failed_entrypoint_count: {result.runtime_failed_entrypoint_count}")
    print(
        "runtime_failed_provider_validation_count: "
        f"{result.runtime_failed_provider_validation_count}"
    )


def print_capability_invocation_preflight_result(
    result: CapabilityInvocationPreflightInspectionResult,
) -> None:
    print(f"Branespace home: {result.app_home or 'none'}")
    print(f"Capability invocation preflight: {result.preflight_state}")
    print(f"reason: {capability_invocation_preflight_reason(result)}")
    print(f"command_name: {result.command_name}")
    print(f"command_origin: {result.command_origin}")
    print(f"command_allowed: {yes_no(result.command_allowed)}")
    print(f"command_reason: {result.command_reason}")
    print(f"caller_plugin_id: {result.caller_plugin_id}")
    print(f"capability: {result.capability_name}")
    print(f"requested_provider_id: {result.requested_provider_id or 'none'}")
    print(f"admission_state: {result.admission_state or 'none'}")
    print(f"admission_reason: {result.admission_reason or 'none'}")
    print(f"route_state: {result.route_state or 'none'}")
    print(f"route_reason: {result.route_reason or 'none'}")
    print(f"provider_count: {result.provider_count}")
    print(f"provider_omitted_count: {result.provider_omitted_count}")
    print(f"selected_provider_id: {result.selected_provider_id or 'none'}")
    print(f"selected_provider_plugin_id: {result.selected_provider_plugin_id or 'none'}")
    print(f"selected_capability: {result.selected_capability_name or 'none'}")
    print(f"selected_risk_class: {result.selected_risk_class or 'none'}")
    permission_allowed = (
        "none" if result.permission_allowed is None else yes_no(result.permission_allowed)
    )
    print(f"permission_allowed: {permission_allowed}")
    print(f"permission_reason: {result.permission_reason or 'none'}")
    print(f"handler_ready: {yes_no_unknown(result.handler_ready)}")
    print(
        "selected_provider_handler_registered: "
        f"{yes_no_unknown(result.selected_provider_handler_registered)}"
    )
    print(f"provider_handler_count: {result.provider_handler_count}")
    print(f"caller_active: {yes_no(result.caller_active)}")
    print(f"caller_declares_capability: {yes_no(result.caller_declares_capability)}")
    if result.providers:
        print("providers:")
        for provider in result.providers:
            print(f"  id: {provider.provider_id}")
            print(f"    plugin_id: {provider.provider_plugin_id}")
            print(f"    capability: {provider.capability_name}")
            print(f"    risk_class: {provider.risk_class}")
            print(f"    handler_registered: {yes_no(provider.handler_registered)}")
    else:
        print("providers: none")
    print(f"source_error_count: {result.source_error_count}")
    print(f"source_conflict_count: {result.source_conflict_count}")
    print(f"runtime_lifecycle_error: {result.runtime_lifecycle_error or 'none'}")
    print(f"runtime_activation_error: {result.runtime_activation_error or 'none'}")
    print(f"runtime_failed_import_count: {result.runtime_failed_import_count}")
    print(f"runtime_failed_entrypoint_count: {result.runtime_failed_entrypoint_count}")
    print(
        "runtime_failed_provider_validation_count: "
        f"{result.runtime_failed_provider_validation_count}"
    )
    print(f"grant_read_error: {result.grant_read_error or 'none'}")


def print_memory_revectorization_start_result(
    result: MemoryRevectorizationStartResult,
) -> None:
    state = sanitized_memory_revectorization_start_state(result.result_state)
    print(f"Branespace home: {sanitized_memory_revectorization_output_value(result.app_home)}")
    print(f"Memory revectorization start: {state}")
    print(f"reason: {sanitized_memory_revectorization_start_reason(state, result.result_reason)}")
    print(f"command_name: {sanitized_memory_revectorization_output_value(result.command_name)}")
    print(f"command_origin: {sanitized_memory_revectorization_output_value(result.command_origin)}")
    print(
        f"capability_name: {sanitized_memory_revectorization_output_value(result.capability_name)}"
    )
    print(
        "requested_provider_id: "
        f"{sanitized_memory_revectorization_output_value(result.requested_provider_id)}"
    )
    print(
        f"memory_scope_id: {sanitized_memory_revectorization_output_value(result.memory_scope_id)}"
    )
    print(
        "expected_settings_revision: "
        f"{sanitized_memory_revectorization_output_value(result.expected_settings_revision)}"
    )
    print(f"job_id: {sanitized_memory_revectorization_output_value(result.job_id)}")
    print(f"job_state: {sanitized_memory_revectorization_output_value(result.job_state)}")


def print_memory_revectorization_cancel_result(
    result: MemoryRevectorizationCancelResult,
) -> None:
    state = sanitized_memory_revectorization_cancel_state(result.result_state)
    print(f"Branespace home: {sanitized_memory_revectorization_output_value(result.app_home)}")
    print(f"Memory revectorization cancel: {state}")
    print(f"reason: {sanitized_memory_revectorization_cancel_reason(state, result.result_reason)}")
    print(f"command_name: {sanitized_memory_revectorization_output_value(result.command_name)}")
    print(f"command_origin: {sanitized_memory_revectorization_output_value(result.command_origin)}")
    print(
        f"capability_name: {sanitized_memory_revectorization_output_value(result.capability_name)}"
    )
    print(
        "requested_job_id: "
        f"{sanitized_memory_revectorization_output_value(result.requested_job_id)}"
    )
    print(
        "requested_provider_id: "
        f"{sanitized_memory_revectorization_output_value(result.requested_provider_id)}"
    )
    print(
        f"memory_scope_id: {sanitized_memory_revectorization_output_value(result.memory_scope_id)}"
    )
    print(f"job_id: {sanitized_memory_revectorization_output_value(result.job_id)}")
    print(f"job_state: {sanitized_memory_revectorization_output_value(result.job_state)}")
    print(
        "authorization_state: "
        f"{sanitized_memory_revectorization_output_value(result.authorization_state)}"
    )


def print_memory_revectorization_status_result(
    result: MemoryRevectorizationStatusResult,
) -> None:
    state = sanitized_memory_revectorization_status_state(result.result_state)
    print(f"Memory revectorization status: {state}")
    print(f"reason: {sanitized_memory_revectorization_status_reason(state)}")
    print(f"job_id: {sanitized_memory_revectorization_output_value(result.job_id)}")
    print(f"job_type: {sanitized_memory_revectorization_output_value(result.job_type)}")
    print(f"job_state: {sanitized_memory_revectorization_output_value(result.job_state)}")
    print(
        "memory_provider_id: "
        f"{sanitized_memory_revectorization_output_value(result.memory_provider_id)}"
    )
    print(
        "memory_provider_plugin_id: "
        f"{sanitized_memory_revectorization_output_value(result.memory_provider_plugin_id)}"
    )
    print(
        f"memory_scope_id: {sanitized_memory_revectorization_output_value(result.memory_scope_id)}"
    )
    print(
        "desired_settings_revision: "
        f"{sanitized_memory_revectorization_output_value(result.desired_settings_revision)}"
    )
    print(
        "target_embedding_provider_id: "
        f"{sanitized_memory_revectorization_output_value(result.target_embedding_provider_id)}"
    )
    print(
        "target_embedding_model_id: "
        f"{sanitized_memory_revectorization_output_value(result.target_embedding_model_id)}"
    )
    print(
        "target_vector_space_digest: "
        f"{sanitized_memory_revectorization_output_value(result.target_vector_space_digest)}"
    )
    print(
        "authorization_state: "
        f"{sanitized_memory_revectorization_output_value(result.authorization_state)}"
    )
    print(f"created_at: {sanitized_memory_revectorization_output_value(result.created_at)}")
    print(f"updated_at: {sanitized_memory_revectorization_output_value(result.updated_at)}")


def memory_revectorization_start_cli_succeeded(
    result: MemoryRevectorizationStartResult,
    *,
    status: MemoryRevectorizationStatusResult | None,
) -> bool:
    if status is not None:
        return status.result_state == "found" and status.job_state == "completed"
    return result.result_state in {"completed", "no_generation"}


def memory_revectorization_cancel_cli_succeeded(
    result: MemoryRevectorizationCancelResult,
    *,
    status: MemoryRevectorizationStatusResult | None,
) -> bool:
    if status is not None:
        return status.result_state == "found" and status.job_state in {
            "completed",
            "failed",
            "cancelled",
        }
    return result.result_state == "already_terminal" and result.job_state in {
        "completed",
        "failed",
        "cancelled",
    }


def sanitized_memory_revectorization_start_state(state: str) -> str:
    if state in {
        "queued",
        "completed",
        "no_generation",
        "input_invalid",
        "unavailable",
        "revision_conflict",
        "authority_denied",
        "conflict",
        "outcome_unknown",
    }:
        return state
    return "unavailable"


def sanitized_memory_revectorization_start_reason(state: str, reason: str) -> str:
    expected = {
        "queued": "Memory revectorization Job queued.",
        "completed": "Memory revectorization target is already active.",
        "no_generation": "Memory revectorization has no active generation.",
        "input_invalid": "Memory revectorization start input is invalid.",
        "unavailable": "Memory revectorization start is unavailable.",
        "revision_conflict": "Memory revectorization settings revision conflict.",
        "authority_denied": "Exact active model embedding authority is required.",
        "conflict": "A Memory revectorization build is already active.",
        "outcome_unknown": "Memory revectorization start outcome is unknown.",
    }[state]
    return reason if reason == expected else expected


def sanitized_memory_revectorization_cancel_state(state: str) -> str:
    if state in {
        "cancel_requested",
        "already_requested",
        "cutover_won",
        "already_terminal",
        "input_invalid",
        "unavailable",
        "outcome_unknown",
    }:
        return state
    return "unavailable"


def sanitized_memory_revectorization_cancel_reason(state: str, reason: str) -> str:
    expected = {
        "cancel_requested": "Memory revectorization cancellation requested.",
        "already_requested": "Memory revectorization cancellation was already requested.",
        "cutover_won": (
            "Memory revectorization cutover won; completion reconciliation is required."
        ),
        "already_terminal": "Memory revectorization Job is already terminal.",
        "input_invalid": "Memory revectorization cancellation input is invalid.",
        "unavailable": "Memory revectorization cancellation is unavailable.",
        "outcome_unknown": "Memory revectorization cancellation outcome is unknown.",
    }[state]
    return reason if reason == expected else expected


def sanitized_memory_revectorization_status_state(state: str) -> str:
    if state in {"found", "not_found", "input_invalid", "unavailable"}:
        return state
    return "unavailable"


def sanitized_memory_revectorization_status_reason(state: str) -> str:
    return {
        "found": "Memory revectorization status found.",
        "not_found": "Memory revectorization Job not found.",
        "input_invalid": "Memory revectorization status input is invalid.",
        "unavailable": "Memory revectorization status is unavailable.",
    }[state]


def sanitized_memory_revectorization_output_value(value: object | None) -> str:
    if value is None:
        return "none"
    rendered = str(value)
    if not rendered or rendered != rendered.strip() or not rendered.isprintable():
        return "invalid"
    return rendered


def print_local_model_inference_result(result: LocalModelInferenceInvocationResult) -> None:
    print(f"Branespace home: {result.app_home or 'none'}")
    print(f"Model inference: {result.invocation_state}")
    print(f"reason: {result.invocation_reason}")
    print(f"command_name: {result.command_name}")
    print(f"command_origin: {result.command_origin}")
    print(f"caller_plugin_id: {result.caller_plugin_id}")
    print(f"requested_provider_id: {result.requested_provider_id or 'none'}")
    print(f"selected_provider_id: {result.selected_provider_id or 'none'}")
    print(f"selected_provider_plugin_id: {result.selected_provider_plugin_id or 'none'}")
    print(f"selected_model_id: {result.selected_model_id}")
    print(f"provider_error_type: {result.provider_error_type or 'none'}")
    print(f"provider_error_reason: {result.provider_error_reason or 'none'}")
    print(f"response_error: {result.response_error or 'none'}")
    print(f"trace_state: {result.trace_state}")
    print(f"trace_reason: {result.trace_reason}")
    print(f"trace_event_id: {result.trace_event_id or 'none'}")
    print(f"trace_event_sequence: {result.trace_event_sequence or 'none'}")
    if not result.text_outputs:
        print("output_text: none")
        return
    print("output_text:")
    for text in result.text_outputs:
        print(text)


def print_agent_run_invocation_result(result: AgentRunInvocationResult) -> None:
    state = sanitized_agent_run_invocation_state(result.invocation_state)
    print(f"Branespace home: {sanitized_agent_run_output_value(result.app_home)}")
    print(f"Agent run: {state}")
    print(f"reason: {sanitized_agent_run_invocation_reason(state, result.invocation_reason)}")
    print(f"command_name: {sanitized_agent_run_output_value(result.command_name)}")
    print(f"command_origin: {sanitized_agent_run_output_value(result.command_origin)}")
    print(f"initiator_kind: {sanitized_agent_run_output_value(result.initiator_kind)}")
    print(f"initiator_id: {sanitized_agent_run_output_value(result.initiator_id)}")
    print(f"caller_plugin_id: {sanitized_agent_run_output_value(result.caller_plugin_id)}")
    print(
        "requested_agent_provider_id: "
        f"{sanitized_agent_run_output_value(result.requested_agent_provider_id)}"
    )
    print(
        "requested_model_provider_id: "
        f"{sanitized_agent_run_output_value(result.requested_model_provider_id)}"
    )
    print(f"selected_model_id: {sanitized_agent_run_output_value(result.selected_model_id)}")
    print(
        "agent_run_invocation_id: "
        f"{sanitized_agent_run_output_value(result.agent_run_invocation_id)}"
    )
    print(f"job_id: {sanitized_agent_run_output_value(result.job_id)}")
    print(f"run_id: {sanitized_agent_run_output_value(result.run_id)}")
    print(f"move_id: {sanitized_agent_run_output_value(result.move_id)}")
    print(
        "child_model_invocation_id: "
        f"{sanitized_agent_run_output_value(result.child_model_invocation_id)}"
    )
    print(f"trace_event_id: {sanitized_agent_run_output_value(result.trace_event_id)}")
    print(f"trace_event_sequence: {result.trace_event_sequence or 'none'}")
    if type(result) is MemoryAwareAgentRunInvocationResult:
        print_memory_aware_agent_run_metadata(result)
    if state != "succeeded" or result.response_envelope is None:
        print("output_text: none")
        return
    print("output_text:")
    for text in result.response_envelope.text_outputs:
        print(text)


def print_memory_aware_agent_run_metadata(result: MemoryAwareAgentRunInvocationResult) -> None:
    print(f"execution_profile: {sanitized_agent_run_output_value(result.execution_profile)}")
    print(
        "agent_provider_plugin_id: "
        f"{sanitized_agent_run_output_value(result.agent_provider_plugin_id)}"
    )
    print(
        "model_provider_plugin_id: "
        f"{sanitized_agent_run_output_value(result.model_provider_plugin_id)}"
    )
    print(f"binding_schema_id: {sanitized_agent_run_output_value(result.binding_schema_id)}")
    print(f"binding_digest: {sanitized_agent_run_output_value(result.binding_digest)}")
    print(
        "authority_scope_schema_id: "
        f"{sanitized_agent_run_output_value(result.authority_scope_schema_id)}"
    )
    print(
        f"authority_scope_digest: {sanitized_agent_run_output_value(result.authority_scope_digest)}"
    )
    print(
        "model_authority_scope_schema_id: "
        f"{sanitized_agent_run_output_value(result.model_authority_scope_schema_id)}"
    )
    print(
        "model_authority_scope_digest: "
        f"{sanitized_agent_run_output_value(result.model_authority_scope_digest)}"
    )
    print(
        "runtime_requirement_digest: "
        f"{sanitized_agent_run_output_value(result.runtime_requirement_digest)}"
    )
    print_memory_aware_agent_run_lanes("memory_recall", result.memory_recall_lanes)
    print_memory_aware_agent_run_lanes("memory_observe", result.memory_observe_lanes)


def print_memory_aware_agent_run_lanes(label: str, lanes: Sequence[object]) -> None:
    print(f"{label}_lane_count: {len(lanes)}")
    for position, lane in enumerate(lanes):
        print(f"{label}_lane_{position}_role: {sanitized_agent_run_output_value(lane.role)}")
        print(
            f"{label}_lane_{position}_provider_id: "
            f"{sanitized_agent_run_output_value(lane.provider_id)}"
        )
        print(
            f"{label}_lane_{position}_provider_plugin_id: "
            f"{sanitized_agent_run_output_value(lane.provider_plugin_id)}"
        )
        print(f"{label}_lane_{position}_ordinal: {lane.participant_ordinal}")
        print(f"{label}_lane_{position}_required: {yes_no(lane.participant_required)}")
        print(
            f"{label}_lane_{position}_memory_scope_digest: "
            f"{sanitized_agent_run_output_value(lane.memory_scope_digest)}"
        )
        print(
            f"{label}_lane_{position}_binding_digest: "
            f"{sanitized_agent_run_output_value(lane.binding_digest)}"
        )
        print(
            f"{label}_lane_{position}_authority_scope_digest: "
            f"{sanitized_agent_run_output_value(lane.authority_scope_digest)}"
        )


def print_agent_run_inspection_result(
    result: AgentRunInspectionResult,
    *,
    state: str | None = None,
) -> None:
    resolved_state = state or sanitized_agent_run_inspection_state(result.inspection_state)
    print(f"Branespace home: {sanitized_agent_run_output_value(result.app_home)}")
    print(f"Agent run inspection: {resolved_state}")
    print(
        f"reason: {sanitized_agent_run_inspection_reason(resolved_state, result.inspection_reason)}"
    )
    print(f"job_id: {sanitized_agent_run_output_value(result.job_id)}")
    print(
        "agent_run_invocation_id: "
        f"{sanitized_agent_run_output_value(result.agent_run_invocation_id)}"
    )
    print(f"run_id: {sanitized_agent_run_output_value(result.run_id)}")
    print(f"move_id: {sanitized_agent_run_output_value(result.move_id)}")
    print(
        "child_model_invocation_id: "
        f"{sanitized_agent_run_output_value(result.child_model_invocation_id)}"
    )
    print(f"job_state: {sanitized_agent_run_output_value(result.job_state)}")
    print(f"run_state: {sanitized_agent_run_output_value(result.run_state)}")
    print(f"move_state: {sanitized_agent_run_output_value(result.move_state)}")
    print(f"relation_id: {sanitized_agent_run_output_value(result.relation_id)}")
    print(f"outer_trace_event_id: {sanitized_agent_run_output_value(result.outer_trace_event_id)}")
    print(
        "failure_closure_event_id: "
        f"{sanitized_agent_run_output_value(result.failure_closure_event_id)}"
    )
    print(f"validation_error_count: {len(result.errors)}")


def sanitized_agent_run_invocation_state(state: str) -> str:
    if state in {
        "succeeded",
        "command_denied",
        "payload_invalid",
        "unavailable",
        "not_routed",
        "handler_missing",
        "admission_denied",
        "failed",
        "outcome_unknown",
    }:
        return state
    return "unavailable"


def sanitized_agent_run_invocation_reason(state: str, reason: str) -> str:
    safe_reasons = {
        "agent run completed.",
        "agent run command denied.",
        "agent run request payload is invalid.",
        "agent run home is unavailable.",
        "agent run binding is unavailable.",
        "agent run handler is unavailable.",
        "exact agent run authority is required.",
        "agent run lifecycle initialization failed.",
        "agent_lifecycle_invalid",
        "agent run durable outcome is unknown.",
        "agent run terminalization is unavailable.",
        "bound_model_cardinality_violated",
        "bound_model_not_attempted",
        "bound_model_authority_denied",
        "bound_model_request_invalid",
        "bound_model_unavailable",
        "bound_model_provenance_invalid",
        "bound_model_response_invalid",
        "bound_model_failed",
        "agent_authority_denied",
        "agent_provider_failed",
        "agent_provider_result_invalid",
        "agent_terminal_provenance_failed",
        "agent_terminalization_failed",
        "memory_aware_context_invalid",
        "memory_recall_failed",
        "memory_recall_authority_denied",
        "memory_recall_unavailable",
        "memory_selection_unavailable",
        "memory_selection_provenance_invalid",
    }
    if reason in safe_reasons:
        return reason
    return {
        "succeeded": "agent run completed.",
        "command_denied": "agent run command denied.",
        "payload_invalid": "agent run request payload is invalid.",
        "unavailable": "agent run is unavailable.",
        "not_routed": "agent run binding is unavailable.",
        "handler_missing": "agent run handler is unavailable.",
        "admission_denied": "exact agent run authority is required.",
        "failed": "agent run failed.",
        "outcome_unknown": "agent run durable outcome is unknown.",
    }[state]


def sanitized_agent_run_inspection_state(state: str) -> str:
    if state in {"interrupted", "completed", "failed", "invalid", "unavailable"}:
        return state
    return "invalid"


def sanitized_agent_run_inspection_reason(state: str, reason: str) -> str:
    safe_reasons = {
        "agent run has a canonical interrupted running state.",
        "agent run completed with canonical durable facts.",
        "database_missing",
        "database_unavailable",
        "database_incompatible",
        "agent_lifecycle_invalid",
        "agent_run_facts_unavailable",
        "bound_model_provenance_invalid",
        "bound_model_cardinality_violated",
        "bound_model_not_attempted",
        "bound_model_authority_denied",
        "bound_model_request_invalid",
        "bound_model_unavailable",
        "bound_model_response_invalid",
        "bound_model_failed",
        "agent_authority_denied",
        "agent_provider_failed",
        "agent_provider_result_invalid",
        "agent_terminal_provenance_failed",
        "agent_terminalization_failed",
        "memory_aware_context_invalid",
        "memory_recall_failed",
        "memory_recall_authority_denied",
        "memory_recall_unavailable",
        "memory_selection_unavailable",
        "memory_selection_provenance_invalid",
    }
    if reason in safe_reasons:
        return reason
    return {
        "interrupted": "agent_run_interrupted",
        "completed": "agent_run_completed",
        "failed": "agent_run_failed",
        "invalid": "agent_lifecycle_invalid",
        "unavailable": "agent_run_facts_unavailable",
    }[state]


def sanitized_agent_run_output_value(value: object | None) -> str:
    if value is None:
        return "none"
    rendered = str(value)
    if not rendered or rendered != rendered.strip() or not rendered.isprintable():
        return "invalid"
    return rendered


def print_agent_run_authority_command_result(
    result: AgentRunAuthorityCommandResult,
) -> None:
    operation = result.operation if result.operation in {"grant", "revoke"} else "unknown"
    status = result.status if result.status in {"active", "revoked"} else "unavailable"
    command_name = {
        "grant": AGENT_RUN_AUTHORITY_GRANT_COMMAND,
        "revoke": AGENT_RUN_AUTHORITY_REVOKE_COMMAND,
    }.get(operation, "unknown")
    print(f"Agent run authority {operation}: {status}")
    print(f"command_name: {command_name}")
    print(f"command_origin: {LOCAL_CLI_COMMAND_ORIGIN}")
    print(f"app_home: {sanitized_agent_run_output_value(result.app_home)}")
    print(f"caller_plugin_id: {sanitized_agent_run_output_value(result.caller_plugin_id)}")
    print(f"capability_name: {sanitized_agent_run_output_value(result.capability_name)}")
    print(f"risk_class: {sanitized_agent_run_output_value(result.risk_class)}")
    print(f"agent_provider_id: {sanitized_agent_run_output_value(result.agent_provider_id)}")
    print(
        "agent_provider_plugin_id: "
        f"{sanitized_agent_run_output_value(result.agent_provider_plugin_id)}"
    )
    print(f"model_provider_id: {sanitized_agent_run_output_value(result.model_provider_id)}")
    print(
        "model_provider_plugin_id: "
        f"{sanitized_agent_run_output_value(result.model_provider_plugin_id)}"
    )
    print(f"selected_model_id: {sanitized_agent_run_output_value(result.selected_model_id)}")
    print(f"execution_profile: {sanitized_agent_run_output_value(result.execution_profile)}")
    print(f"binding_digest: {sanitized_agent_run_output_value(result.binding_digest)}")
    print(
        "authority_scope_schema_id: "
        f"{sanitized_agent_run_output_value(result.authority_scope_schema_id)}"
    )
    print(
        f"authority_scope_digest: {sanitized_agent_run_output_value(result.authority_scope_digest)}"
    )
    print(
        "model_authority_scope_schema_id: "
        f"{sanitized_agent_run_output_value(result.model_authority_scope_schema_id)}"
    )
    print(
        "model_authority_scope_digest: "
        f"{sanitized_agent_run_output_value(result.model_authority_scope_digest)}"
    )
    if operation == "grant":
        print(f"already_granted: {yes_no(result.already_granted)}")
        print(f"reactivated: {yes_no(result.reactivated)}")
    elif operation == "revoke":
        print(f"grant_found: {yes_no(result.grant_found)}")
        print(f"already_revoked: {yes_no(result.already_revoked)}")


def print_memory_aware_agent_run_authority_result(
    result: MemoryOperationAuthorityCommandResult,
) -> None:
    operation = result.operation if result.operation in {"grant", "revoke"} else "unknown"
    status = result.status if result.status in {"active", "revoked"} else "unavailable"
    command_name = {
        "grant": MEMORY_OPERATION_AUTHORITY_GRANT_COMMAND,
        "revoke": MEMORY_OPERATION_AUTHORITY_REVOKE_COMMAND,
    }.get(operation, "unknown")
    print(f"Memory-aware agent lane authority {operation}: {status}")
    print(f"command_name: {command_name}")
    print(f"command_origin: {LOCAL_CLI_COMMAND_ORIGIN}")
    print(f"app_home: {sanitized_agent_run_output_value(result.app_home)}")
    print(f"caller_plugin_id: {sanitized_agent_run_output_value(result.caller_plugin_id)}")
    print(f"capability_name: {sanitized_agent_run_output_value(result.capability_name)}")
    print(f"risk_class: {sanitized_agent_run_output_value(result.risk_class)}")
    print(f"provider_id: {sanitized_agent_run_output_value(result.provider_id)}")
    print(f"provider_plugin_id: {sanitized_agent_run_output_value(result.provider_plugin_id)}")
    print(f"participant_ordinal: {result.participant_ordinal}")
    print(f"participant_required: {yes_no(result.participant_required)}")
    print(f"binding_schema_id: {sanitized_agent_run_output_value(result.binding_schema_id)}")
    print(f"binding_digest: {sanitized_agent_run_output_value(result.binding_digest)}")
    print(
        "authority_scope_schema_id: "
        f"{sanitized_agent_run_output_value(result.authority_scope_schema_id)}"
    )
    print(
        f"authority_scope_digest: {sanitized_agent_run_output_value(result.authority_scope_digest)}"
    )
    if operation == "grant":
        print(f"already_granted: {yes_no(result.already_granted)}")
        print(f"reactivated: {yes_no(result.reactivated)}")
    elif operation == "revoke":
        print(f"grant_found: {yes_no(result.grant_found)}")
        print(f"already_revoked: {yes_no(result.already_revoked)}")


def print_model_inference_authority_command_result(
    result: ModelInferenceAuthorityCommandResult,
) -> None:
    print(f"Model authority {result.operation}: {result.status}")
    print(f"app_home: {result.app_home or 'none'}")
    print(f"caller_plugin_id: {result.caller_plugin_id}")
    print(f"capability_name: {result.capability_name}")
    print(f"risk_class: {result.risk_class}")
    print(f"provider_id: {result.provider_id}")
    print(f"provider_plugin_id: {result.provider_plugin_id}")
    print(f"provider_class: {result.provider_class}")
    print(f"model_id: {result.model_id}")
    print(f"data_egress_class: {result.data_egress_class}")
    print(f"connection_type_id: {result.connection_type_id or 'none'}")
    print(f"authority_scope_schema_id: {result.authority_scope_schema_id}")
    print(f"authority_scope_digest: {result.authority_scope_digest}")
    if result.operation == "grant":
        print(f"already_granted: {yes_no(result.already_granted)}")
        print(f"reactivated: {yes_no(result.reactivated)}")
    elif result.operation == "revoke":
        print(f"grant_found: {yes_no(result.grant_found)}")
        print(f"already_revoked: {yes_no(result.already_revoked)}")


def print_model_embedding_authority_command_result(
    result: ModelEmbeddingAuthorityCommandResult,
) -> None:
    print(f"Model embedding authority {result.operation}: {result.status}")
    print(f"app_home: {sanitized_agent_run_output_value(result.app_home)}")
    print(f"caller_plugin_id: {sanitized_agent_run_output_value(result.caller_plugin_id)}")
    print(f"capability_name: {sanitized_agent_run_output_value(result.capability_name)}")
    print(f"risk_class: {sanitized_agent_run_output_value(result.risk_class)}")
    print(f"provider_id: {sanitized_agent_run_output_value(result.provider_id)}")
    print(f"provider_plugin_id: {sanitized_agent_run_output_value(result.provider_plugin_id)}")
    print(f"provider_class: {sanitized_agent_run_output_value(result.provider_class)}")
    print(f"model_id: {sanitized_agent_run_output_value(result.model_id)}")
    print(f"data_egress_class: {sanitized_agent_run_output_value(result.data_egress_class)}")
    print(f"connection_type_id: {sanitized_agent_run_output_value(result.connection_type_id)}")
    print(
        f"vector_space_schema_id: {sanitized_agent_run_output_value(result.vector_space_schema_id)}"
    )
    print(f"vector_space_digest: {sanitized_agent_run_output_value(result.vector_space_digest)}")
    print(
        "authority_scope_schema_id: "
        f"{sanitized_agent_run_output_value(result.authority_scope_schema_id)}"
    )
    print(
        f"authority_scope_digest: {sanitized_agent_run_output_value(result.authority_scope_digest)}"
    )
    if result.operation == "grant":
        print(f"already_granted: {yes_no(result.already_granted)}")
        print(f"reactivated: {yes_no(result.reactivated)}")
    elif result.operation == "revoke":
        print(f"grant_found: {yes_no(result.grant_found)}")
        print(f"already_revoked: {yes_no(result.already_revoked)}")


def print_model_provider_options_result(result: ModelProviderOptionsResult) -> None:
    options: list[dict[str, object]] = []
    for option in result.options:
        vector_space = option.vector_space
        options.append(
            {
                "availability": option.availability,
                "model_id": option.model_id,
                "vector_space": (
                    None
                    if vector_space is None
                    else {
                        "digest": vector_space.digest,
                        "payload": to_json_compatible(vector_space.payload),
                    }
                ),
            }
        )
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "state": result.state,
                "reason": result.reason,
                "requested_provider_id": result.requested_provider_id,
                "provider_id": result.provider_id,
                "provider_plugin_id": result.provider_plugin_id,
                "capability_name": result.capability_name,
                "provider_class": result.provider_class,
                "data_egress_class": result.data_egress_class,
                "connection_type_id": result.connection_type_id,
                "provider_artifact_digest": result.provider_artifact_digest,
                "options": options,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def plugin_settings_snapshot_to_json(
    snapshot: PluginSettingsSnapshotResult,
) -> dict[str, object]:
    return {
        "plugin_id": snapshot.plugin_id,
        "plugin_version": snapshot.plugin_version,
        "manifest_digest": snapshot.manifest_digest,
        "revision": snapshot.revision,
        "settings": to_json_compatible(snapshot.settings),
        "created_at": snapshot.created_at,
        "updated_at": snapshot.updated_at,
    }


def print_plugin_settings_snapshot(snapshot: PluginSettingsSnapshotResult) -> None:
    print(
        json.dumps(
            plugin_settings_snapshot_to_json(snapshot),
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_plugin_settings_list_result(result: PluginSettingsListResult) -> None:
    print(
        json.dumps(
            {
                "limit": result.limit,
                "returned_count": result.returned_count,
                "snapshots": [
                    plugin_settings_snapshot_to_json(snapshot) for snapshot in result.snapshots
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_plugin_settings_schema_catalog_result(
    result: PluginSettingsSchemaCatalogResult,
) -> None:
    print(
        json.dumps(
            {
                "source_roots": [str(root) for root in result.source_roots],
                "source_discovered_count": result.source_discovered_count,
                "source_error_count": result.source_error_count,
                "source_conflict_count": result.source_conflict_count,
                "source_errors": [
                    {
                        "manifest_path": error.manifest_path,
                        "message": error.message,
                    }
                    for error in result.source_errors
                ],
                "source_conflicts": [
                    {
                        "canonical_id": conflict.canonical_id,
                        "manifest_paths": list(conflict.manifest_paths),
                    }
                    for conflict in result.source_conflicts
                ],
                "declared_count": result.declared_count,
                "schemas": [
                    {
                        "plugin_id": schema.plugin_id,
                        "schema": to_json_compatible(schema.schema),
                    }
                    for schema in result.schemas
                ],
                "settings_action_count": result.settings_action_count,
                "settings_actions": [
                    {
                        "schema_id": action.schema_id,
                        "plugin_id": action.plugin_id,
                        "id": action.id,
                        "label": action.label,
                        "description": action.description,
                        "placement": action.placement,
                        "operation_contract_reference": {
                            "steward_plugin_id": (
                                action.operation_contract_reference.steward_plugin_id
                            ),
                            "contract_id": action.operation_contract_reference.contract_id,
                            "contract_digest": (
                                action.operation_contract_reference.contract_digest
                            ),
                        },
                        "host_command_name": action.host_command_name,
                    }
                    for action in result.settings_actions
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_text_message_creation_result(result: TextMessageCreationResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "command_name": result.command_name,
                "command_origin": result.command_origin,
                "content_schema_id": result.content_schema_id,
                "conversation_id": result.conversation_id,
                "message_id": result.message_id,
                "content_object_id": result.content_object_id,
                "content_size_bytes": result.content_size_bytes,
                "conversation_message_relation_id": result.conversation_message_relation_id,
                "message_content_relation_id": result.message_content_relation_id,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_text_message_append_result(result: TextMessageAppendResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "command_name": result.command_name,
                "command_origin": result.command_origin,
                "content_schema_id": result.content_schema_id,
                "conversation_id": result.conversation_id,
                "message_id": result.message_id,
                "content_object_id": result.content_object_id,
                "content_size_bytes": result.content_size_bytes,
                "conversation_message_relation_id": result.conversation_message_relation_id,
                "message_content_relation_id": result.message_content_relation_id,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_capability_result_message_append_result(
    result: CapabilityResultMessageAppendResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "command_name": result.command_name,
                "command_origin": result.command_origin,
                "content_schema_id": result.content_schema_id,
                "conversation_id": result.conversation_id,
                "message_id": result.message_id,
                "content_object_id": result.content_object_id,
                "content_size_bytes": result.content_size_bytes,
                "conversation_message_relation_id": result.conversation_message_relation_id,
                "message_content_relation_id": result.message_content_relation_id,
                "capability_result_provenance_relation_id": (
                    result.capability_result_provenance_relation_id
                ),
                "trace_event_id": result.trace_event_id,
                "trace_event_type": result.trace_event_type,
                "trace_invocation_id": result.trace_invocation_id,
                "trace_invocation_state": result.trace_invocation_state,
                "trace_capability_name": result.trace_capability_name,
                "trace_selected_provider_id": result.trace_selected_provider_id,
                "trace_selected_provider_plugin_id": (result.trace_selected_provider_plugin_id),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_model_capability_request_causality_result(
    result: ModelCapabilityRequestCausalityRecordResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "command_name": result.command_name,
                "command_origin": result.command_origin,
                "state": result.state,
                "relation_id": result.relation_id,
                "relation_type": result.relation_type,
                "relation_source_event_id": result.relation_source_event_id,
                "relation_created_at": result.relation_created_at,
                "model_invocation_event_id": result.model_invocation_event_id,
                "model_invocation_event_type": result.model_invocation_event_type,
                "model_invocation_id": result.model_invocation_id,
                "selected_provider_id": result.selected_provider_id,
                "selected_provider_plugin_id": result.selected_provider_plugin_id,
                "selected_model_id": result.selected_model_id,
                "capability_invocation_trace_event_id": (
                    result.capability_invocation_trace_event_id
                ),
                "trace_event_type": result.trace_event_type,
                "trace_invocation_id": result.trace_invocation_id,
                "trace_invocation_state": result.trace_invocation_state,
                "trace_capability_name": result.trace_capability_name,
                "trace_selected_provider_id": result.trace_selected_provider_id,
                "trace_selected_provider_plugin_id": (result.trace_selected_provider_plugin_id),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_conversation_model_turn_result(result: ConversationModelTurnResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "command_name": result.command_name,
                "command_origin": result.command_origin,
                "state": result.state,
                "reason": result.reason,
                "conversation_id": result.conversation_id,
                "user_message_id": result.user_message_id,
                "user_content_object_id": result.user_content_object_id,
                "model_invocation_id": result.model_invocation_id,
                "selected_provider_id": result.selected_provider_id,
                "selected_provider_plugin_id": result.selected_provider_plugin_id,
                "selected_model_id": result.selected_model_id,
                "terminal_event_id": result.terminal_event_id,
                "terminal_event_type": result.terminal_event_type,
                "trace_state": result.trace_state,
                "trace_event_id": result.trace_event_id,
                "model_output_message_id": result.model_output_message_id,
                "output_content_object_id": result.output_content_object_id,
                "input_provenance_relation_id": result.input_provenance_relation_id,
                "output_provenance_relation_id": result.output_provenance_relation_id,
                "output_text_blocks": list(result.output_text_blocks),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_context_bound_conversation_model_turn_result(
    result: ContextBoundConversationModelTurnResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "command_name": result.command_name,
                "command_origin": result.command_origin,
                "state": result.state,
                "reason": result.reason,
                "conversation_id": result.conversation_id,
                "selected_context_message_ids": list(result.selected_context_message_ids),
                "context_requested_message_limit": result.context_requested_message_limit,
                "context_effective_message_limit": result.context_effective_message_limit,
                "context_requested_text_character_budget": (
                    result.context_requested_text_character_budget
                ),
                "context_effective_text_character_budget": (
                    result.context_effective_text_character_budget
                ),
                "context_included_count": result.context_included_count,
                "context_omitted_count": result.context_omitted_count,
                "context_oldest_cursor": result.context_oldest_cursor,
                "context_newest_cursor": result.context_newest_cursor,
                "context_has_older": result.context_has_older,
                "submitted_message_id": result.submitted_message_id,
                "submitted_content_object_id": result.submitted_content_object_id,
                "model_invocation_id": result.model_invocation_id,
                "selected_provider_id": result.selected_provider_id,
                "selected_provider_plugin_id": result.selected_provider_plugin_id,
                "selected_model_id": result.selected_model_id,
                "terminal_event_id": result.terminal_event_id,
                "terminal_event_type": result.terminal_event_type,
                "trace_state": result.trace_state,
                "trace_event_id": result.trace_event_id,
                "model_output_message_id": result.model_output_message_id,
                "output_content_object_id": result.output_content_object_id,
                "input_provenance_relation_ids": list(result.input_provenance_relation_ids),
                "output_provenance_relation_id": result.output_provenance_relation_id,
                "output_text_blocks": list(result.output_text_blocks),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_conversation_list_result(result: ConversationListResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "limit": result.limit,
                "returned_count": result.returned_count,
                "conversations": [
                    {
                        "conversation_id": conversation.conversation_id,
                        "brane_type": conversation.brane_type,
                        "source_event_id": conversation.source_event_id,
                        "created_at": conversation.created_at,
                    }
                    for conversation in result.conversations
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def conversation_window_messages_to_json(
    messages: Sequence[ConversationWindowMessageResult],
) -> list[dict[str, object]]:
    return [
        {
            "relation_id": message.relation_id,
            "relation_type": message.relation_type,
            "source_event_id": message.source_event_id,
            "source_event_sequence": message.source_event_sequence,
            "message_id": message.message_id,
            "relation_error": message.relation_error,
            "content_object_count": message.content_object_count,
            "content_objects": [
                {
                    "relation_id": content.relation_id,
                    "relation_type": content.relation_type,
                    "source_event_id": content.source_event_id,
                    "created_at": content.created_at,
                    "object_id": content.object_id,
                    "content_state": content.content_state,
                    "size_bytes": content.size_bytes,
                    "content_error": content.content_error,
                    "content_schema_id": content.content_schema_id,
                    "text_blocks": list(content.text_blocks),
                }
                for content in message.content_objects
            ],
        }
        for message in messages
    ]


def print_local_main_conversation_result(result: LocalMainConversationResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "command_name": result.command_name,
                "command_origin": result.command_origin,
                "state": result.state,
                "database_error": result.database_error,
                "conversation_id": result.conversation_id,
                "brane_type": result.brane_type,
                "source_event_id": result.source_event_id,
                "created_at": result.created_at,
                "designation_relation_id": result.designation_relation_id,
                "relation_type": result.relation_type,
                "designation_count": result.designation_count,
                "diagnostic": result.diagnostic,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_local_main_conversation_window_result(
    result: LocalMainConversationWindowResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "state": result.state,
                "conversation_id": result.conversation_id,
                "mode": result.mode,
                "limit": result.limit,
                "before_cursor": result.before_cursor,
                "returned_count": result.returned_count,
                "oldest_cursor": result.oldest_cursor,
                "newest_cursor": result.newest_cursor,
                "has_older": result.has_older,
                "include_content": result.include_content,
                "messages": conversation_window_messages_to_json(result.messages),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_context_preview_result(result: ContextPreviewResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "command_name": result.command_name,
                "command_origin": result.command_origin,
                "database_error": result.database_error,
                "conversation_id": result.conversation_id,
                "found": result.found,
                "brane_type": result.brane_type,
                "source_event_id": result.source_event_id,
                "created_at": result.created_at,
                "type_error": result.type_error,
                "mode": result.mode,
                "requested_message_limit": result.requested_message_limit,
                "effective_message_limit": result.effective_message_limit,
                "requested_text_character_budget": result.requested_text_character_budget,
                "effective_text_character_budget": result.effective_text_character_budget,
                "fetched_count": result.fetched_count,
                "candidate_count": result.candidate_count,
                "included_count": result.included_count,
                "omitted_count": result.omitted_count,
                "oldest_cursor": result.oldest_cursor,
                "newest_cursor": result.newest_cursor,
                "has_older": result.has_older,
                "reveal_selected_text": result.reveal_selected_text,
                "messages": [
                    {
                        "relation_id": message.relation_id,
                        "relation_type": message.relation_type,
                        "source_event_id": message.source_event_id,
                        "source_event_sequence": message.source_event_sequence,
                        "message_id": message.message_id,
                        "relation_error": message.relation_error,
                        "included": message.included,
                        "omission_reason": message.omission_reason,
                        "text_character_count": message.text_character_count,
                        "content_objects": [
                            {
                                "relation_id": content.relation_id,
                                "object_id": content.object_id,
                                "content_state": content.content_state,
                                "content_schema_id": content.content_schema_id,
                                "text_block_count": content.text_block_count,
                                "text_character_count": content.text_character_count,
                                "content_error": content.content_error,
                                "text_blocks": list(content.text_blocks),
                            }
                            for content in message.content_objects
                        ],
                    }
                    for message in result.messages
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_conversation_message_window_result(result: ConversationMessageWindowResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "conversation_id": result.conversation_id,
                "found": result.found,
                "brane_type": result.brane_type,
                "source_event_id": result.source_event_id,
                "created_at": result.created_at,
                "type_error": result.type_error,
                "limit": result.limit,
                "after_cursor": result.after_cursor,
                "returned_count": result.returned_count,
                "next_cursor": result.next_cursor,
                "has_more": result.has_more,
                "include_content": result.include_content,
                "messages": conversation_window_messages_to_json(result.messages),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_conversation_inspect_result(result: ConversationInspectResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "conversation_id": result.conversation_id,
                "found": result.found,
                "brane_type": result.brane_type,
                "source_event_id": result.source_event_id,
                "created_at": result.created_at,
                "type_error": result.type_error,
                "message_count": result.message_count,
                "messages": [
                    {
                        "relation_id": message.relation_id,
                        "relation_type": message.relation_type,
                        "source_event_id": message.source_event_id,
                        "created_at": message.created_at,
                        "message_id": message.message_id,
                        "relation_error": message.relation_error,
                    }
                    for message in result.messages
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_message_inspect_result(result: MessageInspectResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "message_id": result.message_id,
                "include_content": result.include_content,
                "found": result.found,
                "brane_type": result.brane_type,
                "source_event_id": result.source_event_id,
                "created_at": result.created_at,
                "type_error": result.type_error,
                "content_object_count": result.content_object_count,
                "content_objects": [
                    {
                        "relation_id": content.relation_id,
                        "relation_type": content.relation_type,
                        "source_event_id": content.source_event_id,
                        "created_at": content.created_at,
                        "object_id": content.object_id,
                        "content_state": content.content_state,
                        "size_bytes": content.size_bytes,
                        "content_error": content.content_error,
                        "content_schema_id": content.content_schema_id,
                        "text_blocks": list(content.text_blocks),
                    }
                    for content in result.content_objects
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_message_model_provenance_result(
    result: MessageModelProvenanceInspectResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "message_id": result.message_id,
                "found": result.found,
                "brane_type": result.brane_type,
                "source_event_id": result.source_event_id,
                "created_at": result.created_at,
                "type_error": result.type_error,
                "relation_count": result.relation_count,
                "relations": [
                    provenance_relation_payload(relation) for relation in result.relations
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_model_invocation_message_links_result(
    result: ModelInvocationMessageLinksInspectResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "terminal_event_id": result.terminal_event_id,
                "terminal_event": terminal_model_invocation_event_payload(
                    result.terminal_event,
                ),
                "relation_count": result.relation_count,
                "relations": [
                    provenance_relation_payload(relation) for relation in result.relations
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_message_capability_result_provenance_result(
    result: MessageCapabilityResultProvenanceInspectResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "message_id": result.message_id,
                "found": result.found,
                "brane_type": result.brane_type,
                "source_event_id": result.source_event_id,
                "created_at": result.created_at,
                "type_error": result.type_error,
                "relation_count": result.relation_count,
                "relations": [
                    capability_result_provenance_relation_payload(relation)
                    for relation in result.relations
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_capability_invocation_message_links_result(
    result: CapabilityInvocationMessageLinksInspectResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "trace_event_id": result.trace_event_id,
                "trace_event": capability_invocation_trace_event_payload(
                    result.trace_event,
                ),
                "relation_count": result.relation_count,
                "relations": [
                    capability_result_provenance_relation_payload(relation)
                    for relation in result.relations
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_model_invocation_capability_request_links_result(
    result: ModelInvocationCapabilityRequestLinksInspectResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "model_invocation_event_id": result.model_invocation_event_id,
                "model_invocation_event": terminal_model_invocation_event_payload(
                    result.model_invocation_event,
                ),
                "relation_count": result.relation_count,
                "relations": [
                    model_capability_request_relation_payload(relation)
                    for relation in result.relations
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_capability_invocation_model_request_links_result(
    result: CapabilityInvocationModelRequestLinksInspectResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "capability_invocation_trace_event_id": (
                    result.capability_invocation_trace_event_id
                ),
                "trace_event": capability_invocation_trace_event_payload(
                    result.trace_event,
                ),
                "relation_count": result.relation_count,
                "relations": [
                    model_capability_request_relation_payload(relation)
                    for relation in result.relations
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def model_capability_request_relation_payload(
    relation: ModelCapabilityRequestCausalityRelationResult,
) -> dict[str, object]:
    return {
        "relation_id": relation.relation_id,
        "relation_type": relation.relation_type,
        "source_event_id": relation.source_event_id,
        "created_at": relation.created_at,
        "model_invocation_event_id": relation.model_invocation_event_id,
        "capability_invocation_trace_event_id": relation.capability_invocation_trace_event_id,
        "relation_error": relation.relation_error,
        "model_invocation_event": terminal_model_invocation_event_payload(
            relation.model_invocation_event,
        ),
        "trace_event": capability_invocation_trace_event_payload(
            relation.trace_event,
        ),
    }


def print_turn_step_chain_inspect_result(result: TurnStepChainInspectResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "model_invocation_event_id": result.model_invocation_event_id,
                "capability_invocation_trace_event_id": (
                    result.capability_invocation_trace_event_id
                ),
                "capability_result_message_id": result.capability_result_message_id,
                "follow_up_model_invocation_event_id": (result.follow_up_model_invocation_event_id),
                "model_invocation_event": terminal_model_invocation_event_payload(
                    result.model_invocation_event,
                ),
                "trace_event": capability_invocation_trace_event_payload(
                    result.trace_event,
                ),
                "causality_relation_count": result.causality_relation_count,
                "causality_relations": [
                    model_capability_request_relation_payload(relation)
                    for relation in result.causality_relations
                ],
                "causality_diagnostic": result.causality_diagnostic,
                "capability_result_message_relation_ids": list(
                    result.capability_result_message_relation_ids
                ),
                "capability_result_message_ids": list(result.capability_result_message_ids),
                "capability_result_message_selected": (result.capability_result_message_selected),
                "capability_result_message_diagnostic": (
                    result.capability_result_message_diagnostic
                ),
                "follow_up_model_invocation_event": (
                    None
                    if result.follow_up_model_invocation_event is None
                    else terminal_model_invocation_event_payload(
                        result.follow_up_model_invocation_event,
                    )
                ),
                "follow_up_input_relation_ids": list(result.follow_up_input_relation_ids),
                "follow_up_input_message_ids": list(result.follow_up_input_message_ids),
                "follow_up_result_input_message_ids": list(
                    result.follow_up_result_input_message_ids,
                ),
                "follow_up_diagnostic": result.follow_up_diagnostic,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def capability_result_provenance_relation_payload(
    relation: MessageCapabilityResultProvenanceRelationResult,
) -> dict[str, object]:
    return {
        "relation_id": relation.relation_id,
        "relation_type": relation.relation_type,
        "source_event_id": relation.source_event_id,
        "created_at": relation.created_at,
        "message_id": relation.message_id,
        "trace_event_id": relation.trace_event_id,
        "relation_error": relation.relation_error,
        "trace_event": capability_invocation_trace_event_payload(
            relation.trace_event,
        ),
    }


def provenance_relation_payload(
    relation: MessageModelProvenanceRelationResult,
) -> dict[str, object]:
    return {
        "relation_id": relation.relation_id,
        "relation_type": relation.relation_type,
        "source_event_id": relation.source_event_id,
        "created_at": relation.created_at,
        "message_id": relation.message_id,
        "terminal_event_id": relation.terminal_event_id,
        "relation_error": relation.relation_error,
        "terminal_event": terminal_model_invocation_event_payload(
            relation.terminal_event,
        ),
    }


def capability_invocation_trace_event_payload(
    event: CapabilityInvocationTraceInspectResult,
) -> dict[str, object]:
    return {
        "event_id": event.event_id,
        "found": event.found,
        "event_type": event.event_type,
        "sequence": event.sequence,
        "created_at": event.created_at,
        "invocation_id": event.invocation_id,
        "command_name": event.command_name,
        "command_origin": event.command_origin,
        "caller_plugin_id": event.caller_plugin_id,
        "capability_name": event.capability_name,
        "requested_provider_id": event.requested_provider_id,
        "selected_provider_id": event.selected_provider_id,
        "selected_provider_plugin_id": event.selected_provider_plugin_id,
        "selected_capability_name": event.selected_capability_name,
        "selected_risk_class": event.selected_risk_class,
        "invocation_state": event.invocation_state,
        "invocation_reason": event.invocation_reason,
        "provider_error_type": event.provider_error_type,
        "provider_error_reason": event.provider_error_reason,
        "response_error": event.response_error,
        "payload_persisted": event.payload_persisted,
        "response_data_persisted": event.response_data_persisted,
        "event_error": event.event_error,
    }


def terminal_model_invocation_event_payload(
    event: TerminalModelInvocationEventInspectResult,
) -> dict[str, object]:
    return {
        "event_id": event.event_id,
        "found": event.found,
        "event_type": event.event_type,
        "sequence": event.sequence,
        "created_at": event.created_at,
        "terminal_state": event.terminal_state,
        "caller_plugin_id": event.caller_plugin_id,
        "selected_provider_id": event.selected_provider_id,
        "selected_provider_plugin_id": event.selected_provider_plugin_id,
        "selected_model_id": event.selected_model_id,
        "request_schema_id": event.request_schema_id,
        "response_schema_id": event.response_schema_id,
        "provider_class": event.provider_class,
        "data_egress_class": event.data_egress_class,
        "connection_type_id": event.connection_type_id,
        "authority_scope_schema_id": event.authority_scope_schema_id,
        "authority_scope_digest": event.authority_scope_digest,
        "terminal_reason": event.terminal_reason,
        "event_error": event.event_error,
    }


def print_capability_provider_traced_invocation_result(
    result: CapabilityProviderTracedInvocationResult,
) -> None:
    print_capability_provider_invocation_result(result.invocation_result)
    print(f"trace_state: {result.trace_state}")
    print(f"trace_reason: {result.trace_reason}")
    print(f"trace_event_id: {result.trace_event_id or 'none'}")
    print(f"trace_event_sequence: {result.trace_event_sequence or 'none'}")


def print_capability_invocation_trace_list_result(
    result: CapabilityInvocationTraceListResult,
) -> None:
    print(f"Branespace home: {result.app_home}")
    print(f"Capability invocation traces: {len(result.traces)}")
    print(f"database_error: {result.database_error or 'none'}")
    print(f"after_sequence: {result.after_sequence}")
    print(f"limit: {result.limit}")
    print(f"returned_count: {result.returned_count}")
    print(f"invalid_trace_count: {result.invalid_trace_count}")
    if result.traces:
        print("traces:")
        for trace in result.traces:
            print(f"  - sequence: {trace.sequence}")
            print(f"    event_id: {trace.event_id}")
            print(f"    actor_id: {trace.actor_id or 'none'}")
            print(f"    source: {trace.source}")
            print(f"    created_at: {trace.created_at}")
            print(f"    schema_version: {trace.schema_version}")
            print(f"    invocation_id: {trace.invocation_id or 'none'}")
            print(f"    command_name: {trace.command_name}")
            print(f"    command_origin: {trace.command_origin}")
            if trace.caller_plugin_id is not None:
                print(f"    caller_plugin_id: {trace.caller_plugin_id}")
            else:
                assert trace.initiator is not None
                print(f"    initiator: {json.dumps(dict(trace.initiator), sort_keys=True)}")
            print(f"    capability: {trace.capability_name}")
            print(f"    requested_provider_id: {trace.requested_provider_id or 'none'}")
            print(f"    selected_provider_id: {trace.selected_provider_id or 'none'}")
            print(f"    selected_provider_plugin_id: {trace.selected_provider_plugin_id or 'none'}")
            print(f"    selected_capability: {trace.selected_capability_name or 'none'}")
            print(f"    selected_risk_class: {trace.selected_risk_class or 'none'}")
            print(f"    invocation_state: {trace.invocation_state}")
            print(f"    invocation_reason: {trace.invocation_reason}")
            print(f"    provider_error_type: {trace.provider_error_type or 'none'}")
            print(f"    provider_error_reason: {trace.provider_error_reason or 'none'}")
            print(f"    response_error: {trace.response_error or 'none'}")
            print(f"    payload_persisted: {yes_no(trace.payload_persisted)}")
            print(f"    response_data_persisted: {yes_no(trace.response_data_persisted)}")
    else:
        print("traces: none")
    if result.invalid_traces:
        print("invalid_traces:")
        for invalid_trace in result.invalid_traces:
            print(f"  - sequence: {invalid_trace.sequence}")
            print(f"    event_id: {invalid_trace.event_id}")
            print(f"    created_at: {invalid_trace.created_at}")
            print(f"    error: {invalid_trace.error}")
    else:
        print("invalid_traces: none")


def print_capability_provider_invocation_result(
    result: CapabilityProviderInvocationResult,
) -> None:
    print(f"Branespace home: {result.app_home or 'none'}")
    print(f"Capability invocation: {result.invocation_state}")
    print(f"reason: {result.invocation_reason}")
    print(f"command_name: {result.command_name}")
    print(f"command_origin: {result.command_origin}")
    print(f"command_allowed: {yes_no(result.command_allowed)}")
    print(f"command_reason: {result.command_reason}")
    print(f"caller_plugin_id: {result.caller_plugin_id}")
    print(f"capability: {result.capability_name}")
    print(f"requested_provider_id: {result.requested_provider_id or 'none'}")
    selected = capability_invocation_selected_metadata(result)
    print(f"selected_provider_id: {selected['selected_provider_id'] or 'none'}")
    print(f"selected_provider_plugin_id: {selected['selected_provider_plugin_id'] or 'none'}")
    print(f"selected_capability: {selected['selected_capability_name'] or 'none'}")
    print(f"selected_risk_class: {selected['selected_risk_class'] or 'none'}")
    print(f"provider_error_type: {result.provider_error_type or 'none'}")
    print(f"provider_error_reason: {result.provider_error_reason or 'none'}")
    print(f"response_error: {result.response_error or 'none'}")
    print(f"response_data_json: {response_data_json(result)}")


def capability_invocation_selected_metadata(
    result: CapabilityProviderInvocationResult,
) -> dict[str, str | None]:
    request = result.request_envelope
    if request is not None:
        return {
            "selected_provider_id": getattr(request, "selected_provider_id", None),
            "selected_provider_plugin_id": getattr(
                request,
                "selected_provider_plugin_id",
                None,
            ),
            "selected_capability_name": getattr(request, "selected_capability_name", None),
            "selected_risk_class": getattr(request, "selected_risk_class", None),
        }

    preflight = getattr(result.preparation, "preflight", None)
    return {
        "selected_provider_id": getattr(preflight, "selected_provider_id", None),
        "selected_provider_plugin_id": getattr(
            preflight,
            "selected_provider_plugin_id",
            None,
        ),
        "selected_capability_name": getattr(preflight, "selected_capability_name", None),
        "selected_risk_class": getattr(preflight, "selected_risk_class", None),
    }


def response_data_json(result: CapabilityProviderInvocationResult) -> str:
    if result.response_envelope is None:
        return "none"
    data = to_json_compatible(result.response_envelope.data)
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def capability_invocation_preflight_reason(
    result: CapabilityInvocationPreflightInspectionResult,
) -> str:
    if result.preflight_state == "command_denied":
        return result.preflight_reason
    if result.database_error is not None:
        return f"database unavailable ({result.database_error})"
    if result.source_error_count > 0 or result.source_conflict_count > 0:
        return (
            "source discovery unavailable "
            f"(source_error_count={result.source_error_count}, "
            f"source_conflict_count={result.source_conflict_count})"
        )
    if result.runtime_lifecycle_error is not None:
        return f"runtime lifecycle unavailable ({result.runtime_lifecycle_error})"
    if result.runtime_activation_error is not None:
        return f"runtime activation unavailable ({result.runtime_activation_error})"
    if (
        result.runtime_failed_import_count
        + result.runtime_failed_entrypoint_count
        + result.runtime_failed_provider_validation_count
    ) > 0:
        return (
            "runtime loading unavailable "
            f"(failed_import_count={result.runtime_failed_import_count}, "
            f"failed_entrypoint_count={result.runtime_failed_entrypoint_count}, "
            "failed_provider_validation_count="
            f"{result.runtime_failed_provider_validation_count})"
        )
    if result.grant_read_error is not None:
        return f"permission grants unavailable ({result.grant_read_error})"
    return result.preflight_reason


def capability_admission_unavailable_reason(
    result: CapabilityAdmissionInspectionResult,
) -> str:
    if result.database_error is not None:
        return f"database unavailable ({result.database_error})"
    if result.source_error_count > 0 or result.source_conflict_count > 0:
        return (
            "source discovery unavailable "
            f"(source_error_count={result.source_error_count}, "
            f"source_conflict_count={result.source_conflict_count})"
        )
    if result.runtime_lifecycle_error is not None:
        return f"runtime lifecycle unavailable ({result.runtime_lifecycle_error})"
    if result.runtime_activation_error is not None:
        return f"runtime activation unavailable ({result.runtime_activation_error})"
    if (
        result.runtime_failed_import_count
        + result.runtime_failed_entrypoint_count
        + result.runtime_failed_provider_validation_count
    ) > 0:
        return (
            "runtime loading unavailable "
            f"(failed_import_count={result.runtime_failed_import_count}, "
            f"failed_entrypoint_count={result.runtime_failed_entrypoint_count}, "
            "failed_provider_validation_count="
            f"{result.runtime_failed_provider_validation_count})"
        )
    if result.grant_read_error is not None:
        return f"permission grants unavailable ({result.grant_read_error})"
    return "admission unavailable"


def capability_binding_unavailable_reason(
    result: CapabilityBindingInspectionResult,
) -> str:
    if result.database_error is not None:
        return f"database unavailable ({result.database_error})"
    if result.source_error_count > 0 or result.source_conflict_count > 0:
        return (
            "source discovery unavailable "
            f"(source_error_count={result.source_error_count}, "
            f"source_conflict_count={result.source_conflict_count})"
        )
    if result.runtime_lifecycle_error is not None:
        return f"runtime lifecycle unavailable ({result.runtime_lifecycle_error})"
    if result.runtime_activation_error is not None:
        return f"runtime activation unavailable ({result.runtime_activation_error})"
    if (
        result.runtime_failed_import_count
        + result.runtime_failed_entrypoint_count
        + result.runtime_failed_provider_validation_count
    ) > 0:
        return (
            "runtime loading unavailable "
            f"(failed_import_count={result.runtime_failed_import_count}, "
            f"failed_entrypoint_count={result.runtime_failed_entrypoint_count}, "
            "failed_provider_validation_count="
            f"{result.runtime_failed_provider_validation_count})"
        )
    return "binding unavailable"


def print_capability_route_inspection_result(
    result: CapabilityRouteInspectionResult,
) -> None:
    print(f"Branespace home: {result.app_home}")
    if not result.route_available:
        print("Capability route: unavailable")
        print(f"reason: {capability_route_unavailable_reason(result)}")
    else:
        print(f"Capability route: {result.route_state}")
        print(f"reason: {result.reason}")

    print(f"capability: {result.capability_name}")
    print(f"requested_provider_id: {result.requested_provider_id or 'none'}")
    print(f"provider_count: {result.provider_count}")
    print(f"provider_omitted_count: {result.provider_omitted_count}")
    print(f"selected_provider_id: {result.selected_provider_id or 'none'}")
    print(f"selected_provider_plugin_id: {result.selected_provider_plugin_id or 'none'}")
    print(f"selected_capability: {result.selected_capability_name or 'none'}")
    print(f"selected_risk_class: {result.selected_risk_class or 'none'}")
    if result.providers:
        print("providers:")
        for provider in result.providers:
            print(f"  id: {provider.provider_id}")
            print(f"    plugin_id: {provider.provider_plugin_id}")
            print(f"    capability: {provider.capability_name}")
            print(f"    risk_class: {provider.risk_class}")
    else:
        print("providers: none")
    print(f"source_error_count: {result.source_error_count}")
    print(f"source_conflict_count: {result.source_conflict_count}")
    print(f"runtime_lifecycle_error: {result.runtime_lifecycle_error or 'none'}")
    print(f"runtime_activation_error: {result.runtime_activation_error or 'none'}")
    print(f"runtime_failed_import_count: {result.runtime_failed_import_count}")
    print(f"runtime_failed_entrypoint_count: {result.runtime_failed_entrypoint_count}")
    print(
        "runtime_failed_provider_validation_count: "
        f"{result.runtime_failed_provider_validation_count}"
    )


def capability_route_unavailable_reason(
    result: CapabilityRouteInspectionResult,
) -> str:
    if result.database_error is not None:
        return f"database unavailable ({result.database_error})"
    if result.source_error_count > 0 or result.source_conflict_count > 0:
        return (
            "source discovery unavailable "
            f"(source_error_count={result.source_error_count}, "
            f"source_conflict_count={result.source_conflict_count})"
        )
    if result.runtime_lifecycle_error is not None:
        return f"runtime lifecycle unavailable ({result.runtime_lifecycle_error})"
    if result.runtime_activation_error is not None:
        return f"runtime activation unavailable ({result.runtime_activation_error})"
    if (
        result.runtime_failed_import_count
        + result.runtime_failed_entrypoint_count
        + result.runtime_failed_provider_validation_count
    ) > 0:
        return (
            "runtime loading unavailable "
            f"(failed_import_count={result.runtime_failed_import_count}, "
            f"failed_entrypoint_count={result.runtime_failed_entrypoint_count}, "
            "failed_provider_validation_count="
            f"{result.runtime_failed_provider_validation_count})"
        )
    return "route unavailable"


def yes_no(value: bool) -> str:
    return "yes" if value else "no"


def yes_no_unknown(value: bool | None) -> str:
    return "unknown" if value is None else yes_no(value)


def print_plugin_lifecycle_change_result(result: PluginLifecycleChangeResult) -> None:
    print(f"name: {result.name}")
    print(f"version: {result.version}")
    print(f"state: {result.state}")
    enabled = "yes" if result.enabled else "no"
    print(f"enabled: {enabled}")
    print("activated: no")
    print("runtime_loaded: no")


def print_plugin_activation_result(result: PluginActivationCommandResult) -> None:
    if result.activated and result.already_activated:
        print(f"Plugin already activated: {result.plugin_id}")
    elif result.activated:
        print(f"Activated plugin: {result.plugin_id}")
    else:
        print(f"Plugin activation failed: {result.plugin_id}")
    print(f"name: {result.name}")
    print(f"version: {result.version}")
    activated = "yes" if result.activated else "no"
    print(f"activated: {activated}")
    print("runtime_loaded: no")
    print(f"manifest: {result.manifest_path or 'none'}")
    print(f"manifest_digest: {result.manifest_digest or 'none'}")
    print(f"runtime_artifact_revision: {result.runtime_artifact_revision or 'none'}")
    if result.failure_code is not None:
        print(f"failure_code: {result.failure_code}")
    if result.failure_detail is not None:
        print(f"failure_detail: {result.failure_detail}")


def print_plugin_preflight_result(result: PluginPreflightResult) -> None:
    print(f"Branespace home: {result.app_home}")
    if result.source_roots:
        print("Plugin source roots:")
        for source_root in result.source_roots:
            print(f"  - {source_root}")
    else:
        print("Plugin source roots: none")

    print(
        "Source manifests: "
        f"{result.source_discovered_count} discovered, "
        f"{result.source_error_count} invalid, "
        f"{result.source_conflict_count} conflicts"
    )
    for error in result.source_errors:
        print(f"  invalid: {error.manifest_path} ({error.message})")
    for conflict in result.source_conflicts:
        print(f"  conflict: {conflict.canonical_id}")
        for manifest_path in conflict.manifest_paths:
            print(f"    - {manifest_path}")

    if result.lifecycle_error is None:
        print(
            "Lifecycle registry: "
            f"{result.lifecycle_record_count} durable {record_word(result.lifecycle_record_count)}"
        )
        print(
            "Activation preflight: "
            f"{result.eligible_count} eligible, "
            f"{result.blocked_count} blocked, "
            f"{result.skipped_count} skipped"
        )
    else:
        print(f"Lifecycle registry: unavailable ({result.lifecycle_error})")
        print(f"Activation preflight: unavailable ({result.lifecycle_error})")
        return

    if not result.entries:
        print("No durable plugins found.")
        return

    print("Plugins:")
    for entry in result.entries:
        print_plugin_preflight_entry(entry)


def print_plugin_preflight_entry(entry: PluginPreflightEntry) -> None:
    print(entry.plugin_id)
    print(f"  name: {entry.name}")
    print(f"  lifecycle_state: {entry.lifecycle_state}")
    print(f"  lifecycle_version: {entry.lifecycle_version}")
    print(f"  preflight: {entry.preflight_state}")
    manifest_version = entry.manifest_version or "none"
    manifest_path = entry.manifest_path or "none"
    print(f"  manifest_version: {manifest_version}")
    print(f"  manifest: {manifest_path}")
    if entry.blockers:
        print("  blockers:")
        for blocker in entry.blockers:
            print(f"    - {blocker.code}: {blocker.detail}")


def print_plugin_entry(entry: PluginListEntry) -> None:
    print(entry.plugin_id)
    print(f"  name: {entry.name}")
    print(f"  version: {entry.version}")
    if entry.source_discovered:
        print("  source: discovered")
        print(f"  manifest: {entry.manifest_path}")
    else:
        print("  source: not discovered")

    if entry.installed is None:
        print("  installed: unavailable")
        print("  enabled: unavailable")
    elif not entry.installed:
        print("  installed: no")
        print("  enabled: no")
    else:
        print("  installed: yes")
        print(f"  lifecycle_state: {entry.lifecycle_state}")
        enabled = "yes" if entry.enabled else "no"
        print(f"  enabled: {enabled}")

    activated = "yes" if entry.activated else "no"
    runtime_loaded = "yes" if entry.runtime_loaded else "no"
    print(f"  activated: {activated}")
    print(f"  runtime_loaded: {runtime_loaded}")


def record_word(count: int) -> str:
    return "record" if count == 1 else "records"


def main(argv: Sequence[str] | None = None) -> int:
    resolved_argv = tuple(sys.argv[1:] if argv is None else argv)
    args = parse_args(resolved_argv)
    return args.func(args)
