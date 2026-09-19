from __future__ import annotations

import json

from branespace.app.cli.presenters.rendering_values import (
    format_cli_value,
    print_json_map,
    record_word,
    yes_no,
)
from branespace.app.services.extensions.management.lifecycle import (
    PluginActivationCommandResult,
    PluginLifecycleChangeResult,
    PluginListEntry,
    PluginPreflightEntry,
    PluginPreflightResult,
)
from branespace.app.services.extensions.management.settings import (
    PluginSettingsListResult,
    PluginSettingsSnapshotResult,
)
from branespace.app.services.extensions.management.settings_schemas import (
    PluginSettingsSchemaCatalogResult,
)
from branespace.app.services.governance.connections import (
    ConnectionCommandResult,
    ConnectionDefaultResult,
    ConnectionInspectResult,
    ConnectionListResult,
    ConnectionOnboardingResult,
    ConnectionRecordResult,
)
from branespace.app.services.governance.secrets import SecretCommandResult
from branespace.kernel.domain.substrate.json_values import to_json_compatible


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
