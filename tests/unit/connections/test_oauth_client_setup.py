"""Public-client protocol compatibility and the actual bounded registration wire."""

import json
import time
import unittest
from unittest.mock import patch

from branespace.app.runtime.oauth import metadata_http as http
from branespace.app.runtime.oauth.client_setup_http import OAuthClientRegistrationTransport
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthClientSetupRequest,
)
from branespace.plugin_api.runtime.connection_authorization_v1.client_setup import (
    client_registration_parameters,
    encode_client_registration,
    parse_client_setup_result,
)
from tests.contract.authorization.protocol.test_oauth_contracts import request
from tests.support.extensions.mcp_gateway import public_dns
from tests.unit.connections.test_oauth_metadata_http import FakeTlsSocket, response

RESOURCE = "https://mcp.cloudflare.com/mcp"
CALLBACK = "http://127.0.0.1:8774/api/v1/oauth/callback"
METADATA = {
    "issuer": "https://mcp.cloudflare.com",
    "resource": RESOURCE,
    "authorization_endpoint": "https://mcp.cloudflare.com/authorize",
    "token_endpoint": "https://mcp.cloudflare.com/token",
    "registration_endpoint": "https://mcp.cloudflare.com/register",
    "scopes": [],
}


class OAuthClientSetupProtocolTests(unittest.TestCase):
    def parse(self, role, document, metadata=None):
        return parse_client_setup_result(
            role=role,
            source_uri=METADATA["registration_endpoint"]
            if role == "registration"
            else "https://mcp.cloudflare.com/.well-known/oauth-authorization-server",
            status=201 if role == "registration" else 200,
            body=json.dumps(document).encode(),
            endpoint=RESOURCE,
            callback_uri=CALLBACK,
            metadata=metadata,
        )

    def test_cloudflare_public_metadata_without_named_scopes_produces_exact_public_registration(
        self,
    ):
        resource = self.parse(
            "protected_resource",
            {
                "resource": RESOURCE,
                "authorization_servers": ["https://mcp.cloudflare.com"],
                "bearer_methods_supported": ["header"],
            },
        )
        metadata = self.parse(
            "authorization_server",
            {
                **{
                    k: METADATA[k]
                    for k in (
                        "issuer",
                        "authorization_endpoint",
                        "token_endpoint",
                        "registration_endpoint",
                    )
                },
                "response_types_supported": ["code"],
                "response_modes_supported": ["query"],
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "code_challenge_methods_supported": ["S256"],
                "token_endpoint_auth_methods_supported": [
                    "none",
                    "client_secret_basic",
                    "client_secret_post",
                ],
                "authorization_response_iss_parameter_supported": True,
                "client_id_metadata_document_supported": True,
            },
            resource,
        )
        self.assertEqual({k: metadata[k] for k in METADATA}, METADATA)
        self.assertTrue(metadata["client_metadata_document_supported"])
        sent = client_registration_parameters(CALLBACK, [])
        self.assertNotIn("scope", sent)
        self.assertNotIn("client_secret", sent)
        self.assertEqual(sent["application_type"], "native")
        self.assertEqual(
            self.parse("registration", dict(sent, client_id="public-client"), metadata),
            {"client_id": "public-client"},
        )

    def test_registration_response_cannot_change_callback_authentication_grants_or_scopes(self):
        sent = client_registration_parameters(CALLBACK, [])
        for changes in (
            {"redirect_uris": ["http://127.0.0.1:9999/callback"]},
            {"redirect_uris": CALLBACK},
            {"token_endpoint_auth_method": "client_secret_post"},
            {"grant_types": ["client_credentials"]},
            {"response_types": ["token"]},
            {"scope": "unexpected.write"},
            {"client_secret": "must-not-persist"},
            {"registration_access_token": "must-not-persist"},
            {"client_id": "line\nbreak"},
            {"client_id": ""},
        ):
            with self.subTest(fields=tuple(changes)), self.assertRaises(ValueError):
                self.parse(
                    "registration", {**sent, "client_id": "public-client", **changes}, METADATA
                )

    def test_actual_post_is_one_shot_json_without_credentials_cookies_or_redirects(self):
        sent = OAuthClientSetupRequest(
            request()
            | {
                "effect_kind": "client_setup",
                "deadline_epoch_ms": time.time_ns() // 1_000_000 + 30000,
            }
        )
        body = encode_client_registration(CALLBACK, [])
        for status in (201, 302):
            transport = OAuthClientRegistrationTransport(
                request=sent,
                source_uri=METADATA["registration_endpoint"],
                resolver=http.OAuthPublicDnsResolver(),
                require_authorized_dispatch=lambda *_: None,
            )
            connection = FakeTlsSocket(response(b'{"client_id":"public-client"}', status=status))
            with (
                patch.object(http.socket, "getaddrinfo", side_effect=public_dns),
                patch.object(transport, "_open_connection", return_value=connection),
            ):
                if status == 201:
                    self.assertEqual(
                        transport.post_once(body), (201, b'{"client_id":"public-client"}')
                    )
                else:
                    with self.assertRaises(http.OAuthMetadataTransportUnavailable):
                        transport.post_once(body)
                with self.assertRaises(http.OAuthMetadataTransportUnavailable):
                    transport.post_once(body)
            wire = b"".join(connection.sent)
            self.assertTrue(wire.startswith(b"POST /register HTTP/1.1\r\n"))
            self.assertIn(b"Content-Type: application/json\r\n", wire)
            self.assertTrue(wire.endswith(body))
            self.assertNotIn(b"Authorization:", wire)
            self.assertNotIn(b"Cookie:", wire)
