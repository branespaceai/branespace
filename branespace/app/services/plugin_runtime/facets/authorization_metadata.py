"""Atomic release-local publication of pure, exactly typed public-metadata adapters."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass, field

from branespace.kernel.services.capabilities.registry import CapabilityRegistrationError
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.kernel.services.extensions.plugins.connection_type_catalog import (
    connection_type_digest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_PUBLIC_METADATA_REQUEST_SCHEMA_DIGEST,
    OAUTH_PUBLIC_METADATA_RESULT_SCHEMA_DIGEST,
    OAuthProtectedResourceCompatibility,
    OAuthPublicMetadataAdapter,
    OAuthPublicMetadataRequest,
    validate_oauth_metadata_result,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    digest,
)


def _invalid():
    raise CapabilityRegistrationError("authorization_metadata_contribution_invalid")


def _normalizer(value):
    if (
        not inspect.isfunction(value)
        or inspect.iscoroutinefunction(value)
        or inspect.isgeneratorfunction(value)
        or inspect.isasyncgenfunction(value)
    ):
        _invalid()
    parameters = tuple(inspect.signature(value, follow_wrapped=False).parameters.values())
    if (
        len(parameters) != 1
        or parameters[0].kind
        not in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        or parameters[0].default is not inspect.Parameter.empty
    ):
        _invalid()


@dataclass(frozen=True)
class AuthorizationMetadataRuntimeRegistration:
    _authorization_metadata_adapters: list = field(default_factory=list, init=False, repr=False)
    _authorization_resources: list = field(default_factory=list, init=False, repr=False)

    def declare_oauth_protected_resource_compatibility(self, *, descriptor):
        if (
            type(descriptor) is not OAuthProtectedResourceCompatibility
            or len(self._authorization_resources) >= 64
        ):
            _invalid()
        if any(
            item.payload["compatibility_id"] == descriptor.payload["compatibility_id"]
            for item in self._authorization_resources
        ):
            _invalid()
        self._authorization_resources.append(descriptor)

    def declare_oauth_public_metadata_adapter(self, *, descriptor, normalizer):
        if (
            type(descriptor) is not OAuthPublicMetadataAdapter
            or descriptor.payload["adapter_plugin_id"] != self.plugin_id
            or len(self._authorization_metadata_adapters) >= 128
        ):
            _invalid()
        _normalizer(normalizer)
        for previous, _ in self._authorization_metadata_adapters:
            if any(
                previous.payload[name] == descriptor.payload[name]
                for name in ("adapter_id", "runtime_contribution_id")
            ):
                _invalid()
        self._authorization_metadata_adapters.append((descriptor, normalizer))


@dataclass(frozen=True, slots=True, repr=False)
class AuthorizationMetadataRuntimeFacet:
    plugin_id: str
    activated_manifest_digest: str
    runtime_artifact_revision: str
    descriptor: OAuthPublicMetadataAdapter
    _normalizer: Callable = field(repr=False, compare=False)

    def __post_init__(self):
        if (
            type(self.descriptor) is not OAuthPublicMetadataAdapter
            or self.plugin_id != self.descriptor.payload["adapter_plugin_id"]
            or self.descriptor.payload["request_schema_digest"]
            != OAUTH_PUBLIC_METADATA_REQUEST_SCHEMA_DIGEST
            or self.descriptor.payload["result_schema_digest"]
            != OAUTH_PUBLIC_METADATA_RESULT_SCHEMA_DIGEST
            or not callable(self._normalizer)
        ):
            _invalid()
        digest(self.activated_manifest_digest)
        digest(self.runtime_artifact_revision)


def materialize_authorization_metadata_adapters(activated, *, context, provenance, retain):
    staged = getattr(context, "_authorization_metadata_adapters", ())
    if type(staged) not in (list, tuple) or len(staged) > 128:
        _invalid()
    if not staged:
        return ()
    if (
        type(activated) is not ActivatedPluginManifest
        or activated.manifest.id != activated.plugin_id
        or context.plugin_id != activated.plugin_id
        or activated.manifest_digest != manifest_contract_digest(activated.manifest)
        or provenance is None
    ):
        _invalid()
    digest(activated.runtime_artifact_revision)
    result, adapter_ids, runtime_ids = [], set(), set()
    for contribution in staged:
        if type(contribution) is not tuple or len(contribution) != 2:
            _invalid()
        descriptor, normalizer = contribution
        if (
            type(descriptor) is not OAuthPublicMetadataAdapter
            or descriptor.payload["adapter_plugin_id"] != activated.plugin_id
        ):
            _invalid()
        _normalizer(normalizer)
        if not provenance.contains_callable(normalizer):
            _invalid()
        value = descriptor.payload
        if value["adapter_id"] in adapter_ids or value["runtime_contribution_id"] in runtime_ids:
            _invalid()
        adapter_ids.add(value["adapter_id"])
        runtime_ids.add(value["runtime_contribution_id"])
        if value["connection_type_owner_plugin_id"] == activated.plugin_id:
            types = tuple(
                item
                for item in activated.manifest.connection_types
                if item.id == value["connection_type_id"]
            )
            if (
                len(types) != 1
                or connection_type_digest(types[0]) != value["connection_type_declaration_digest"]
            ):
                _invalid()
        result.append(
            AuthorizationMetadataRuntimeFacet(
                activated.plugin_id,
                activated.manifest_digest,
                activated.runtime_artifact_revision,
                descriptor,
                retain(normalizer),
            )
        )
    return tuple(result)


def require_current_metadata_adapter(
    runtime,
    *,
    adapter_id,
    descriptor_digest,
    connection_type_owner_plugin_id,
    connection_type_id,
    connection_type_declaration_digest,
    profile_id,
    profile_digest,
):
    """Exact mounted-snapshot join; the caller retains the runtime fence and canonical currentness."""
    from ..loading.dtos import PluginRuntimeLoadState
    from ..loading.health import runtime_admission_unavailable_reason
    from .authorization_profiles import require_current_authorization_profile

    require_current_authorization_profile(
        runtime, profile_id=profile_id, profile_digest=profile_digest
    )
    adapters = runtime.authorization_metadata_adapters
    if type(adapters) is not tuple or any(
        type(item) is not AuthorizationMetadataRuntimeFacet for item in adapters
    ):
        _invalid()
    matching = tuple(
        item for item in adapters if item.descriptor.payload["adapter_id"] == adapter_id
    )
    if len(matching) != 1 or type(matching[0]) is not AuthorizationMetadataRuntimeFacet:
        _invalid()
    facet = matching[0]
    value = facet.descriptor.payload
    if (
        facet.descriptor.digest != descriptor_digest
        or any(
            value[name] != expected
            for name, expected in (
                ("connection_type_owner_plugin_id", connection_type_owner_plugin_id),
                ("connection_type_id", connection_type_id),
                ("connection_type_declaration_digest", connection_type_declaration_digest),
                ("authorization_profile_id", profile_id),
                ("authorization_profile_digest", profile_digest),
            )
        )
        or not runtime.active_capabilities.has_plugin(facet.plugin_id)
        or runtime_admission_unavailable_reason(runtime, caller_plugin_id=facet.plugin_id)
        is not None
    ):
        _invalid()
    owners = tuple(item for item in runtime.plugin_results if item.plugin_id == facet.plugin_id)
    identities = tuple(
        item for item in runtime.activated_manifest_digests if item.plugin_id == facet.plugin_id
    )
    if (
        len(owners) != 1
        or owners[0].state is not PluginRuntimeLoadState.LOADED
        or len(identities) != 1
        or (facet.activated_manifest_digest, facet.runtime_artifact_revision)
        != (identities[0].manifest_digest, identities[0].runtime_artifact_revision)
        or not any(item is facet for item in owners[0]._authorization_metadata_adapters)
    ):
        _invalid()
    return facet


def normalize_authorization_metadata(facet, request, *, require_current):
    """Only public data crosses the callable; host checks the exact descriptor and full result."""
    try:
        if (
            type(facet) is not AuthorizationMetadataRuntimeFacet
            or type(request) is not OAuthPublicMetadataRequest
            or require_current() is not facet
        ):
            raise ValueError
        if any(
            request.payload[name] != facet.descriptor.payload[name]
            for name in (
                "connection_type_id",
                "connection_type_declaration_digest",
                "authorization_profile_id",
                "authorization_profile_digest",
            )
        ):
            raise ValueError
        result = facet._normalizer(request)
        document = validate_oauth_metadata_result(request, result)
        if require_current() is not facet:
            raise ValueError
        return document
    except Exception:
        raise ValueError("authorization_metadata_normalization_unavailable") from None
