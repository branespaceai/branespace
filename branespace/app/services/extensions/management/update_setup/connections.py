"""Inspect saved connection prerequisites without secrets, repair, or provider calls."""

from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    ConnectionContractResolutionError,
    resolve_activated_connection_type,
    validate_connection_settings_against_schema,
)
from branespace.app.services.governance.connections.lifecycle.queries import list_connections
from branespace.kernel.domain.substrate.connections import (
    ConnectionValidationError,
    validate_secret_ref_map,
)

from .contracts import item


def inspect_connection_setup(home, roots, plugins, updated_plugin_ids, *, storage_provider):
    rows = []
    # An unavailable inventory must fail inspection, never imply no pending setup.
    for record in list_connections(storage_provider=storage_provider, home=home).connections:
        owner = plugins.get(record.declaring_plugin_id)
        if (
            record.status != "active"
            or owner is None
            or not owner.activated
            or updated_plugin_ids
            and record.declaring_plugin_id not in updated_plugin_ids
        ):
            continue
        state, reason = "ready", None
        try:
            declaration = resolve_activated_connection_type(
                home, roots, record.connection_type_id, storage_provider=storage_provider
            )
            if declaration.plugin_id != record.declaring_plugin_id:
                state, reason = "unavailable", "connection_owner_unavailable"
            elif declaration.digest != record.connection_type_digest:
                state, reason = "connection_review", "connection_definition_changed"
            else:
                try:
                    validate_connection_settings_against_schema(
                        record.settings, declaration.settings_schema
                    )
                    validate_secret_ref_map(
                        record.secret_refs,
                        required_names=declaration.required_secret_names,
                        allowed_names=declaration.allowed_secret_names,
                    )
                except ConnectionContractResolutionError, ConnectionValidationError:
                    state, reason = "connection_review", "connection_settings_incomplete"
        except Exception:
            state, reason = "unavailable", "connection_owner_unavailable"
        rows.append(
            item(
                "connection",
                record.connection_id,
                record.display_name,
                state,
                (record.declaring_plugin_id,),
                reason=reason,
                plugin_id=record.declaring_plugin_id,
                connection_id=record.connection_id,
                connection_type_id=record.connection_type_id,
            )
        )
    return tuple(rows)
