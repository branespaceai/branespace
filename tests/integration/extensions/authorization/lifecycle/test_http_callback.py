"""Callback ingress privacy and exact listener binding through the assembled HTTP surface."""

import unittest
from unittest.mock import Mock

from fastapi.testclient import TestClient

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
