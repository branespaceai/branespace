import json
import unittest

from branespace.plugin_api.runtime.connection_authorization_v1.client_setup import (
    parse_client_setup_result,
)
from branespace.plugin_api.runtime.connection_authorization_v1.discovery import (
    MCP_DISCOVERY_BODY,
    discover_metadata,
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
