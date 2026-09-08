"""Current local inputs for the first discovery review; no choice or effect."""

from __future__ import annotations

from dataclasses import dataclass

from branespace.app.services.authorizations.source_admission import (
    OAuthSourceOrigin,
    resolve_oauth_source_registration,
)
from branespace.app.services.plugin_management.activated_contracts.queries import (
    list_activated_plugin_contracts,
)
from branespace.app.services.plugin_management.lifecycle.queries import activation_statuses_for_home
from branespace.app.services.plugin_runtime.authorization_metadata import (
    AuthorizationMetadataRuntimeFacet,
    require_current_metadata_adapter,
)
from branespace.data_layer.sqlite.authorizations.registration_selections import (
    SQLiteAuthorizationRegistrationSelectionStore,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthClientRegistration,
    OAuthClientRegistrationSelection,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._values import (
    identity,
    value_digest,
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
):
    """The caller holds the mounted-generation fence around this exact writer.

    The returned adapter set supplies candidates only, even when there is one.
    Every later review/dispatch must repeat the join and compare its own exact
    selection and parents. These values contain no credential or effect context.
    """
    transactions.require_active_for_connection(scope, connection=database)
    try:
        identity(source_id)
        if type(revision) is not int or not 1 <= revision < 2**63:
            raise OAuthDiscoverySourceUnavailable
        origin, registration = resolve_oauth_source_registration(
            database=database,
            home=home,
            plugin_source_roots=plugin_source_roots,
            runtime=runtime,
            source_id=source_id,
            revision=revision,
            callback_uri=callback_uri,
        )
        slot_digest = value_digest(
            "connection.authorization.oauth.client_registration_selection.slot.v1",
            {
                "consumer_class": "remote_mcp",
                "connection_id": origin.connection_id,
                "source_id": source_id,
            },
        )
        selection = SQLiteAuthorizationRegistrationSelectionStore(
            database,
            transactions=transactions,
            require_choice_current=_inspection_only,
        ).get_current(slot_digest)
        if selection is None:
            raise OAuthDiscoverySourceUnavailable
        value, source = selection.payload, origin.source.content.payload
        expected = {
            "consumer_class": "remote_mcp",
            "connection_id": origin.connection_id,
            "connection_revision": origin.connection_revision,
            "connection_binding_digest": origin.connection_digest,
            "registration_id": registration.payload["registration_id"],
            "registration_record_digest": registration.digest,
            "consumer_binding": {
                "remote_source_binding": origin.source.binding.payload,
                "remote_source_binding_digest": origin.source.binding.digest,
            },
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
        if any(value[k] != v for k, v in expected.items()):
            raise OAuthDiscoverySourceUnavailable
        adapters = _adapter_options(origin, home, plugin_source_roots, runtime)
        return OAuthDiscoverySourceInputs(origin, registration, selection, adapters)
    except Exception:
        raise OAuthDiscoverySourceUnavailable from None


def _adapter_options(origin, home, roots, runtime):
    source = origin.source.content.payload
    adapters = runtime.authorization_metadata_adapters
    if type(adapters) is not tuple or any(
        type(f) is not AuthorizationMetadataRuntimeFacet for f in adapters
    ):
        raise OAuthDiscoverySourceUnavailable
    catalog = list_activated_plugin_contracts(home=home, plugin_source_roots=roots)
    statuses, error = activation_statuses_for_home(home)
    if (
        error is not None
        or catalog.lifecycle_error is not None
        or catalog.activation_error is not None
        or catalog.source_error_count
        or catalog.source_conflict_count
    ):
        raise OAuthDiscoverySourceUnavailable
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
        owners = tuple(p for p in catalog.activated_plugins if p.plugin_id == facet.plugin_id)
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
