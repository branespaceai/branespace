import json
import unittest

from branespace.kernel.services.connections.oauth._discovery.metadata import (
    OAuthPublicMetadataDocument,
    metadata_discovery_origin,
)
from branespace.plugin_api.runtime.connection_authorization_v1.client_setup import (
    parse_client_setup_result,
)
from branespace.plugin_api.runtime.connection_authorization_v1.discovery import (
    MCP_DISCOVERY_BODY,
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

    def setUp(self):
        self.calls = []
        self.documents = {}
        self.challenge = None

    def exchange(self, method, uri, body):
        self.calls.append((method, uri))
        if method == "POST":
            self.assertEqual(body, MCP_DISCOVERY_BODY)
            return (401, b"", self.challenge) if self.challenge else (405, b"", None)
        self.assertEqual((method, body), ("GET", None))
        if uri not in self.documents:
            return 404, b"", None
        return 200, json.dumps(self.documents[uri]).encode(), None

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
        self.documents[candidates[-1]] = {
            "issuer": issuer,
            "authorization_endpoint": issuer + "/authorize",
            "token_endpoint": issuer + "/token",
            "response_types_supported": ["code"],
            "code_challenge_methods_supported": ["S256"],
        }
        status, body, evidence = discover_metadata(
            metadata_role="authorization_server",
            identifier=issuer,
            endpoint="https://resource.example/mcp",
            exchange=self.exchange,
        )
        observed = OAuthPublicMetadataDocument.from_bytes(
            body, metadata_role="authorization_server", source_uri=candidates[0], discovery=evidence
        )
        self.assertEqual(status, 200)
        self.assertEqual(self.calls, [("GET", uri) for uri in candidates])
        self.assertEqual(observed.payload["source_uri"], candidates[-1])
        self.assertEqual(metadata_discovery_origin(observed), candidates[0])

    def discover(self, endpoint, resource=None):
        role = "protected_resource" if resource is None else "authorization_server"
        status, body, evidence = discover_metadata(
            metadata_role=role,
            identifier=endpoint if resource is None else resource["authorization_servers"][0],
            endpoint=endpoint,
            exchange=self.exchange,
        )
        self.assertEqual(status, 200)
        return parse_client_setup_result(
            role=role,
            source_uri=evidence["initial_uri"],
            status=status,
            body=body,
            endpoint=endpoint,
            callback_uri=None,
            metadata=resource,
            discovery=evidence,
        )

    def test_resource_challenge_takes_precedence_and_preserves_scopes(self):
        endpoint, hint = "https://resource.example/mcp", "https://resource.example/auth/info"
        self.challenge = f'Bearer resource_metadata="{hint}", scope="files:read"'
        self.documents[hint] = {
            "resource": endpoint,
            "authorization_servers": ["https://auth.example"],
        }
        resource = self.discover(endpoint)
        self.assertEqual(self.calls, [("POST", endpoint), ("GET", hint)])
        challenge = resource["discovery_document"]["discovery"]["challenge"]
        self.assertEqual(challenge["scopes"], ["files:read"])

    def test_wrong_issuer_stops_without_trying_another_document(self):
        issuer = "https://auth.example"
        uri = issuer + "/.well-known/oauth-authorization-server"
        self.documents[uri] = {
            "issuer": "https://wrong.example",
            "authorization_endpoint": "https://wrong.example/a",
            "token_endpoint": "https://wrong.example/t",
            "response_types_supported": ["code"],
        }
        with self.assertRaisesRegex(ValueError, "issuer_mismatch"):
            discover_metadata(
                metadata_role="authorization_server",
                identifier=issuer,
                endpoint="https://resource.example/mcp",
                exchange=self.exchange,
            )
        self.assertEqual(self.calls, [("GET", uri)])

    def test_resource_root_fallback(self):
        endpoint = "https://resource.example/team/mcp"
        candidates = metadata_candidates(endpoint, metadata_role="protected_resource")
        self.documents[candidates[-1]] = {
            "resource": endpoint,
            "authorization_servers": ["https://auth.example"],
        }
        self.discover(endpoint)
        self.assertEqual(self.calls, [("POST", endpoint), *(("GET", uri) for uri in candidates)])

    def test_nested_resource_uses_root_challenge_without_requesting_issuer_scopes(self):
        issuer = "https://mcp.example/"
        endpoint = issuer + "v1/mcp"
        hint = issuer + ".well-known/oauth-protected-resource"
        server = issuer + ".well-known/oauth-authorization-server"
        self.challenge = f'Bearer resource_metadata="{hint}"'
        self.documents[hint] = {
            "resource": endpoint,
            "authorization_servers": [issuer],
            "bearer_methods_supported": ["header"],
            "scopes_supported": [],
        }
        self.documents[server] = {
            "issuer": issuer,
            "authorization_endpoint": issuer + "authorize",
            "token_endpoint": issuer + "token",
            "registration_endpoint": issuer + "register",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": [
                "none",
                "client_secret_basic",
                "client_secret_post",
            ],
            "scopes_supported": ["offline_access"],
            "client_id_metadata_document_supported": True,
        }
        resource = self.discover(endpoint)
        setup = self.discover(endpoint, resource)
        self.assertEqual(self.calls, [("POST", endpoint), ("GET", hint), ("GET", server)])
        self.assertEqual((setup["resource"], setup["issuer"]), (endpoint, issuer))
        self.assertEqual(setup["registration_endpoint"], issuer + "register")
        self.assertTrue(setup["client_metadata_document_supported"])
        self.assertTrue(setup["supports_refresh"])
        self.assertTrue(setup["offline_access_supported"])
        self.assertEqual(setup["scopes"], [])
