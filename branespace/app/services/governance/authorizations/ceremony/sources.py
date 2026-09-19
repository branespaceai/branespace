"""Current local inputs for the first discovery review; no choice or effect."""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass

from branespace.app.services.extensions.runtime.facets.authorization_metadata import (
    AuthorizationMetadataRuntimeFacet,
    require_current_metadata_adapter,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_published_runtime_sources,
)
from branespace.app.services.governance.authorizations.registration.observation import (
    _observe_oauth_sources,
)
from branespace.app.services.governance.authorizations.registration.sources import (
    OAuthSourceOrigin,
    oauth_selection_parents,
    resolve_oauth_source_registration,
)
from branespace.data_layer.sqlite.governance.connections.oauth_registration_selections import (
    SQLiteAuthorizationRegistrationSelectionStore,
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
    database,
    transactions,
    scope,
    home,
    plugin_source_roots,
    runtime,
    source_id,
    revision,
    callback_uri,
    connection_id=None,
    consumer_class="remote_mcp",
):
    """The caller holds the mounted-generation fence around this exact writer.

    The returned adapter set supplies candidates only, even when there is one.
    Every later review/dispatch must repeat the join and compare its own exact
    selection and parents. These values contain no credential or effect context.
    """
    transactions.require_active_for_connection(scope, connection=database)
    return inspect_oauth_discovery_source(
        database=database,
        transactions=transactions,
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime=runtime,
        source_id=source_id,
        revision=revision,
        callback_uri=callback_uri,
        connection_id=connection_id,
        consumer_class=consumer_class,
    )


def inspect_oauth_discovery_source(
    *,
    database,
    transactions,
    home,
    plugin_source_roots,
    runtime,
    source_id,
    revision,
    callback_uri,
    connection_id=None,
    consumer_class="remote_mcp",
    _mounted_runtime=None,
):
    """Pure input join under the caller's database snapshot and mounted-generation fence."""
    try:
        sources = (
            _borrow_published_runtime_sources(
                home=home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=_mounted_runtime,
                runtime=runtime,
            )
            if _mounted_runtime is not None
            else nullcontext(None)
        )
        with sources as source_inputs:
            observation = _observe_oauth_sources(
                home=home,
                plugin_source_roots=plugin_source_roots,
                database=database,
                _source_inputs=source_inputs,
            )
            origin, registration = resolve_oauth_source_registration(
                database=database,
                home=home,
                plugin_source_roots=plugin_source_roots,
                runtime=runtime,
                source_id=source_id,
                revision=revision,
                callback_uri=callback_uri,
                connection_id=connection_id,
                consumer_class=consumer_class,
                _source_observation=observation,
            )
            expected = oauth_selection_parents(origin, registration)
            slot_digest = registration_selection_slot(expected)
            selection = SQLiteAuthorizationRegistrationSelectionStore(
                database,
                transactions=transactions,
                require_choice_current=_inspection_only,
            ).get_current(slot_digest)
            if selection is None:
                raise OAuthDiscoverySourceUnavailable
            value = selection.payload
            if any(value[k] != v for k, v in expected.items()):
                raise OAuthDiscoverySourceUnavailable
            adapters = _adapter_options(origin, runtime, observation)
            return OAuthDiscoverySourceInputs(origin, registration, selection, adapters)
    except Exception:
        raise OAuthDiscoverySourceUnavailable from None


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
