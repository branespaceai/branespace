"""Live source/profile joins for setup, without tool or authorization readiness."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from branespace.app.services.agents.tools.preparation.tools import (
    ResolvedRemoteToolSource,
    _current_contributions,
    resolve_remote_tool_source,
)
from branespace.app.services.extensions.management.activated_contracts.queries import (
    list_activated_plugin_contracts,
)
from branespace.app.services.extensions.runtime.facets.authorization_profiles import (
    AuthorizationProfileRuntimeFacet,
    require_current_authorization_profile,
)
from branespace.app.services.extensions.runtime.facets.authorization_resources import (
    AuthorizationResourceRuntimeFacet,
    require_current_authorization_resource,
)
from branespace.app.services.governance.authorizations.registration.plugins import (
    _registration_manifest_from_activated,
    current_registration_manifest,
    plugin_registration_slot,
    registration_from_declaration,
    validate_plugin_registration_declarations,
)
from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    ResolvedConnectionType,
    _resolve_connection_type_from_activated,
    resolve_activated_connection_type_in_session,
    validate_connection_settings_against_schema,
)
from branespace.kernel.domain.substrate.connections import (
    ConnectionRecord,
    ConnectionStatus,
    connection_binding_digest,
    validate_connection_id,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.domain.tools.agent.declarations.facets import (
    AgentToolRemoteEndpointProjection,
)
from branespace.kernel.domain.tools.remote.sources import CustomRemoteSource
from branespace.kernel.services.extensions.plugins.activation import activation_statuses_from_events
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
    OAUTH_STEWARD_PLUGIN_ID,
    STANDARD_OAUTH_AUTHORIZATION_PROFILE,
    OAuthClientRegistration,
    canonical_oauth_endpoint,
    oauth_resource_matches_endpoint,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.resource_bindings import (
    ENDPOINT_SCHEMA_ID,
    OAuthEndpointProjection,
    oauth_endpoint_digest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.selections import (
    consumer_binding_digest,
    registration_selection_slot,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    bounded_value,
    value_digest,
)


class OAuthSourceUnavailable(ValueError):
    def __init__(self):
        super().__init__("oauth_source_unavailable")


class OAuthSourceRegistrationRequired(OAuthSourceUnavailable):
    """A current custom source needs an eligible, explicitly reviewed client registration."""


@dataclass(frozen=True, slots=True, repr=False)
class ResolvedOAuthTypedSource:
    owner: AuthorizationResourceRuntimeFacet
    consumer_binding: Mapping

    def __post_init__(self):
        object.__setattr__(
            self, "consumer_binding", bounded_value(self.consumer_binding, maximum_bytes=8192)
        )

    @property
    def facet(self):
        return self.owner.descriptor


@dataclass(frozen=True, slots=True, repr=False)
class OAuthSourceOrigin:
    source: CustomRemoteSource | ResolvedRemoteToolSource | ResolvedOAuthTypedSource
    profile: AuthorizationProfileRuntimeFacet
    connection_id: str
    connection_revision: int
    connection_digest: str
    endpoint_projection: AgentToolRemoteEndpointProjection | OAuthEndpointProjection
    connection_owner_plugin_id: str
    allowed_secret_names: frozenset[str]

    @property
    def endpoint(self):
        return self.endpoint_projection.payload["endpoint"]

    @property
    def source_metadata(self):
        if type(self.source) is CustomRemoteSource:
            return self.source.content.payload
        if type(self.source) is ResolvedOAuthTypedSource:
            return self.source.facet.payload | {
                "public_name": self.source.facet.payload["provider_id"]
            }
        return self.source.facet.payload

    @property
    def consumer_class(self):
        return "typed_capability" if type(self.source) is ResolvedOAuthTypedSource else "remote_mcp"

    @property
    def consumer_binding(self):
        if type(self.source) is ResolvedOAuthTypedSource:
            return self.source.consumer_binding
        return {
            "remote_source_binding": self.source.binding.payload,
            "remote_source_binding_digest": self.source.binding.digest,
        }

    @property
    def consumer_digest(self):
        return consumer_binding_digest(
            {
                "consumer_class": self.consumer_class,
                "consumer_binding": self.consumer_binding,
                "connection_id": self.connection_id,
                **self.source_metadata,
            }
        )

    @property
    def oauth_endpoint_projection(self):
        if type(self.endpoint_projection) is OAuthEndpointProjection:
            return self.endpoint_projection
        return OAuthEndpointProjection.from_remote_projection(self.endpoint_projection)


def resolve_oauth_source_origin(
    *,
    database=None,
    storage_session,
    home,
    plugin_source_roots,
    runtime,
    source_id,
    revision,
    connection_id=None,
    consumer_class="remote_mcp",
    _source_observation=None,
    _current_inputs=None,
    _observed_history=None,
):
    """Shared registration/selection admission; mutating callers hold the local writer."""
    if database is not None:
        raise OAuthSourceUnavailable
    if _source_observation is not None and _source_observation.participant is not (storage_session):
        raise OAuthSourceUnavailable
    source = None
    if consumer_class not in ("remote_mcp", "typed_capability") or (
        consumer_class == "typed_capability" and revision is not None
    ):
        raise OAuthSourceUnavailable
    if revision is not None:
        if type(revision) is not int or not 1 <= revision < 2**63:
            raise OAuthSourceUnavailable
        source = (
            storage_session.remote_sources.get(source_id)
            if _current_inputs is None
            else _current_inputs.source
        )
        if (
            type(source) is not CustomRemoteSource
            or source.source_brane_id != source_id
            or source.state != "active"
            or source.revision != revision
            or connection_id is not None
            and source.connection_id != connection_id
        ):
            raise OAuthSourceUnavailable
        connection_id = source.connection_id
    elif _current_inputs is not None and _current_inputs.source is not None:
        raise OAuthSourceUnavailable
    validate_connection_id(connection_id)
    if _current_inputs is None:
        connection, connection_revision = (
            storage_session.connections.get_active_with_event_revision(connection_id)
        )
    else:
        connection, connection_revision = (
            _current_inputs.connection,
            _current_inputs.connection_revision,
        )
    if (
        type(connection) is not ConnectionRecord
        or connection.connection_id != connection_id
        or connection.status is not ConnectionStatus.ACTIVE
        or type(connection_revision) is not int
        or not 1 <= connection_revision < 2**63
    ):
        raise OAuthSourceUnavailable
    declaration = (
        resolve_activated_connection_type_in_session(
            home,
            plugin_source_roots,
            connection.connection_type_id,
            storage_session=storage_session,
        )
        if _source_observation is None
        else _resolve_connection_type_from_activated(
            _source_observation.activated_plugins, connection.connection_type_id
        )
    )
    profile = current_oauth_profile(
        runtime=runtime,
        home=home,
        plugin_source_roots=plugin_source_roots,
        database=database,
        _source_observation=_source_observation,
        storage_session=storage_session,
        _observed_history=_observed_history,
    )
    if consumer_class == "typed_capability":
        source, projection = _typed_source(
            runtime,
            source_id,
            connection,
            declaration,
            profile,
            database,
            plugin_source_roots,
            _source_observation,
            storage_session=storage_session,
        )
    elif source is None:
        source = resolve_remote_tool_source(
            runtime,
            source_id=source_id,
            connection=connection,
            declaration=declaration,
        )
        value = source.facet.payload
        if (
            value["authentication_class"] != "oauth_bearer"
            or value["registration_requirement_class"] != "plugin_declaration"
            or value["authorization_profile_id"] != profile.profile.payload["schema_id"]
            or value["authorization_profile_digest"] != profile.profile.digest
        ):
            raise OAuthSourceUnavailable
        projection = source.endpoint_projection
        if (
            canonical_oauth_endpoint(projection.payload["endpoint"])
            != projection.payload["endpoint"]
        ):
            raise OAuthSourceUnavailable
    else:
        projection = validate_oauth_source_connection(
            source=source, connection=connection, declaration=declaration, profile=profile
        )
    return OAuthSourceOrigin(
        source,
        profile,
        connection.connection_id,
        connection_revision,
        connection_binding_digest(connection),
        projection,
        connection.declaring_plugin_id,
        declaration.allowed_secret_names,
    )


def _typed_source(
    runtime,
    provider_id,
    connection,
    declaration,
    profile,
    database,
    roots,
    observation,
    *,
    storage_session,
):
    owner = require_current_authorization_resource(
        runtime, provider_id=provider_id, connection_type_id=connection.connection_type_id
    )
    value = owner.descriptor.payload
    if (
        connection.status is not ConnectionStatus.ACTIVE
        or (connection.declaring_plugin_id, connection.connection_type_digest)
        != (owner.plugin_id, declaration.digest)
        or (declaration.plugin_id, declaration.connection_type_id, declaration.digest)
        != (
            owner.plugin_id,
            value["connection_type_id"],
            value["connection_type_declaration_digest"],
        )
        or (value["authorization_profile_id"], value["authorization_profile_digest"])
        != (profile.profile.payload["schema_id"], profile.profile.digest)
    ):
        raise OAuthSourceUnavailable
    families = tuple(
        (contribution, family)
        for contribution in _current_contributions(runtime)
        if contribution.plugin_id == value["contract_steward_plugin_id"]
        for family in contribution.contract_families
        if (family.policy.payload["contract_id"], family.policy.payload["contract_digest"])
        == (value["contract_id"], value["contract_digest"])
    )
    if len(families) != 1:
        raise OAuthSourceUnavailable
    steward, family = families[0]
    _registration_manifest(
        database=database,
        roots=roots,
        plugin_id=steward.plugin_id,
        artifact_revision=steward.runtime_artifact_revision,
        observation=observation,
        storage_session=storage_session,
    )
    endpoint = _connection_endpoint(connection, declaration, value["endpoint_setting_field"])
    binding = {
        **{
            name: value[name]
            for name in (
                "capability_name",
                "provider_id",
                "contract_steward_plugin_id",
                "contract_id",
                "contract_digest",
            )
        },
        "provider_plugin_id": owner.plugin_id,
        "activated_manifest_digest": owner.activated_manifest_digest,
        "runtime_artifact_revision": owner.runtime_artifact_revision,
        "typed_contract_policy_digest": family.policy.digest,
        "protected_resource_compatibility_facet_digest": owner.digest,
    }
    projection = OAuthEndpointProjection(
        {
            "schema_id": ENDPOINT_SCHEMA_ID,
            "schema_version": 1,
            "connection_type_id": declaration.connection_type_id,
            "connection_type_declaration_digest": declaration.digest,
            "endpoint_field_projection_digest": value_digest(
                "connection.authorization.oauth.typed_endpoint_field_projection.v1",
                {
                    name: value[name]
                    for name in (
                        "connection_type_id",
                        "connection_type_declaration_digest",
                        "endpoint_setting_field",
                    )
                },
            ),
            "endpoint": endpoint,
            "endpoint_digest": oauth_endpoint_digest(endpoint),
        }
    )
    return ResolvedOAuthTypedSource(owner, binding), projection


def _connection_endpoint(connection, declaration, field):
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
    return endpoint


def _inspection_only(*_args):
    raise OAuthSourceUnavailable


def resolve_oauth_source_registration(
    *,
    database=None,
    storage_session,
    home,
    plugin_source_roots,
    runtime,
    source_id,
    revision,
    callback_uri,
    connection_id=None,
    consumer_class="remote_mcp",
    _source_observation=None,
    _current_inputs=None,
    _observed_history=None,
):
    """Shared live registration ancestry for explicit selection and discovery.

    No registration is chosen from remote evidence. Mutating callers retain the
    writer and mounted-operation fence around this local read.
    """
    origin = resolve_oauth_source_origin(
        database=database,
        storage_session=storage_session,
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime=runtime,
        source_id=source_id,
        revision=revision,
        connection_id=connection_id,
        consumer_class=consumer_class,
        _source_observation=_source_observation,
        _current_inputs=_current_inputs,
        _observed_history=_observed_history,
    )
    registration, _ = read_oauth_source_registration(
        origin=origin,
        database=database,
        storage_session=storage_session,
        roots=plugin_source_roots,
        callback_uri=callback_uri,
        observation=_source_observation,
        _current_inputs=_current_inputs,
    )
    return origin, registration


def read_oauth_source_registration(
    *,
    origin,
    database,
    storage_session,
    roots,
    callback_uri,
    observation=None,
    _current_inputs=None,
    selections=None,
):
    """Acquire current registration and optional selection in one native cut.

    Both records still pass their original ancestry and consumer validators.
    A provider without the optional pair reader uses its ordinary getters.
    """
    if type(origin.source) in (ResolvedRemoteToolSource, ResolvedOAuthTypedSource):
        return _plugin_registration(
            database=database,
            storage_session=storage_session,
            roots=roots,
            origin=origin,
            callback_uri=callback_uri,
            observation=observation,
            _current_inputs=_current_inputs,
            selections=selections,
        )
    source_id, revision = origin.source.source_brane_id, origin.source.revision
    slot = value_digest(
        "connection.authorization.oauth.client_registration.slot.v1",
        {"origin_class": "local_operator", "remote_source_brane_id": source_id},
    )
    registration, selection = _current_registration_pair(
        slot,
        origin=origin,
        database=database,
        storage_session=storage_session,
        inputs=_current_inputs,
        selections=selections,
    )
    if registration is None:
        raise OAuthSourceRegistrationRequired
    if (
        type(registration) is not OAuthClientRegistration
        or registration.payload["slot_digest"] != slot
    ):
        raise OAuthSourceUnavailable
    value, source = registration.payload, origin.source.content.payload
    provenance = value["origin"]
    if (
        provenance["origin_class"] == "local_operator"
        and provenance["remote_source_brane_id"] == source_id
        and provenance["source_revision"] < revision
    ):
        # The canonical source advanced after this immutable registration. It is
        # still historical evidence, but cannot be selected for the new revision.
        # Re-enter the existing signed client-setup reviews; do not rebind it.
        raise OAuthSourceRegistrationRequired
    if (
        value["callback_uri"] != callback_uri
        or provenance["origin_class"] != "local_operator"
        or any(
            provenance[name] != expected
            for name, expected in (
                ("remote_source_brane_id", source_id),
                ("source_revision", revision),
                ("source_content_digest", origin.source.content.digest),
                ("source_relation_digest", origin.source.relation_digest),
            )
        )
        or any(
            value[name] != source[name]
            for name in (
                "connection_type_id",
                "connection_type_declaration_digest",
                "authorization_profile_id",
                "authorization_profile_digest",
                "endpoint_setting_field",
            )
        )
    ):
        raise OAuthSourceUnavailable
    requirement = value["client_secret_requirement"]
    if origin.allowed_secret_names != (
        frozenset() if requirement is None else frozenset((requirement,))
    ) or not oauth_resource_matches_endpoint(value["protected_resource"], origin.endpoint):
        raise OAuthSourceUnavailable
    return registration, selection


def _current_registration_pair(slot, *, origin, database, storage_session, inputs, selections):
    if inputs is not None:
        return inputs.registration, inputs.selection
    registrations = _registration_store(database, storage_session)
    if selections is None:
        return registrations.get_current(slot), None
    selection_slot = registration_selection_slot(
        {
            "consumer_class": origin.consumer_class,
            "connection_id": origin.connection_id,
            "consumer_binding": origin.consumer_binding,
            **origin.source_metadata,
        }
    )
    paired = getattr(selections, "get_current_with_registration", None)
    if paired is not None:
        return paired(registration_slot_digest=slot, selection_slot_digest=selection_slot)
    return registrations.get_current(slot), selections.get_current(selection_slot)


def _registration_manifest(
    *, database, roots, plugin_id, artifact_revision, observation, storage_session
):
    if observation is not None:
        return _registration_manifest_from_activated(
            observation.activated_plugins, plugin_id, artifact_revision
        )
    return current_registration_manifest(
        database=database,
        storage=storage_session,
        plugin_source_roots=roots,
        plugin_id=plugin_id,
        expected_runtime_artifact_revision=artifact_revision,
    )


def _plugin_registration(
    *,
    database,
    roots,
    origin,
    callback_uri,
    observation=None,
    storage_session,
    _current_inputs=None,
    selections=None,
):
    source = origin.source
    manifest = _registration_manifest(
        database=database,
        roots=roots,
        plugin_id=source.owner.plugin_id,
        artifact_revision=source.owner.runtime_artifact_revision,
        observation=observation,
        storage_session=storage_session,
    )
    declarations = tuple(
        item
        for item in validate_plugin_registration_declarations(manifest)
        if item.payload["declaration_id"]
        == source.facet.payload["client_registration_declaration_id"]
        and item.digest == source.facet.payload["client_registration_declaration_digest"]
    )
    if len(declarations) != 1:
        raise OAuthSourceUnavailable
    declaration = declarations[0]
    value = declaration.payload
    if any(
        value[name] != source.facet.payload[name]
        for name in (
            "connection_type_id",
            "connection_type_declaration_digest",
            "endpoint_setting_field",
            "authorization_profile_id",
            "authorization_profile_digest",
        )
    ):
        raise OAuthSourceUnavailable
    # The source commits only inert declaration provenance, never the derived catalog record.
    slot = plugin_registration_slot(manifest, declaration)
    registration, selection = _current_registration_pair(
        slot,
        origin=origin,
        database=database,
        storage_session=storage_session,
        inputs=_current_inputs,
        selections=selections,
    )
    if (
        type(registration) is not OAuthClientRegistration
        or registration.payload["slot_digest"] != slot
        or registration
        != registration_from_declaration(
            manifest,
            declaration,
            registration.payload["registration_id"],
        )
        or registration.payload["origin"]["activated_manifest_digest"]
        != source.owner.activated_manifest_digest
        or value["callback_uri"] != callback_uri
        or not oauth_resource_matches_endpoint(value["protected_resource"], origin.endpoint)
    ):
        raise OAuthSourceUnavailable
    return registration, selection


def _registration_store(database, storage_session):
    return storage_session.registration_store(require_origin_current=_inspection_only)


def oauth_selection_parents(origin, registration):
    """Exact local consumer/registration joins shared by selection and later use."""
    return {
        "consumer_class": origin.consumer_class,
        "connection_id": origin.connection_id,
        "connection_revision": origin.connection_revision,
        "connection_binding_digest": origin.connection_digest,
        "registration_id": registration.payload["registration_id"],
        "registration_record_digest": registration.digest,
        "consumer_binding": origin.consumer_binding,
        **{
            name: registration.payload[name]
            for name in (
                "connection_type_id",
                "connection_type_declaration_digest",
                "authorization_profile_id",
                "authorization_profile_digest",
            )
        },
    }


def current_oauth_profile(
    *,
    runtime,
    home,
    plugin_source_roots,
    database=None,
    _source_observation=None,
    storage_session,
    _observed_history=None,
):
    """Join the mounted declaration to canonical activation; callers hold the writer for mutations."""
    try:
        if database is not None:
            raise OAuthSourceUnavailable
        if _source_observation is not None and _source_observation.participant is not (
            storage_session
        ):
            raise OAuthSourceUnavailable
        metadata = runtime._publication_metadata
        if metadata is None or metadata.history is None:
            raise OAuthSourceUnavailable
        if storage_session is None:
            if (
                _source_observation is None
                or type(_observed_history) is not CoreHistoryAdmission
                or _observed_history != metadata.history
            ):
                raise OAuthSourceUnavailable
        else:
            if _observed_history is not None:
                raise OAuthSourceUnavailable
            storage_session.require_observed_history(metadata.history)
        profile = require_current_authorization_profile(
            runtime,
            profile_id=OAUTH_AUTHORIZATION_PROFILE_ID,
            profile_digest=STANDARD_OAUTH_AUTHORIZATION_PROFILE.digest,
        )
        if _source_observation is None:
            catalog = list_activated_plugin_contracts(
                home=home,
                plugin_source_roots=plugin_source_roots,
                database=database,
                storage_session=storage_session,
            )
            facts = storage_session.lifecycle.current_activation_facts(
                plugin_ids=(OAUTH_STEWARD_PLUGIN_ID,)
            )
            statuses = activation_statuses_from_events(
                item.activation_event for item in facts if item.activation_event is not None
            )
            error = None
            if (
                error is not None
                or catalog.lifecycle_error is not None
                or catalog.activation_error is not None
                or catalog.source_error_count
                or catalog.source_conflict_count
            ):
                raise OAuthSourceUnavailable
            activated = catalog.activated_plugins
        else:
            activated = _source_observation.activated_plugins
            statuses = _source_observation.activation_statuses
        owners = tuple(item for item in activated if item.plugin_id == OAUTH_STEWARD_PLUGIN_ID)
        if (
            len(owners) != 1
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
        endpoint = _connection_endpoint(connection, declaration, field)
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
