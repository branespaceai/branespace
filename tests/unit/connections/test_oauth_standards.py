"""Interoperability and rejection cases for native-client OAuth standards."""

import json
import unittest

from branespace.plugin_api.runtime.connection_authorization_v1.client_metadata import (
    DEFAULT_CLIENT_METADATA_URI,
    validate_client_metadata,
)


class OAuthStandardsTests(unittest.TestCase):
    def test_public_client_document_identifies_app_with_native_loopback_callback(self):
        document = {
            "client_id": DEFAULT_CLIENT_METADATA_URI,
            "client_name": "Branespace",
            "application_type": "native",
            "token_endpoint_auth_method": "none",
            "redirect_uris": ["http://127.0.0.1:8765/api/v1/oauth/callback"],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
        }

        def validate(value):
            return validate_client_metadata(
                uri=DEFAULT_CLIENT_METADATA_URI,
                callback_uri="http://127.0.0.1:8774/api/v1/oauth/callback",
                status=200,
                body=json.dumps(value).encode(),
            )

        self.assertEqual(validate(document), {"client_id": DEFAULT_CLIENT_METADATA_URI})
        for change in (
            {"client_id": "https://other.example/client.json"},
            {"client_name": ""},
            {"grant_types": "authorization_code"},
            {"response_types": "code"},
            {"response_types": ["token"]},
            {"token_endpoint_auth_method": "client_secret_post"},
            {"client_secret": "synthetic-secret"},
            {"application_type": "web"},
            {"redirect_uris": ["http://127.0.0.1.attacker.example:8774/api/v1/oauth/callback"]},
            {"redirect_uris": ["http://127.0.0.1:8774/wrong-callback"]},
            {"redirect_uris": [*document["redirect_uris"], None]},
        ):
            with self.subTest(fields=tuple(change)), self.assertRaises(ValueError):
                validate(document | change)

    def _probe_challenge(self, *fields):
        import time
        from unittest.mock import patch

        from branespace.app.runtime.oauth.discovery_http import _ProbeTransport
        from branespace.app.runtime.oauth.metadata_http import OAuthPublicDnsResolver
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
            OAuthMetadataReadRequest,
        )
        from branespace.plugin_api.runtime.connection_authorization_v1.discovery import (
            MCP_DISCOVERY_BODY,
            parse_bearer_challenge,
        )
        from tests.contract.authorization.protocol.test_oauth_contracts import request
        from tests.support.extensions.mcp_gateway import public_dns
        from tests.unit.connections.test_oauth_metadata_http import FakeTlsSocket, response

        sent = OAuthMetadataReadRequest(
            request() | {"deadline_epoch_ms": time.time_ns() // 1000000 + 30000}
        )
        wire = FakeTlsSocket(response(b"", status=401, fields=fields))
        transport = _ProbeTransport(
            request=sent,
            source_uri="https://mcp.example",
            resolver=OAuthPublicDnsResolver(),
            require_authorized_dispatch=lambda *_: None,
        )
        with (
            patch("socket.getaddrinfo", side_effect=public_dns),
            patch.object(transport, "_open_connection", return_value=wire),
        ):
            status, body, header = transport.probe_once()
        self.assertEqual((status, body), (401, b""))
        raw = b"".join(wire.sent)
        self.assertTrue(raw.startswith(b"POST / HTTP/1.1\r\n"))
        self.assertTrue(raw.endswith(MCP_DISCOVERY_BODY))
        self.assertNotIn(b"Authorization:", raw)
        self.assertNotIn(b"Cookie:", raw)
        return parse_bearer_challenge(header)

    def test_actual_resource_probe_uses_only_fixed_public_bytes_and_retains_bearer_challenge(self):
        challenge = self._probe_challenge(
            (b"WWW-Authenticate", b'Basic realm="ignored"'),
            (b"WWW-Authenticate", b'Bearer scope="read"'),
        )
        self.assertEqual(challenge, {"scopes": ["read"]})

    def test_resource_probe_discards_repeated_edge_cookies_unread(self):
        metadata = "https://mcp.example/.well-known/oauth-protected-resource"
        challenge = self._probe_challenge(
            (b"set-cookie", b"__cf_bm=edge; path=/; HttpOnly; Secure"),
            (b"set-cookie", b"_cfuvid=edge; path=/; HttpOnly; Secure"),
            (b"WWW-Authenticate", b'Bearer resource_metadata="' + metadata.encode() + b'"'),
        )
        self.assertEqual(challenge, {"resource_metadata": metadata})
