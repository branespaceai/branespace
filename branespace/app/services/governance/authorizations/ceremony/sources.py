"""Current local inputs for the first discovery review; no choice or effect."""

from __future__ import annotations

from dataclasses import dataclass

from branespace.app.services.extensions.runtime.facets.authorization_metadata import (
    AuthorizationMetadataRuntimeFacet,
    require_current_metadata_adapter,
)
from branespace.app.services.governance.authorizations.registration.observation import (
    _observe_oauth_sources,
)
from branespace.app.services.governance.authorizations.registration.sources import (
    OAuthSourceOrigin,
    oauth_selection_parents,
    read_oauth_source_registration,
    resolve_oauth_source_origin,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthClientRegistration,
    OAuthClientRegistrationSelection,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.selections import (
    registration_selection_slot,
)


class OAuthDiscoverySourceUnavailable(ValueError):
    def __init__(self):
        super().__init__("oauth_discovery_source_unavailable")


@dataclass(frozen=True, slots=True, repr=False)
class OAuthDiscoverySourceInputs:
    origin: OAuthSourceOrigin
    registration: OAuthClientRegistration
    selection: OAuthClientRegistrationSelection
    adapter_options: tuple[AuthorizationMetadataRuntimeFacet, ...]


def _inspection_only(*_args):
    raise OAuthDiscoverySourceUnavailable


def resolve_oauth_discovery_source(
    *,
    database=None,
    transactions=None,
    storage_session,
    scope,
    home,
    plugin_source_roots,
    runtime,
    source_id,
    revision,
    callback_uri,
    connection_id=None,
    consumer_class="remote_mcp",
    _source_inputs=None,
    _current_inputs=None,
    _activation_facts=None,
    _observed_history=None,
):
    """The caller holds the mounted-generation fence around this exact writer.

    The returned adapter set supplies candidates only, even when there is one.
    Every later review/dispatch must repeat the join and compare its own exact
    selection and parents. These values contain no credential or effect context.
    """
    _require_participant(database, transactions, storage_session)
    storage_session.require_active(scope)
    return inspect_oauth_discovery_source(
        database=database,
        transactions=transactions,
        storage_session=storage_session,
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime=runtime,
        source_id=source_id,
        revision=revision,
        callback_uri=callback_uri,
        connection_id=connection_id,
        consumer_class=consumer_class,
        _source_inputs=_source_inputs,
        _current_inputs=_current_inputs,
        _activation_facts=_activation_facts,
        _observed_history=_observed_history,
    )


def inspect_oauth_discovery_source(
    *,
    database=None,
    transactions=None,
    storage_session,
    home,
    plugin_source_roots,
    runtime,
    source_id,
    revision,
    callback_uri,
    connection_id=None,
    consumer_class="remote_mcp",
    _source_inputs=None,
    _current_inputs=None,
    _activation_facts=None,
    _observed_history=None,
):
    """Join under the caller's snapshot and mounted-generation fence.

    Supplied current/activation inputs belong to that host-owned storage phase;
    they replace acquisition only, never these joins or later permission checks.
    """
    try:
        _require_participant(database, transactions, storage_session)
        if storage_session is None and (
            _source_inputs is None
            or _current_inputs is None
            or _activation_facts is None
            or _observed_history is None
        ):
            raise OAuthDiscoverySourceUnavailable
        if storage_session is not None and _observed_history is not None:
            raise OAuthDiscoverySourceUnavailable
        plugin_source_roots = tuple(plugin_source_roots)
        observation = _observe_oauth_sources(
            home=home,
            plugin_source_roots=plugin_source_roots,
            database=database,
            storage_session=storage_session,
            _source_inputs=_source_inputs,
            _activation_facts=_activation_facts,
        )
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
            _source_observation=observation,
            _current_inputs=_current_inputs,
            _observed_history=_observed_history,
        )
        selections = (
            None
            if _current_inputs is not None
            else storage_session.registration_selection_store(
                require_choice_current=_inspection_only
            )
        )
        registration, selection = read_oauth_source_registration(
            origin=origin,
            database=database,
            storage_session=storage_session,
            roots=plugin_source_roots,
            callback_uri=callback_uri,
            observation=observation,
            _current_inputs=_current_inputs,
            selections=selections,
        )
        expected = oauth_selection_parents(origin, registration)
        slot_digest = registration_selection_slot(expected)
        if type(selection) is not OAuthClientRegistrationSelection:
            raise OAuthDiscoverySourceUnavailable
        value = selection.payload
        if value["slot_digest"] != slot_digest or any(value[k] != v for k, v in expected.items()):
            raise OAuthDiscoverySourceUnavailable
        adapters = _adapter_options(origin, runtime, observation)
        return OAuthDiscoverySourceInputs(origin, registration, selection, adapters)
    except Exception:
        raise OAuthDiscoverySourceUnavailable from None


def _require_participant(database, transactions, storage_session):
    if database is not None or transactions is not None:
        raise OAuthDiscoverySourceUnavailable


def _adapter_options(origin, runtime, observation):
    source = origin.source_metadata
    adapters = runtime.authorization_metadata_adapters
    if type(adapters) is not tuple or any(
        type(f) is not AuthorizationMetadataRuntimeFacet for f in adapters
    ):
        raise OAuthDiscoverySourceUnavailable
    statuses = observation.activation_statuses
    wanted = {
        "connection_type_owner_plugin_id": origin.connection_owner_plugin_id,
        **{
            f: source[f]
            for f in (
                "connection_type_id",
                "connection_type_declaration_digest",
                "authorization_profile_id",
                "authorization_profile_digest",
            )
        },
    }
    matching = []
    for facet in adapters:
        value = facet.descriptor.payload
        if any(value[k] != v for k, v in wanted.items()):
            continue
        actual = require_current_metadata_adapter(
            runtime,
            adapter_id=value["adapter_id"],
            descriptor_digest=facet.descriptor.digest,
            connection_type_owner_plugin_id=origin.connection_owner_plugin_id,
            connection_type_id=source["connection_type_id"],
            connection_type_declaration_digest=source["connection_type_declaration_digest"],
            profile_id=source["authorization_profile_id"],
            profile_digest=source["authorization_profile_digest"],
        )
        owners = tuple(p for p in observation.activated_plugins if p.plugin_id == facet.plugin_id)
        status = statuses.get(facet.plugin_id)
        if (
            actual is not facet
            or len(owners) != 1
            or status is None
            or owners[0].manifest_digest != facet.activated_manifest_digest
            or status.runtime_artifact_revision != facet.runtime_artifact_revision
        ):
            raise OAuthDiscoverySourceUnavailable
        matching.append(facet)
    if not matching:
        raise OAuthDiscoverySourceUnavailable
    return tuple(sorted(matching, key=lambda f: f.descriptor.payload["adapter_id"]))
