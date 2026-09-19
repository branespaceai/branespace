"""Atomic inert typed-resource publication against exact release-local contracts."""

from __future__ import annotations

from dataclasses import dataclass

from branespace.app.services.governance.authorizations.registration.plugins import (
    validate_plugin_registration_declarations,
)
from branespace.kernel.services.capabilities.registry import CapabilityRegistrationError
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_PROTECTED_RESOURCE_COMPATIBILITY_SCHEMA_ID,
    OAuthProtectedResourceCompatibility,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    digest,
    value_digest,
)


def _invalid():
    raise CapabilityRegistrationError("authorization_resource_contribution_invalid")


@dataclass(frozen=True, slots=True, repr=False)
class AuthorizationResourceRuntimeFacet:
    plugin_id: str
    activated_manifest_digest: str
    runtime_artifact_revision: str
    descriptor: OAuthProtectedResourceCompatibility

    def __post_init__(self):
        if type(self.descriptor) is not OAuthProtectedResourceCompatibility:
            _invalid()
        digest(self.activated_manifest_digest)
        digest(self.runtime_artifact_revision)

    @property
    def digest(self):
        return value_digest(
            OAUTH_PROTECTED_RESOURCE_COMPATIBILITY_SCHEMA_ID + ".activated",
            {
                "descriptor_digest": self.descriptor.digest,
                "provider_plugin_id": self.plugin_id,
                "activated_manifest_digest": self.activated_manifest_digest,
                "runtime_artifact_revision": self.runtime_artifact_revision,
            },
        )


def require_current_authorization_resource(runtime, *, provider_id, connection_type_id):
    """Resolve one staged consumer under the caller's mounted-operation fence."""
    from ..loading.dtos import PluginRuntimeLoadState
    from ..loading.health import runtime_admission_unavailable_reason
    from ..loading.queries import PluginRuntimeLoadingResult

    if (
        type(runtime) is not PluginRuntimeLoadingResult
        or not runtime.active_capabilities.sealed
        or runtime_admission_unavailable_reason(runtime, caller_plugin_id=None) is not None
    ):
        _invalid()
    matches = tuple(
        item
        for item in runtime.authorization_resources
        if type(item) is AuthorizationResourceRuntimeFacet
        and (item.descriptor.payload["provider_id"], item.descriptor.payload["connection_type_id"])
        == (provider_id, connection_type_id)
    )
    if len(matches) != 1:
        _invalid()
    facet = matches[0]
    owners = tuple(p for p in runtime.plugin_results if p.plugin_id == facet.plugin_id)
    identities = tuple(
        p for p in runtime.activated_manifest_digests if p.plugin_id == facet.plugin_id
    )
    if (
        len(owners) != 1
        or owners[0].state is not PluginRuntimeLoadState.LOADED
        or facet not in owners[0]._authorization_resources
        or len(identities) != 1
        or (facet.activated_manifest_digest, facet.runtime_artifact_revision)
        != (identities[0].manifest_digest, identities[0].runtime_artifact_revision)
        or not runtime.active_capabilities.has_plugin(facet.plugin_id)
        or runtime_admission_unavailable_reason(runtime, caller_plugin_id=facet.plugin_id)
        is not None
    ):
        _invalid()
    return facet


def materialize_authorization_resources(activated, *, context, providers, handlers, sidecars):
    staged = getattr(context, "_authorization_resources", ())
    if type(staged) not in (tuple, list) or len(staged) > 64:
        _invalid()
    if not staged:
        return ()
    if (
        type(activated) is not ActivatedPluginManifest
        or activated.plugin_id != activated.manifest.id
        or context.plugin_id != activated.plugin_id
        or activated.manifest_digest != manifest_contract_digest(activated.manifest)
    ):
        _invalid()
    digest(activated.runtime_artifact_revision)
    registrations = validate_plugin_registration_declarations(activated.manifest)
    ids, consumers, result = set(), set(), []
    for descriptor in staged:
        if type(descriptor) is not OAuthProtectedResourceCompatibility:
            _invalid()
        value = descriptor.payload
        consumer = (value["provider_id"], value["capability_name"], value["connection_type_id"])
        if value["compatibility_id"] in ids or consumer in consumers:
            _invalid()
        ids.add(value["compatibility_id"])
        consumers.add(consumer)
        provider_matches = tuple(
            p
            for p in providers
            if (
                p.provider_id,
                p.provider_plugin_id,
                p.capability_name,
            )
            == (value["provider_id"], activated.plugin_id, value["capability_name"])
        )
        handler_matches = tuple(
            h
            for h in handlers
            if (
                h.provider_id,
                h.provider_plugin_id,
                h.capability_name,
            )
            == (value["provider_id"], activated.plugin_id, value["capability_name"])
            and h.accepts_context
        )
        package_matches = tuple(
            p
            for p in sidecars
            if (
                p.provider_id,
                p.capability_name,
                p.steward_plugin_id,
                p.contract_id,
                p.contract_digest,
            )
            == (
                value["provider_id"],
                value["capability_name"],
                value["contract_steward_plugin_id"],
                value["contract_id"],
                value["contract_digest"],
            )
            and (p.provider_plugin_id, p.activated_manifest_digest, p.runtime_artifact_revision)
            == (
                activated.plugin_id,
                activated.manifest_digest,
                activated.runtime_artifact_revision,
            )
        )
        references = tuple(
            reference
            for provided in activated.manifest.capabilities.provides
            if provided.name == value["capability_name"]
            for reference in provided.contract_references
            if (reference.steward_plugin_id, reference.contract_id, reference.contract_digest)
            == (
                value["contract_steward_plugin_id"],
                value["contract_id"],
                value["contract_digest"],
            )
        )
        declarations = tuple(
            d
            for d in registrations
            if (
                d.payload["declaration_id"] == value["client_registration_declaration_id"]
                and d.digest == value["client_registration_declaration_digest"]
            )
        )
        if (
            len(provider_matches) != 1
            or len(handler_matches) != 1
            or len(package_matches) != 1
            or len(references) != 1
            or len(declarations) != 1
            or any(
                declarations[0].payload[name] != value[name]
                for name in (
                    "connection_type_id",
                    "connection_type_declaration_digest",
                    "authorization_profile_id",
                    "authorization_profile_digest",
                    "endpoint_setting_field",
                )
            )
        ):
            _invalid()
        result.append(
            AuthorizationResourceRuntimeFacet(
                activated.plugin_id,
                activated.manifest_digest,
                activated.runtime_artifact_revision,
                descriptor,
            )
        )
    return tuple(result)
