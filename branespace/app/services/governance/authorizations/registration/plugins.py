"""Inert owning-plugin registration admission; no runtime loading or remote effects."""

from __future__ import annotations

from urllib.parse import urlsplit
from uuid import uuid4

from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.governance.connections.oauth_registrations import (
    SQLiteAuthorizationRegistrationStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    currently_activated_plugin_manifests,
)
from branespace.kernel.services.extensions.plugins.activation import (
    activation_statuses_from_events,
    manifest_contract_digest,
)
from branespace.kernel.services.extensions.plugins.connection_type_catalog import (
    connection_type_digest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_CLIENT_REGISTRATION_SCHEMA_ID,
    STANDARD_OAUTH_AUTHORIZATION_PROFILE,
    OAuthClientRegistration,
    OAuthClientRegistrationDeclaration,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    value_digest,
)


class PluginRegistrationUnavailable(ValueError):
    def __init__(self):
        super().__init__("plugin_registration_unavailable")


def validate_plugin_registration_declarations(manifest):
    """Validate the finite profile before activation; parsing grants no authority."""
    if not manifest.connection_authorization_declarations:
        return ()
    # Keep activation's inert admission importable without the mounted-runtime
    # setup coordinator. That coordinator also inspects lifecycle composition.
    from branespace.app.services.governance.authorizations.registration.clients import (
        oauth_callback_uri,
    )

    try:
        declarations = tuple(
            OAuthClientRegistrationDeclaration(value)
            for value in manifest.connection_authorization_declarations
        )
        seen = set()
        for declaration in declarations:
            value = declaration.payload
            if value["declaration_id"] in seen:
                raise PluginRegistrationUnavailable
            seen.add(value["declaration_id"])
            connection_types = tuple(
                item for item in manifest.connection_types if item.id == value["connection_type_id"]
            )
            if (
                value["declaring_plugin_id"] != manifest.id
                or value["release_coordinate"] != manifest.version
                or len(connection_types) != 1
                or value["connection_type_declaration_digest"]
                != connection_type_digest(connection_types[0])
                or value["authorization_profile_digest"]
                != STANDARD_OAUTH_AUTHORIZATION_PROFILE.digest
                or value["callback_uri"] != oauth_callback_uri(urlsplit(value["callback_uri"]).port)
            ):
                raise PluginRegistrationUnavailable
            connection_type = connection_types[0]
            field, requirement = value["endpoint_setting_field"], value["client_secret_requirement"]
            schema = connection_type.settings_schema
            endpoint = schema.get("properties", {}).get(field, {})
            if (
                field not in schema.get("required", ())
                or field in connection_type.secret_requirements
                or endpoint.get("type") != "string"
                or type(endpoint.get("maxLength")) is not int
                or not 1 <= endpoint["maxLength"] <= 2048
                or set(connection_type.secret_requirements)
                != (set() if requirement is None else {requirement})
            ):
                raise PluginRegistrationUnavailable
        return declarations
    except Exception:
        raise PluginRegistrationUnavailable from None


def plugin_registration_slot(manifest, declaration):
    return value_digest(
        "connection.authorization.oauth.client_registration.slot.v1",
        {
            "origin_class": "plugin_declaration",
            "declaring_plugin_id": manifest.id,
            "connection_type_id": declaration.payload["connection_type_id"],
            "declaration_id": declaration.payload["declaration_id"],
        },
    )


def registration_from_declaration(manifest, declaration, registration_id):
    """Derive downstream provenance, keeping the declaration preimage acyclic."""
    value = declaration.payload
    origin = {
        "origin_class": "plugin_declaration",
        "declaring_plugin_id": manifest.id,
        "release_coordinate": manifest.version,
        "activated_manifest_digest": manifest_contract_digest(manifest),
        "declaration_id": value["declaration_id"],
        "declaration_digest": declaration.digest,
    }
    return OAuthClientRegistration(
        {
            **{
                key: item
                for key, item in value.items()
                if key
                not in {
                    "schema_id",
                    "declaration_id",
                    "declaring_plugin_id",
                    "release_coordinate",
                }
            },
            "schema_id": OAUTH_CLIENT_REGISTRATION_SCHEMA_ID,
            "registration_id": registration_id,
            "origin": origin,
            "slot_digest": plugin_registration_slot(manifest, declaration),
        }
    )


def current_registration_manifest(
    *,
    database,
    plugin_source_roots,
    plugin_id,
    expected_runtime_artifact_revision=None,
):
    """Use canonical lifecycle and exact fresh inert source; never readmit on inspection."""
    discovery = discover_source_plugins(plugin_source_roots)
    if any(item.canonical_id == plugin_id for item in discovery.conflicts):
        raise PluginRegistrationUnavailable
    activated = currently_activated_plugin_manifests(
        lifecycle_records=SQLitePluginLifecycleStore(database).list_records(),
        activation_candidates=discover_activation_manifest_candidates(discovery),
        activation_statuses=activation_statuses_from_events(
            SQLiteEventStore(database).list_events_by_type(
                event_types=(
                    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                )
            ),
        ),
    )
    return _registration_manifest_from_activated(
        activated, plugin_id, expected_runtime_artifact_revision
    )


def _registration_manifest_from_activated(activated, plugin_id, expected_runtime_artifact_revision):
    matches = tuple(item for item in activated if item.plugin_id == plugin_id)
    if len(matches) != 1 or (
        expected_runtime_artifact_revision is not None
        and matches[0].runtime_artifact_revision != expected_runtime_artifact_revision
    ):
        raise PluginRegistrationUnavailable
    return matches[0].manifest


def publish_activated_registrations(*, database, plugin_source_roots, manifest):
    """One post-activation transaction. No read path can publish or revive a slot."""
    if not manifest.connection_authorization_declarations:
        return ()
    transactions = SQLiteUnitOfWork(database)

    def require_origin(registration, scope):
        transactions.require_active_for_connection(scope, connection=database)
        current = current_registration_manifest(
            database=database,
            plugin_source_roots=plugin_source_roots,
            plugin_id=manifest.id,
        )
        if current != manifest or registration not in tuple(
            registration_from_declaration(current, item, registration.payload["registration_id"])
            for item in validate_plugin_registration_declarations(current)
        ):
            raise PluginRegistrationUnavailable

    store = SQLiteAuthorizationRegistrationStore(
        database,
        transactions=transactions,
        require_origin_current=require_origin,
    )
    results = []
    with transactions.transaction() as scope:
        current = current_registration_manifest(
            database=database,
            plugin_source_roots=plugin_source_roots,
            plugin_id=manifest.id,
        )
        if current != manifest:
            raise PluginRegistrationUnavailable
        for declaration in validate_plugin_registration_declarations(current):
            candidate = registration_from_declaration(current, declaration, str(uuid4()))
            slot = store.get_slot(candidate.payload["slot_digest"])
            existing = store.get_current(slot.slot_digest)
            if existing is not None and existing == registration_from_declaration(
                current,
                declaration,
                existing.payload["registration_id"],
            ):
                results.append(existing)
                continue
            if existing is None and slot.revision != 0:
                raise PluginRegistrationUnavailable
            results.append(
                store.publish(
                    scope=scope,
                    expected=slot,
                    registration=candidate,
                    actor_id=None,
                )
            )
    return tuple(results)
