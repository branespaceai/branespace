import json
import unittest

from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.metadata import (
    OAuthPublicMetadataDocument,
    metadata_discovery_origin,
)
from branespace.plugin_api.runtime.connection_authorization_v1.discovery import (
    discover_metadata,
    metadata_candidates,
    parse_bearer_challenge,
)


class OAuthDiscoveryTests(unittest.TestCase):
    def test_challenge_parses_multiple_schemes_and_quoted_commas(self):
        value = parse_bearer_challenge(
            'Basic realm="legacy", Bearer realm="files, work", '
            'resource_metadata="https://resource.example/auth/info", scope="files:read files:write"'
        )
        self.assertEqual(value["scopes"], ["files:read", "files:write"])
        self.assertEqual(value["resource_metadata"], "https://resource.example/auth/info")
        for header in (
            'Bearer scope="a", scope="b"',
            'Bearer realm="a", Bearer realm="b"',
            'Bearer resource_metadata="http://localhost/private"',
            'Bearer scope="open',
        ):
            with self.subTest(header=header), self.assertRaises(ValueError):
                parse_bearer_challenge(header)

    def test_issuer_discovery_tries_oauth_then_both_oidc_paths(self):
        issuer = "https://auth.example/tenant"
        candidates = metadata_candidates(issuer, metadata_role="authorization_server")
        self.assertEqual(
            candidates,
            (
                "https://auth.example/.well-known/oauth-authorization-server/tenant",
                "https://auth.example/.well-known/openid-configuration/tenant",
                "https://auth.example/tenant/.well-known/openid-configuration",
            ),
        )
        document = {
            "issuer": issuer,
            "authorization_endpoint": issuer + "/authorize",
            "token_endpoint": issuer + "/token",
            "response_types_supported": ["code"],
            "code_challenge_methods_supported": ["S256"],
        }
        calls = []

        def exchange(method, uri, body):
            calls.append(uri)
            return (
                (200, json.dumps(document).encode(), None)
                if uri == candidates[-1]
                else (404, b"", None)
            )

        status, body, evidence = discover_metadata(
            metadata_role="authorization_server",
            identifier=issuer,
            endpoint="https://resource.example/mcp",
            exchange=exchange,
        )
        observed = OAuthPublicMetadataDocument.from_bytes(
            body, metadata_role="authorization_server", source_uri=candidates[0], discovery=evidence
        )
        self.assertEqual(status, 200)
        self.assertEqual(calls, list(candidates))
        self.assertEqual(observed.payload["source_uri"], candidates[-1])
        self.assertEqual(metadata_discovery_origin(observed), candidates[0])

    def test_resource_challenge_takes_precedence_and_preserves_scopes(self):
        endpoint, hint = "https://resource.example/mcp", "https://resource.example/auth/info"
        calls = []

        def exchange(method, uri, body):
            calls.append((method, uri))
            if method == "POST":
                return 401, b"", f'Bearer resource_metadata="{hint}", scope="files:read"'
            return (
                200,
                json.dumps(
                    {"resource": endpoint, "authorization_servers": ["https://auth.example"]}
                ).encode(),
                None,
            )

        _, body, evidence = discover_metadata(
            metadata_role="protected_resource",
            identifier=endpoint,
            endpoint=endpoint,
            exchange=exchange,
        )
        document = OAuthPublicMetadataDocument.from_bytes(
            body,
            metadata_role="protected_resource",
            source_uri=metadata_candidates(endpoint, metadata_role="protected_resource")[0],
            discovery=evidence,
        )
        self.assertEqual(calls, [("POST", endpoint), ("GET", hint)])
        self.assertEqual(document.payload["discovery"]["challenge"]["scopes"], ["files:read"])

    def test_wrong_issuer_stops_without_trying_another_document(self):
        calls = []

        def exchange(method, uri, body):
            calls.append(uri)
            return (
                200,
                json.dumps(
                    {
                        "issuer": "https://wrong.example",
                        "authorization_endpoint": "https://wrong.example/a",
                        "token_endpoint": "https://wrong.example/t",
                        "response_types_supported": ["code"],
                    }
                ).encode(),
                None,
            )

        with self.assertRaisesRegex(ValueError, "issuer_mismatch"):
            discover_metadata(
                metadata_role="authorization_server",
                identifier="https://auth.example",
                endpoint="https://resource.example/mcp",
                exchange=exchange,
            )
        self.assertEqual(len(calls), 1)

    def test_resource_root_fallback(self):
        endpoint = "https://resource.example/team/mcp"
        candidates = metadata_candidates(endpoint, metadata_role="protected_resource")
        calls = []

        def exchange(method, uri, body):
            calls.append(uri)
            if method == "POST":
                return 405, b"", None
            if uri == candidates[0]:
                return 404, b"", None
            return (
                200,
                json.dumps(
                    {"resource": endpoint, "authorization_servers": ["https://auth.example"]}
                ).encode(),
                None,
            )

        _, body, evidence = discover_metadata(
            metadata_role="protected_resource",
            identifier=endpoint,
            endpoint=endpoint,
            exchange=exchange,
        )
        OAuthPublicMetadataDocument.from_bytes(
            body, metadata_role="protected_resource", source_uri=candidates[0], discovery=evidence
        )
        self.assertEqual(calls, [endpoint, *candidates])
