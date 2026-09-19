"""Atomic staging of the fixed steward's inert authorization profile."""

from __future__ import annotations

from dataclasses import dataclass, field

from branespace.kernel.domain.capabilities.contract_manifests import capability_contract_digest
from branespace.kernel.services.capabilities.registry import CapabilityRegistrationError
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
    OAUTH_BROWSER_LAUNCH,
    OAUTH_CODE_EXCHANGE,
    OAUTH_METADATA_READ,
    OAUTH_STEWARD_PLUGIN_ID,
    OAUTH_TOKEN_REFRESH,
    OAuthAuthorizationProfile,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    digest,
)

from .authorization_metadata import AuthorizationMetadataRuntimeRegistration


def _invalid():
    raise CapabilityRegistrationError("authorization_profile_contribution_invalid")


@dataclass(frozen=True)
class AuthorizationProfileRuntimeRegistration(AuthorizationMetadataRuntimeRegistration):
    _authorization_profiles: list[OAuthAuthorizationProfile] = field(
        default_factory=list, init=False, repr=False
    )

    def declare_connection_authorization_profile(self, *, profile):
        if (
            self.plugin_id != OAUTH_STEWARD_PLUGIN_ID
            or type(profile) is not OAuthAuthorizationProfile
            or self._authorization_profiles
        ):
            _invalid()
        self._authorization_profiles.append(profile)


@dataclass(frozen=True, slots=True)
class AuthorizationProfileRuntimeFacet:
    plugin_id: str
    activated_manifest_digest: str
    runtime_artifact_revision: str
    profile: OAuthAuthorizationProfile

    def __post_init__(self):
        if (
            self.plugin_id != OAUTH_STEWARD_PLUGIN_ID
            or type(self.profile) is not OAuthAuthorizationProfile
        ):
            _invalid()
        digest(self.activated_manifest_digest)
        digest(self.runtime_artifact_revision)


def materialize_authorization_profiles(activated, *, context):
    staged = getattr(context, "_authorization_profiles", ())
    if type(staged) not in (list, tuple) or len(staged) > 1:
        _invalid()
    if not staged:
        return ()
    if (
        type(activated) is not ActivatedPluginManifest
        or activated.plugin_id != OAUTH_STEWARD_PLUGIN_ID
        or activated.manifest.id != activated.plugin_id
        or activated.manifest_digest != manifest_contract_digest(activated.manifest)
        or context.plugin_id != activated.plugin_id
        or type(staged[0]) is not OAuthAuthorizationProfile
    ):
        _invalid()
    for package in (
        OAUTH_METADATA_READ,
        OAUTH_BROWSER_LAUNCH,
        OAUTH_CODE_EXCHANGE,
        OAUTH_TOKEN_REFRESH,
    ):
        matching = tuple(
            item
            for item in activated.manifest.capabilities.contracts
            if item.contract_id == package.contract_id
        )
        if (
            len(matching) != 1
            or capability_contract_digest(
                steward_plugin_id=activated.plugin_id, package=matching[0]
            )
            != package.contract_digest
        ):
            _invalid()
    return (
        AuthorizationProfileRuntimeFacet(
            activated.plugin_id,
            activated.manifest_digest,
            activated.runtime_artifact_revision,
            staged[0],
        ),
    )


def require_current_authorization_profile(runtime, *, profile_id, profile_digest):
    """Check one host runtime snapshot; the caller must retain its live operation fence."""
    from ..loading.dtos import PluginRuntimeLoadState
    from ..loading.health import runtime_admission_unavailable_reason
    from ..loading.queries import PluginRuntimeLoadingResult

    if (
        type(runtime) is not PluginRuntimeLoadingResult
        or not runtime.active_capabilities.sealed
        or not runtime.active_capabilities.has_plugin(OAUTH_STEWARD_PLUGIN_ID)
        or runtime_admission_unavailable_reason(runtime, caller_plugin_id=OAUTH_STEWARD_PLUGIN_ID)
        is not None
        or profile_id != OAUTH_AUTHORIZATION_PROFILE_ID
    ):
        _invalid()
    owners = tuple(
        item for item in runtime.plugin_results if item.plugin_id == OAUTH_STEWARD_PLUGIN_ID
    )
    identities = tuple(
        item
        for item in runtime.activated_manifest_digests
        if item.plugin_id == OAUTH_STEWARD_PLUGIN_ID
    )
    profiles = runtime.authorization_profiles
    if (
        len(owners) != 1
        or owners[0].state is not PluginRuntimeLoadState.LOADED
        or len(identities) != 1
        or len(profiles) != 1
        or type(profiles[0]) is not AuthorizationProfileRuntimeFacet
    ):
        _invalid()
    profile = profiles[0]
    if (
        profile.plugin_id != OAUTH_STEWARD_PLUGIN_ID
        or (profile.activated_manifest_digest, profile.runtime_artifact_revision)
        != (identities[0].manifest_digest, identities[0].runtime_artifact_revision)
        or profile.profile.digest != profile_digest
        or owners[0]._authorization_profiles != profiles
    ):
        _invalid()
    return profile
