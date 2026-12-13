from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from branespace.app.cli.presenters.rendering_admin import (
    print_connection_command_result,
    print_connection_default_result,
    print_connection_inspect_result,
    print_connection_list_result,
    print_connection_onboarding_result,
    print_plugin_activation_result,
    print_plugin_entry,
    print_plugin_lifecycle_change_result,
    print_plugin_preflight_result,
    print_plugin_settings_list_result,
    print_plugin_settings_schema_catalog_result,
    print_plugin_settings_snapshot,
    print_secret_command_result,
)
from branespace.app.cli.presenters.rendering_values import record_word
from branespace.app.services.extensions.management.lifecycle import (
    PluginActivationCommandError,
    PluginInstallError,
    PluginLifecycleChangeError,
)
from branespace.app.services.extensions.management.settings import (
    PluginSettingsCommandError,
    PluginSettingsQueryError,
)
from branespace.app.services.extensions.management.settings_schemas import (
    list_plugin_settings_schemas,
)
from branespace.app.services.governance.connections import (
    ConnectionCommandError,
    ConnectionQueryError,
)
from branespace.app.services.governance.connections.lifecycle.composition import (
    ConnectionCommandService,
)
from branespace.app.services.governance.secrets import (
    SecretCommandError,
)
from branespace.app.services.governance.secrets.composition import LocalSecretCommandService
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
    TransactionOutcomeUnknownError,
)

CommandHandler = Callable[[argparse.Namespace], int]
ParserArgumentAdder = Callable[[argparse.ArgumentParser], None]
_PLUGIN_STORAGE_ERRORS = (
    ConversationStorageError,
    PluginConfigurationStorageError,
    TransactionError,
)


def register_admin_parsers(
    subcommands: Any,
    *,
    add_home_argument: ParserArgumentAdder,
    add_plugin_source_roots_argument: ParserArgumentAdder,
    run_plugins_list: CommandHandler,
    run_plugins_preflight: CommandHandler,
    run_plugins_activate: CommandHandler,
    run_plugins_install: CommandHandler,
    run_plugins_enable: CommandHandler,
    run_plugins_disable: CommandHandler,
    run_plugin_settings_list: CommandHandler,
    run_plugin_settings_read: CommandHandler,
    run_plugin_settings_replace: CommandHandler,
    run_plugin_settings_schemas: CommandHandler,
    run_secrets_store: CommandHandler,
    run_secrets_update: CommandHandler,
    run_secrets_delete: CommandHandler,
    run_connections_create: CommandHandler,
    run_connections_onboard: CommandHandler,
    run_connections_update: CommandHandler,
    run_connections_disable: CommandHandler,
    run_connections_delete: CommandHandler,
    run_connections_default_set: CommandHandler,
    run_connections_list: CommandHandler,
    run_connections_inspect: CommandHandler,
) -> None:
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
    from branespace.app.cli.commands.common.oauth_authorizations import (
        register_oauth_authorization_parsers,
    )
    from branespace.app.cli.commands.common.oauth_clients import register_oauth_client_parsers

    register_oauth_client_parsers(
        connection_subcommands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
    )
    register_oauth_authorization_parsers(
        connection_subcommands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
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


def plugin_source_roots_from_args(
    args: argparse.Namespace, *, storage_provider=None
) -> tuple[Path, ...]:
    roots = tuple(args.plugin_source_roots or ())
    from branespace.bootstrap.home.paths import resolve_home

    home = resolve_home(args.home)
    if not (home / "data" / "registry-acquisition").exists():
        return roots
    from branespace.app.services.extensions.management.persistence.storage import (
        plugin_configuration_storage_scope,
    )
    from branespace.app.services.extensions.registry_acquisition.sources import (
        acquired_source_roots,
    )

    with plugin_configuration_storage_scope(home, storage_provider) as provider:
        return tuple(acquired_source_roots(home, roots, storage_provider=provider))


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


def run_plugins_list(args: argparse.Namespace, *, command: Callable) -> int:
    result = command(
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


def run_plugins_preflight(args: argparse.Namespace, *, command: Callable) -> int:
    result = command(
        home=args.home,
        plugin_source_roots=plugin_source_roots_from_args(args),
    )

    print_plugin_preflight_result(result)
    return 0


def run_plugins_install(args: argparse.Namespace, *, command: Callable) -> int:
    try:
        result = command(
            home=args.home,
            plugin_id=args.plugin_id,
            plugin_source_roots=plugin_source_roots_from_args(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
    except (PluginInstallError, *_PLUGIN_STORAGE_ERRORS) as exc:
        return _plugin_command_error(exc)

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


def run_plugins_activate(args: argparse.Namespace, *, command: Callable) -> int:
    try:
        result = command(
            home=args.home,
            plugin_id=args.plugin_id,
            plugin_source_roots=plugin_source_roots_from_args(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
    except (PluginActivationCommandError, *_PLUGIN_STORAGE_ERRORS) as exc:
        return _plugin_command_error(exc)

    print_plugin_activation_result(result)
    return 0 if result.activated else 1


def run_plugins_enable(args: argparse.Namespace, *, command: Callable) -> int:
    try:
        result = command(
            home=args.home,
            plugin_id=args.plugin_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
    except (PluginLifecycleChangeError, *_PLUGIN_STORAGE_ERRORS) as exc:
        return _plugin_command_error(exc)

    if result.changed:
        print(f"Enabled plugin: {result.plugin_id}")
    else:
        print(f"Plugin already enabled: {result.plugin_id}")
    print_plugin_lifecycle_change_result(result)
    return 0


def run_plugins_disable(args: argparse.Namespace, *, command: Callable) -> int:
    try:
        result = command(
            home=args.home,
            plugin_id=args.plugin_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
    except (PluginLifecycleChangeError, *_PLUGIN_STORAGE_ERRORS) as exc:
        return _plugin_command_error(exc)

    if result.changed:
        print(f"Disabled plugin: {result.plugin_id}")
    else:
        print(f"Plugin already disabled: {result.plugin_id}")
    print_plugin_lifecycle_change_result(result)
    return 0


def _plugin_command_error(error: Exception) -> int:
    if isinstance(error, TransactionOutcomeUnknownError):
        message = "Plugin command outcome is unconfirmed; inspect its state before retrying."
    elif isinstance(error, _PLUGIN_STORAGE_ERRORS):
        message = "Plugin storage is unavailable or inconsistent."
    else:
        message = str(error)
    print(message, file=sys.stderr)
    return 1


def run_plugin_settings_list(args: argparse.Namespace, *, command: Callable) -> int:
    try:
        result = command(home=args.home)
    except (PluginSettingsQueryError, ValueError, *_PLUGIN_STORAGE_ERRORS) as exc:
        return _plugin_command_error(exc)

    print_plugin_settings_list_result(result)
    return 0


def run_plugin_settings_read(args: argparse.Namespace, *, command: Callable) -> int:
    try:
        result = command(
            home=args.home,
            plugin_id=args.plugin_id,
        )
    except (PluginSettingsQueryError, ValueError, *_PLUGIN_STORAGE_ERRORS) as exc:
        return _plugin_command_error(exc)

    print_plugin_settings_snapshot(result.snapshot)
    return 0


def run_plugin_settings_replace(args: argparse.Namespace, *, command: Callable) -> int:
    try:
        settings = read_json_object_from_stdin(label="settings-json-stdin")
        result = command(
            home=args.home,
            plugin_source_roots=plugin_source_roots_from_args(args),
            plugin_id=args.plugin_id,
            settings=settings,
            expected_revision=args.expected_revision,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (PluginSettingsCommandError, ValueError, *_PLUGIN_STORAGE_ERRORS) as exc:
        return _plugin_command_error(exc)

    print_plugin_settings_snapshot(result)
    return 0


def run_plugin_settings_schemas(args: argparse.Namespace) -> int:
    result = list_plugin_settings_schemas(
        plugin_source_roots=tuple(args.plugin_source_roots or ()),
    )
    print_plugin_settings_schema_catalog_result(result)
    return 0


def run_secrets_store(
    args: argparse.Namespace,
    *,
    secrets: LocalSecretCommandService,
) -> int:
    try:
        result = secrets.store(
            home=args.home,
            secret_ref=args.secret_ref,
            secret_value=read_secret_value_from_stdin(),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (SecretCommandError, CoreStorageUnavailable, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_secret_command_result(result, action="stored")
    return 0


def run_secrets_update(
    args: argparse.Namespace,
    *,
    secrets: LocalSecretCommandService,
) -> int:
    try:
        result = secrets.update(
            home=args.home,
            secret_ref=args.secret_ref,
            secret_value=read_secret_value_from_stdin(),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (SecretCommandError, CoreStorageUnavailable, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_secret_command_result(result, action="updated")
    return 0


def run_secrets_delete(
    args: argparse.Namespace,
    *,
    secrets: LocalSecretCommandService,
) -> int:
    try:
        result = secrets.delete(
            home=args.home,
            secret_ref=args.secret_ref,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except (SecretCommandError, CoreStorageUnavailable, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_secret_command_result(result, action="deleted")
    return 0


def run_connections_create(
    args: argparse.Namespace, *, connections: ConnectionCommandService
) -> int:
    try:
        settings = parse_json_object_argument(args.settings_json, label="settings-json")
        secret_refs = parse_json_object_argument(args.secret_refs_json, label="secret-refs-json")
        result = connections.create(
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


def run_connections_onboard(
    args: argparse.Namespace,
    *,
    secrets: LocalSecretCommandService,
) -> int:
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
        result = secrets.onboard_connection(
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
    except (ConnectionCommandError, SecretCommandError, CoreStorageUnavailable, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_connection_onboarding_result(result)
    return 0


def run_connections_update(
    args: argparse.Namespace, *, connections: ConnectionCommandService
) -> int:
    try:
        settings = parse_json_object_argument(args.settings_json, label="settings-json")
        secret_refs = parse_json_object_argument(args.secret_refs_json, label="secret-refs-json")
        result = connections.update(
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


def run_connections_disable(
    args: argparse.Namespace, *, connections: ConnectionCommandService
) -> int:
    try:
        result = connections.disable(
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


def run_connections_delete(
    args: argparse.Namespace, *, connections: ConnectionCommandService
) -> int:
    try:
        result = connections.delete(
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


def run_connections_default_set(
    args: argparse.Namespace, *, connections: ConnectionCommandService
) -> int:
    try:
        result = connections.set_default(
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


def run_connections_list(args: argparse.Namespace, *, connections: ConnectionCommandService) -> int:
    try:
        result = connections.list(home=args.home)
    except (ConnectionQueryError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_connection_list_result(result)
    return 0


def run_connections_inspect(
    args: argparse.Namespace, *, connections: ConnectionCommandService
) -> int:
    try:
        result = connections.inspect(home=args.home, connection_id=args.connection_id)
    except (ConnectionQueryError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_connection_inspect_result(result)
    return 0
