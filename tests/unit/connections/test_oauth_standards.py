"""Interoperability and rejection cases for native-client OAuth standards."""

import json
import unittest
from types import SimpleNamespace

from branespace.app.services.governance.authorizations.custody.pending import (
    validate_response_issuer,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.ceremony_approvals import (
    ceremony_requested_scopes,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.metadata import (
    OAuthPublicMetadataDocument,
)
from branespace.plugin_api.runtime.connection_authorization_v1.client_metadata import (
    DEFAULT_CLIENT_METADATA_URI,
    validate_client_metadata,
)
from branespace.plugin_api.runtime.connection_authorization_v1.discovery import discover_metadata


class OAuthStandardsTests(unittest.TestCase):
    def test_callback_issuer_matrix_applies_to_codes_and_errors_without_normalization(self):
        expected = "https://Issuer.example:443/tenant/%61"
        for advertised in (True, False, None):
            for result in (("code", "synthetic-code"), ("error", "access_denied")):
                with self.subTest(advertised=advertised, result=result[0]):
                    validate_response_issuer(
                        [result, ("iss", expected)], recorded_issuer=expected, advertised=advertised
                    )
                    if advertised:
                        with self.assertRaises(RuntimeError):
                            validate_response_issuer(
                                [result], recorded_issuer=expected, advertised=advertised
                            )
                    else:
                        validate_response_issuer(
                            [result], recorded_issuer=expected, advertised=advertised
                        )
                    for issuer in ("", "https://other.example", "https://issuer.example/tenant/a"):
                        with self.assertRaises(RuntimeError):
                            validate_response_issuer(
                                [result, ("iss", issuer)],
                                recorded_issuer=expected,
                                advertised=advertised,
                            )
                    with self.assertRaises(RuntimeError):
                        validate_response_issuer(
                            [result, ("iss", expected), ("iss", expected)],
                            recorded_issuer=expected,
                            advertised=advertised,
                        )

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

    def test_challenge_scopes_are_authoritative_and_offline_access_requires_opt_in(self):
        endpoint = "https://mcp.example"

        def exchange(method, uri, body):
            if method == "POST":
                return 401, b"", 'Bearer scope="operation.write"'
            return (
                200,
                json.dumps(
                    {
                        "resource": endpoint,
                        "authorization_servers": ["https://issuer.example"],
                        "scopes_supported": ["basic.read"],
                    }
                ).encode(),
                None,
            )

        _, body, evidence = discover_metadata(
            metadata_role="protected_resource",
            identifier=endpoint,
            endpoint=endpoint,
            exchange=exchange,
        )
        resource = OAuthPublicMetadataDocument.from_bytes(
            body,
            metadata_role="protected_resource",
            source_uri=evidence["initial_uri"],
            discovery=evidence,
        )
        registration = SimpleNamespace(payload={"default_scopes": ["previous.read"]})
        with self.assertRaises(ValueError):
            OAuthPublicMetadataDocument(
                dict(resource.payload)
                | {
                    "public_document": dict(resource.payload["public_document"])
                    | {"resource": "https://different.example"}
                }
            )
        proof = SimpleNamespace(
            payload={
                "protected_resource_metadata_digest": resource.digest,
                "authorization_server_metadata_record": {
                    "public_document": {"scopes_supported": ["offline_access"]}
                },
            }
        )
        for allow, expected in (
            (False, ["operation.write", "previous.read"]),
            (True, ["offline_access", "operation.write", "previous.read"]),
        ):
            self.assertEqual(
                ceremony_requested_scopes(
                    registration=registration,
                    proof=proof,
                    resource=resource.payload,
                    allow_refresh=allow,
                ),
                expected,
            )
        self.assertEqual(
            ceremony_requested_scopes(
                registration=registration,
                proof=proof,
                resource=resource.payload,
                allow_refresh=False,
                previous_scopes=["earlier.write"],
            ),
            ["earlier.write", "operation.write", "previous.read"],
        )
        for previous in ("earlier.write", ["repeated", "repeated"], ["bad scope"], [None]):
            with self.subTest(previous=previous), self.assertRaises(ValueError):
                ceremony_requested_scopes(
                    registration=registration,
                    proof=proof,
                    resource=resource.payload,
                    allow_refresh=False,
                    previous_scopes=previous,
                )
        registration.payload["default_scopes"] = []
        self.assertEqual(
            ceremony_requested_scopes(
                registration=registration,
                proof=proof,
                resource=resource.payload,
                allow_refresh=True,
            ),
            [],
        )
        self.assertEqual(
            ceremony_requested_scopes(
                registration=registration,
                proof=proof,
                resource=resource.payload,
                allow_refresh=True,
                previous_scopes=["earlier.write"],
            ),
            ["earlier.write", "offline_access", "operation.write"],
        )
        proof.payload["protected_resource_metadata_digest"] = "sha256:" + "0" * 64
        with self.assertRaises(ValueError):
            ceremony_requested_scopes(
                registration=registration,
                proof=proof,
                resource=resource.payload,
                allow_refresh=True,
            )

    def test_actual_resource_probe_uses_only_fixed_public_bytes_and_retains_bearer_challenge(self):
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
        wire = FakeTlsSocket(
            response(
                b"",
                status=401,
                fields=(
                    (b"WWW-Authenticate", b'Basic realm="ignored"'),
                    (b"WWW-Authenticate", b'Bearer scope="read"'),
                ),
            )
        )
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
        self.assertEqual(parse_bearer_challenge(header), {"scopes": ["read"]})
        raw = b"".join(wire.sent)
        self.assertTrue(raw.startswith(b"POST / HTTP/1.1\r\n"))
        self.assertTrue(raw.endswith(MCP_DISCOVERY_BODY))
        self.assertNotIn(b"Authorization:", raw)
        self.assertNotIn(b"Cookie:", raw)

    def test_resource_probe_discards_repeated_edge_cookies_unread(self):
        # Shaped like HubSpot's CDN edge, which sets two cookies on every POST.
        import time
        from unittest.mock import patch

        from branespace.app.runtime.oauth.discovery_http import _ProbeTransport
        from branespace.app.runtime.oauth.metadata_http import OAuthPublicDnsResolver
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
            OAuthMetadataReadRequest,
        )
        from branespace.plugin_api.runtime.connection_authorization_v1.discovery import (
            parse_bearer_challenge,
        )
        from tests.contract.authorization.protocol.test_oauth_contracts import request
        from tests.support.extensions.mcp_gateway import public_dns
        from tests.unit.connections.test_oauth_metadata_http import FakeTlsSocket, response

        metadata = "https://mcp.example/.well-known/oauth-protected-resource"
        wire = FakeTlsSocket(
            response(
                b"",
                status=401,
                fields=(
                    (b"set-cookie", b"__cf_bm=edge; path=/; HttpOnly; Secure"),
                    (b"set-cookie", b"_cfuvid=edge; path=/; HttpOnly; Secure"),
                    (b"WWW-Authenticate", b'Bearer resource_metadata="' + metadata.encode() + b'"'),
                ),
            )
        )
        transport = _ProbeTransport(
            request=OAuthMetadataReadRequest(
                request() | {"deadline_epoch_ms": time.time_ns() // 1000000 + 30000}
            ),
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
        self.assertEqual(parse_bearer_challenge(header), {"resource_metadata": metadata})
        self.assertNotIn(b"Cookie:", b"".join(wire.sent))
