"""Pure fixed OAuth contracts; import grants no effect or credential authority."""

from ._effects import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
    OAUTH_BROWSER_LAUNCH,
    OAUTH_CODE_EXCHANGE,
    OAUTH_METADATA_READ,
    OAUTH_STEWARD_PLUGIN_ID,
    OAUTH_TOKEN_REFRESH,
    OAuthBrowserLaunchRequest,
    OAuthBrowserLaunchResponse,
    OAuthCodeExchangeRequest,
    OAuthCodeExchangeResponse,
    OAuthEffectPackage,
    OAuthMetadataReadRequest,
    OAuthMetadataReadResponse,
    OAuthTokenRefreshRequest,
    OAuthTokenRefreshResponse,
)
from ._endpoints import (
    canonical_oauth_endpoint,
    canonical_oauth_issuer,
    oauth_resource_matches_endpoint,
)
from ._metadata import (
    OAuthPublicMetadataDocument,
    OAuthPublicMetadataRequest,
    OAuthPublicMetadataResult,
    oauth_metadata_candidate_uri,
    validate_oauth_metadata_result,
)
from ._profile import STANDARD_OAUTH_AUTHORIZATION_PROFILE, OAuthAuthorizationProfile
from ._registration import (
    OAUTH_CLIENT_REGISTRATION_DECLARATION_SCHEMA_ID,
    OAUTH_CLIENT_REGISTRATION_SCHEMA_ID,
    OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION,
    OAuthClientRegistration,
    OAuthClientRegistrationDeclaration,
)
from ._selections import (
    OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION,
    OAUTH_CLIENT_REGISTRATION_SELECTION_SCHEMA_ID,
    OAuthClientRegistrationSelection,
)
from ._values import OAuthContractValidationError

__all__ = (
    "OAUTH_AUTHORIZATION_PROFILE_ID",
    "OAUTH_BROWSER_LAUNCH",
    "OAUTH_CLIENT_REGISTRATION_DECLARATION_SCHEMA_ID",
    "OAUTH_CLIENT_REGISTRATION_SCHEMA_ID",
    "OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION",
    "OAUTH_CLIENT_REGISTRATION_SELECTION_SCHEMA_ID",
    "OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION",
    "OAUTH_CODE_EXCHANGE",
    "OAUTH_METADATA_READ",
    "OAUTH_STEWARD_PLUGIN_ID",
    "OAUTH_TOKEN_REFRESH",
    "STANDARD_OAUTH_AUTHORIZATION_PROFILE",
    "OAuthAuthorizationProfile",
    "OAuthBrowserLaunchRequest",
    "OAuthBrowserLaunchResponse",
    "OAuthClientRegistration",
    "OAuthClientRegistrationDeclaration",
    "OAuthClientRegistrationSelection",
    "OAuthCodeExchangeRequest",
    "OAuthCodeExchangeResponse",
    "OAuthContractValidationError",
    "OAuthEffectPackage",
    "OAuthMetadataReadRequest",
    "OAuthMetadataReadResponse",
    "OAuthPublicMetadataDocument",
    "OAuthPublicMetadataRequest",
    "OAuthPublicMetadataResult",
    "OAuthTokenRefreshRequest",
    "OAuthTokenRefreshResponse",
    "canonical_oauth_endpoint",
    "canonical_oauth_issuer",
    "oauth_metadata_candidate_uri",
    "oauth_resource_matches_endpoint",
    "validate_oauth_metadata_result",
)
