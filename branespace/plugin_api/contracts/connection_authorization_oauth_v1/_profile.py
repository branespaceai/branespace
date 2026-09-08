"""The sole v1 profile's inert, fixed protocol choices; import is not activation."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from ._effects import OAUTH_AUTHORIZATION_PROFILE_ID, OAUTH_STEWARD_PLUGIN_ID
from ._values import OAuthContractValidationError, bounded_value, value_digest

_STANDARD = {
    "schema_id": OAUTH_AUTHORIZATION_PROFILE_ID,
    "schema_version": 1,
    "steward_plugin_id": OAUTH_STEWARD_PLUGIN_ID,
    "grant_type": "authorization_code",
    "response_type": "code",
    "pkce_method": "S256",
    "scope_derivation_policy": "default",
    "audience_mechanism": "rfc8707_single_resource",
    "issuer_response_validation": "rfc9207_required",
}


@dataclass(frozen=True, slots=True, repr=False)
class OAuthAuthorizationProfile:
    payload: Mapping

    def __post_init__(self):
        value = bounded_value(self.payload, maximum_bytes=4096)
        if (
            not isinstance(value, Mapping)
            or value != _STANDARD
            or type(value["schema_version"]) is not int
        ):
            raise OAuthContractValidationError("oauth_authorization_profile_invalid")
        object.__setattr__(self, "payload", value)

    @property
    def digest(self):
        return value_digest(OAUTH_AUTHORIZATION_PROFILE_ID, self.payload)


STANDARD_OAUTH_AUTHORIZATION_PROFILE = OAuthAuthorizationProfile(_STANDARD)
