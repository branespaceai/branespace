"""Live source/profile joins for setup, without tool or authorization readiness."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from branespace.app.services.connections.contract_resolution import (
    ResolvedConnectionType,
    resolve_activated_connection_type,
    validate_connection_settings_against_schema,
)
from branespace.app.services.plugin_management.activated_contracts.queries import (
    list_activated_plugin_contracts,
)
from branespace.app.services.plugin_management.lifecycle.queries import activation_statuses_for_home
from branespace.app.services.plugin_runtime.authorization_profiles import (
    AuthorizationProfileRuntimeFacet,
    require_current_authorization_profile,
)
from branespace.data_layer.sqlite.connections.remote_sources import SQLiteRemoteSourceStore
from branespace.data_layer.sqlite.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agent_tools.facets import AgentToolRemoteEndpointProjection
from branespace.kernel.domain.remote_tools.sources import CustomRemoteSource
from branespace.kernel.domain.substrate.connections import (
    ConnectionRecord,
    ConnectionStatus,
    connection_binding_digest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
    OAUTH_STEWARD_PLUGIN_ID,
    STANDARD_OAUTH_AUTHORIZATION_PROFILE,
    canonical_oauth_endpoint,
)


class OAuthSourceUnavailable(ValueError):
    def __init__(self):
        super().__init__("oauth_source_unavailable")


@dataclass(frozen=True, slots=True, repr=False)
class OAuthSourceOrigin:
    source: CustomRemoteSource
    profile: AuthorizationProfileRuntimeFacet
    connection_id: str
    connection_revision: int
    connection_digest: str
    endpoint: str
    allowed_secret_names: frozenset[str]


def resolve_oauth_source_origin(
    *, database, home, plugin_source_roots, runtime, source_id, revision
):
    """Shared registration/selection admission; mutating callers hold the local writer."""
    source = SQLiteRemoteSourceStore(database, transactions=SQLiteUnitOfWork(database)).get(
        source_id
    )
    if source is None or source.state != "active" or source.revision != revision:
        raise OAuthSourceUnavailable
    connection, connection_revision = SQLiteConnectionStore(
        database
    ).get_active_with_event_revision(source.connection_id)
    declaration = resolve_activated_connection_type(
        home, plugin_source_roots, connection.connection_type_id
    )
    profile = current_oauth_profile(
        runtime=runtime, home=home, plugin_source_roots=plugin_source_roots
    )
    projection = validate_oauth_source_connection(
        source=source, connection=connection, declaration=declaration, profile=profile
    )
    return OAuthSourceOrigin(
        source,
        profile,
        connection.connection_id,
        connection_revision,
        connection_binding_digest(connection),
        projection.payload["endpoint"],
        declaration.allowed_secret_names,
    )


def current_oauth_profile(*, runtime, home, plugin_source_roots):
    """Join the mounted declaration to canonical activation; callers hold the writer for mutations."""
    try:
        profile = require_current_authorization_profile(
            runtime,
            profile_id=OAUTH_AUTHORIZATION_PROFILE_ID,
            profile_digest=STANDARD_OAUTH_AUTHORIZATION_PROFILE.digest,
        )
        catalog = list_activated_plugin_contracts(
            home=home, plugin_source_roots=plugin_source_roots
        )
        statuses, error = activation_statuses_for_home(home)
        owners = tuple(
            item for item in catalog.activated_plugins if item.plugin_id == OAUTH_STEWARD_PLUGIN_ID
        )
        if (
            error is not None
            or catalog.lifecycle_error is not None
            or catalog.activation_error is not None
            or catalog.source_error_count
            or catalog.source_conflict_count
            or len(owners) != 1
            or owners[0].manifest_digest != profile.activated_manifest_digest
            or statuses[OAUTH_STEWARD_PLUGIN_ID].runtime_artifact_revision
            != profile.runtime_artifact_revision
        ):
            raise OAuthSourceUnavailable
        return profile
    except Exception:
        raise OAuthSourceUnavailable from None


def validate_oauth_source_connection(*, source, connection, declaration, profile):
    """Validate local metadata only. No client selection, issuer proof, credential, or grant."""
    if (
        type(source) is not CustomRemoteSource
        or source.state != "active"
        or type(connection) is not ConnectionRecord
        or connection.status is not ConnectionStatus.ACTIVE
        or type(declaration) is not ResolvedConnectionType
        or type(profile) is not AuthorizationProfileRuntimeFacet
    ):
        raise OAuthSourceUnavailable
    value = source.content.payload
    if (
        source.connection_id != connection.connection_id
        or (
            connection.connection_type_id,
            connection.connection_type_digest,
            connection.declaring_plugin_id,
        )
        != (declaration.connection_type_id, declaration.digest, declaration.plugin_id)
        or (value["connection_type_id"], value["connection_type_declaration_digest"])
        != (declaration.connection_type_id, declaration.digest)
        or value["authentication_class"] != "oauth_bearer"
        or value["authorization_profile_id"] != profile.profile.payload["schema_id"]
        or value["authorization_profile_digest"] != profile.profile.digest
        or value["registration_requirement_class"] != "local_operator"
        or value["client_registration_declaration_id"] is not None
        or value["client_registration_declaration_digest"] is not None
    ):
        raise OAuthSourceUnavailable
    try:
        field = value["endpoint_setting_field"]
        schema = declaration.settings_schema
        properties = schema.get("properties", {})
        endpoint_schema = properties.get(field, {}) if isinstance(properties, Mapping) else {}
        if (
            field not in schema.get("required", ())
            or field in declaration.allowed_secret_names
            or not isinstance(endpoint_schema, Mapping)
            or endpoint_schema.get("type") != "string"
            or type(endpoint_schema.get("maxLength")) is not int
            or not 1 <= endpoint_schema["maxLength"] <= 2048
        ):
            raise OAuthSourceUnavailable
        settings = validate_connection_settings_against_schema(connection.settings, schema)
        endpoint = canonical_oauth_endpoint(settings[field])
        if endpoint != settings[field]:
            raise OAuthSourceUnavailable
        return AgentToolRemoteEndpointProjection(
            {
                "schema_version": 1,
                **{
                    name: value[name]
                    for name in (
                        "connection_type_id",
                        "connection_type_declaration_digest",
                        "transport_class",
                        "authentication_class",
                    )
                },
                "endpoint_field_projection_digest": source.binding.payload[
                    "endpoint_field_projection_digest"
                ],
                "endpoint": endpoint,
            }
        )
    except Exception:
        raise OAuthSourceUnavailable from None
