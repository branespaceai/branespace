"""Callback ingress privacy and exact listener binding through the assembled HTTP surface."""

import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from branespace.app.server.features.governance.connections.oauth import AppOAuthCallbackEndpoint
from branespace.app.services.governance.authorizations.lifecycle.commands import (
    authorization_status,
)
from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService


def callback_client(endpoint, verifier=None):
    app = create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(KernelStatus(checks=())),
            oauth_callback_endpoint=endpoint,
            local_http_command_authority_verifier=verifier,
        )
    )
    return TestClient(app, base_url="http://127.0.0.1:8765")


class OAuthHttpCallbackTests(unittest.TestCase):
    def test_setup_requires_authority_exact_origin_and_closed_bounded_requests(self):
        identity = "conn_11111111111111111111111111111111"
        endpoint = Mock()
        endpoint.authorization_setup.return_value = {
            "schema_version": 1,
            "connection_id": identity,
            "request_id": None,
            "step": "idle",
            "options": None,
            "review": None,
        }
        client = callback_client(endpoint, FakeAuthorityVerifier())
        path = f"/api/v1/connections/{identity}/oauth/inspect"
        presenter = {
            "presenter_session_id": "11111111-1111-4111-8111-111111111111",
            "host_generation_id": "22222222-2222-4222-8222-222222222222",
        }
        body = {"presenter": presenter}
        headers = {"Authorization": "Bearer fixture", "Origin": "http://127.0.0.1:8766"}
        for target, payload, authority in (
            (path, body, {}),
            (path, body, {"Authorization": "Bearer fixture"}),
            (path + "?token=private", body, headers),
            (path, body | {"approve": True}, headers),
        ):
            self.assertIn(
                client.post(target, json=payload, headers=authority).status_code, (401, 422)
            )
        endpoint.authorization_setup.assert_not_called()
        result = client.post(path, json=body, headers=headers)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers["cache-control"], "no-store")
        endpoint.authorization_setup.assert_called_once_with(
            action="inspect",
            connection_id=identity,
            values=body,
            shell_origin="http://127.0.0.1:8766",
        )
        endpoint.authorization_setup.return_value["token"] = "private-value"
        refused = client.post(path, json=body, headers=headers)
        self.assertEqual(refused.status_code, 503)
        self.assertNotIn("private-value", refused.text)

    def test_local_actions_require_exact_operation_or_authorization_fences(self):
        identity = "conn_11111111111111111111111111111111"
        endpoint = Mock()
        endpoint.authorization_action.return_value = authorization_status(None, identity)
        client = callback_client(endpoint, FakeAuthorityVerifier())
        prefix = f"/api/v1/connections/{identity}/oauth/actions/"
        headers = {"Authorization": "Bearer fixture"}
        for action in ("disconnect", "cancel", "reconcile"):
            refused = client.post(prefix + action, json={}, headers=headers)
            self.assertEqual(refused.status_code, 422)
        endpoint.authorization_action.assert_not_called()
        body = {
            "authorization_id": "11111111-1111-4111-8111-111111111111",
            "expected_authorization_revision": 8,
            "expected_lease_generation": 3,
        }
        result = client.post(prefix + "disconnect", json=body, headers=headers)
        self.assertEqual(result.status_code, 200)
        endpoint.authorization_action.assert_called_once_with(
            action="disconnect",
            connection_id=identity,
            values=body,
        )

    def test_status_requires_command_authority_and_returns_only_closed_no_store_metadata(self):
        identity = "conn_11111111111111111111111111111111"
        endpoint = Mock()
        endpoint.inspect_authorization.return_value = authorization_status(None, identity)
        client = callback_client(endpoint, FakeAuthorityVerifier())
        path = f"/api/v1/connections/{identity}/oauth"
        refused = client.get(path)
        self.assertEqual(refused.status_code, 401)
        self.assertEqual(refused.headers["cache-control"], "no-store")
        endpoint.inspect_authorization.assert_not_called()
        response = client.get(path, headers={"Authorization": "Bearer fixture"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json(), authorization_status(None, identity))
        endpoint.consume_callback.assert_not_called()

    def test_status_rejects_unknown_fields_and_invalid_inputs_without_exposing_values(self):
        identity = "conn_11111111111111111111111111111111"
        endpoint = Mock()
        endpoint.inspect_authorization.return_value = dict(
            authorization_status(None, identity), token="private-forbidden-field"
        )
        client = callback_client(endpoint, FakeAuthorityVerifier())
        path = f"/api/v1/connections/{identity}/oauth"
        headers = {"Authorization": "Bearer fixture"}
        for target, extra in (
            (path + "?scope=private", {}),
            (path, {"Idempotency-Key": "read-key"}),
        ):
            invalid = client.get(target, headers=headers | extra)
            self.assertEqual(invalid.status_code, 422)
            self.assertEqual(invalid.headers["cache-control"], "no-store")
        endpoint.inspect_authorization.assert_not_called()
        refused = client.get(path, headers=headers)
        self.assertEqual(refused.status_code, 503)
        self.assertNotIn("private-forbidden-field", refused.text)
        self.assertEqual(refused.headers["cache-control"], "no-store")

    def test_success_rejection_and_replay_use_one_fixed_private_completion_page(self):
        endpoint = Mock()
        endpoint.consume_callback.side_effect = (None, ValueError("private-provider-error"))
        client = callback_client(endpoint)
        first = client.get(
            "/api/v1/oauth/callback?code=private-code&state=private-state&iss=private-issuer"
        )
        rejected = client.get("/api/v1/oauth/callback?error_description=private-error")
        complete = client.get("/api/v1/oauth/complete?code=private-code")
        self.assertEqual(first.text, rejected.text)
        self.assertEqual(first.text, complete.text)
        self.assertEqual(endpoint.consume_callback.call_count, 2)
        self.assertEqual(
            endpoint.consume_callback.call_args_list[0].kwargs,
            {
                "scheme": "http",
                "authority": b"127.0.0.1:8765",
                "query": b"code=private-code&state=private-state&iss=private-issuer",
            },
        )
        for response in (first, rejected, complete):
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertEqual(response.headers["referrer-policy"], "no-referrer")
            self.assertIn("default-src 'none'", response.headers["content-security-policy"])
            self.assertIn('history.replaceState(null,"","/api/v1/oauth/complete")', response.text)
            self.assertNotIn("private-", response.text + str(response.headers))
            self.assertNotIn("set-cookie", response.headers)

    def test_duplicate_host_encoded_path_and_oversized_query_never_reach_the_coordinator(self):
        endpoint = Mock()
        client = callback_client(endpoint)
        for path, headers in (
            (
                "/api/v1/oauth/callback?state=x",
                [("Host", "127.0.0.1:8765"), ("Host", "evil.example")],
            ),
            ("/api/v1/oauth/%63allback?state=x", None),
            ("/api/v1/oauth/callback", None),
        ):
            with self.subTest(path=path[:50]):
                response = client.get(path, headers=headers)
                self.assertEqual(response.status_code, 200)

        # HTTPX rejects oversized URLs before ingress; exercise the ASGI size boundary directly.
        async def oversized(scope, receive, send):
            scope["query_string"] = b"x" * 65537
            await client.app(scope, receive, send)

        response = TestClient(oversized).get("/api/v1/oauth/callback")
        self.assertEqual(response.status_code, 200)
        endpoint.consume_callback.assert_not_called()

    def test_app_boundary_checks_exact_fixed_origin_before_opening_saved_state(self):
        endpoint = AppOAuthCallbackEndpoint(
            app_home=None,
            storage_provider=Mock(),
            plugin_source_roots=(),
            mounted_runtime=None,
            core_port=8765,
        )
        with patch(
            "branespace.app.server.features.governance.connections.oauth.open_oauth_callback"
        ) as opened:
            for scheme, authority in (
                ("https", b"127.0.0.1:8765"),
                ("http", b"127.0.0.1:8766"),
                ("http", b"localhost:8765"),
                ("http", b"evil.example"),
            ):
                endpoint.consume_callback(
                    query=b"private-state", scheme=scheme, authority=authority
                )
            opened.assert_not_called()
