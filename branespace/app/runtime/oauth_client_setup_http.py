"""The bounded OAuth wire with a fixed public-client JSON POST policy."""

from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.client_setup import (
    OAuthClientSetupRequest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    value_digest,
)

from .oauth_metadata_http import PUBLIC_METADATA_POLICY, OAuthMetadataHttpTransport

PUBLIC_REGISTRATION_POLICY = freeze_json_like(
    {
        **PUBLIC_METADATA_POLICY,
        "method": "POST",
        "response_statuses": [200, 201, 400, 401],
        "maximum_request_bytes": 16384,
        "request_headers": {
            **PUBLIC_METADATA_POLICY["request_headers"],
            "Content-Type": "application/json",
            "Content-Length": "exact_bounded_json_length",
        },
    }
)
PUBLIC_REGISTRATION_POLICY_DIGEST = value_digest(
    "oauth_public_client_registration.v1", PUBLIC_REGISTRATION_POLICY
)


class OAuthClientMetadataTransport(OAuthMetadataHttpTransport):
    _request_types = (OAuthClientSetupRequest,)


class OAuthClientRegistrationTransport(OAuthClientMetadataTransport):
    _policy = PUBLIC_REGISTRATION_POLICY

    def post_once(self, body):
        if type(body) is not bytes or not 0 < len(body) <= 16384:
            raise ValueError("client_registration_body_invalid")
        return self._send_once(body=body)
