from __future__ import annotations

import json
import unittest

from fastapi.testclient import TestClient

from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.governance.channel_setup.contracts import (
    ChannelSetupEndpointConflict,
    ChannelSetupEndpointInvalid,
    ChannelSetupEndpointUnavailable,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService

AUTHORIZATION = {
    "Authorization": "Bearer channel-setup-test",
    "Origin": "http://127.0.0.1:8080",
}
CATALOG_PATH = "/api/v1/channels/setup/catalog"
COMMAND_PATH = "/api/v1/channels/setup/command"
COMMAND = {
    "action_id": "channel-setup-action-1",
    "presenter_session_id": "11111111-1111-4111-8111-111111111111",
    "operation": "review_pair",
    "plugin_id": "ai.example.channel",
    "payload": {"destination": {"label": "private-destination-sentinel"}},
}


class HttpChannelSetupTests(unittest.TestCase):
    def test_catalog_requires_authority_and_is_not_cached(self) -> None:
        endpoint = _Endpoint()
        client = TestClient(_route_app(endpoint))
        denied = client.get(CATALOG_PATH)
        response = client.get(CATALOG_PATH, headers=AUTHORIZATION)

        self.assertEqual(denied.status_code, 401, denied.text)
        self.assertEqual(denied.headers["cache-control"], "no-store")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json(), {"schema_version": 1, "channels": []})
        self.assertEqual(endpoint.catalog_calls, 1)

    def test_denied_authority_precedes_private_body_read(self) -> None:
        endpoint = _Endpoint()
        response = TestClient(_route_app(endpoint, allowed=False)).post(
            COMMAND_PATH, headers=AUTHORIZATION, content='{"private-sentinel":'
        )

        self.assertEqual(response.status_code, 401, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("private-sentinel", response.text)
        self.assertEqual(endpoint.command_calls, [])

    def test_exactly_one_authorization_header_is_required(self) -> None:
        for headers in (
            {},
            [("Authorization", "Bearer first"), ("Authorization", "Bearer second")],
        ):
            with self.subTest(headers=len(headers)):
                endpoint = _Endpoint()
                response = TestClient(_route_app(endpoint)).post(
                    COMMAND_PATH, headers=headers, json=COMMAND
                )
                self.assertEqual(response.status_code, 401, response.text)
                self.assertEqual(endpoint.command_calls, [])

    def test_command_preserves_verified_scope_and_body_scoped_coordinates(self) -> None:
        endpoint = _Endpoint()
        response = TestClient(_route_app(endpoint, scope="local-node:exact-scope")).post(
            COMMAND_PATH, headers=AUTHORIZATION, json=COMMAND
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            endpoint.command_calls,
            [
                COMMAND
                | {
                    "route_id": None,
                    "authority_scope": "local-node:exact-scope",
                    "request_origin": "http://127.0.0.1:8080",
                }
            ],
        )
        self.assertNotIn("destination", str(response.request.url))

    def test_unconfigured_scope_or_endpoint_fails_closed(self) -> None:
        endpoint = _Endpoint()
        for app in (_route_app(endpoint, scope=None), _route_app(None)):
            with self.subTest(app=app):
                response = TestClient(app).post(
                    COMMAND_PATH, headers=AUTHORIZATION, json=COMMAND
                )
                self.assertEqual(response.status_code, 503, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(endpoint.command_calls, [])

    def test_strict_request_validation_does_not_echo_private_fields(self) -> None:
        invalid_requests = (
            COMMAND | {"private-sentinel": "hidden"},
            COMMAND | {"operation": "arbitrary_effect"},
            COMMAND | {"action_id": " padded "},
            COMMAND | {"plugin_id": "x" * 256},
            COMMAND | {"route_id": 14},
            COMMAND | {"presenter_session_id": "not-a-session"},
            COMMAND | {"payload": []},
            COMMAND | {"payload": {"private-sentinel": float("inf")}},
        )
        for body in invalid_requests:
            with self.subTest(body=next(reversed(body))):
                endpoint = _Endpoint()
                # Raw JSON allows testing non-finite input that the client refuses to encode.
                response = TestClient(_route_app(endpoint)).post(
                    COMMAND_PATH,
                    headers=AUTHORIZATION,
                    content=json.dumps(body),
                )
                self.assertEqual(response.status_code, 422, response.text)
                self.assertNotIn("private-sentinel", response.text)
                self.assertEqual(endpoint.command_calls, [])

    def test_exactly_one_origin_is_required_before_private_body_read(self) -> None:
        for origins in ([], ["http://first", "http://second"]):
            with self.subTest(origin_count=len(origins)):
                endpoint = _Endpoint()
                response = TestClient(_route_app(endpoint)).post(
                    COMMAND_PATH,
                    headers=[("Authorization", "Bearer test")]
                    + [("Origin", origin) for origin in origins],
                    content='{"private-sentinel":',
                )
                self.assertEqual(response.status_code, 401, response.text)
                self.assertNotIn("private-sentinel", response.text)
                self.assertEqual(endpoint.command_calls, [])

    def test_duplicate_json_keys_are_rejected_before_dispatch(self) -> None:
        endpoint = _Endpoint()
        response = TestClient(_route_app(endpoint)).post(
            COMMAND_PATH,
            headers=AUTHORIZATION,
            content='{"action_id":"one","action_id":"two","operation":"confirm"}',
        )

        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(endpoint.command_calls, [])

    def test_request_size_is_bounded_before_dispatch(self) -> None:
        endpoint = _Endpoint()
        response = TestClient(_route_app(endpoint)).post(
            COMMAND_PATH,
            headers=AUTHORIZATION,
            json=COMMAND | {"payload": {"value": "x" * (64 * 1_024)}},
        )

        self.assertEqual(response.status_code, 413, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(endpoint.command_calls, [])

    def test_endpoint_failures_are_sanitized(self) -> None:
        for failure_type, status in (
            (ChannelSetupEndpointInvalid, 422),
            (ChannelSetupEndpointConflict, 409),
            (ChannelSetupEndpointUnavailable, 503),
            (RuntimeError, 503),
        ):
            with self.subTest(failure=failure_type.__name__):
                endpoint = _Endpoint(failure=failure_type("private-exception-sentinel"))
                response = TestClient(_route_app(endpoint)).post(
                    COMMAND_PATH, headers=AUTHORIZATION, json=COMMAND
                )
                self.assertEqual(response.status_code, status, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn("private-exception-sentinel", response.text)
                self.assertEqual(len(endpoint.command_calls), 1)

    def test_oversized_or_non_json_response_is_withheld(self) -> None:
        for result in ({"value": "x" * (1_024 * 1_024)}, {"value": object()}):
            with self.subTest(result_type=type(result["value"]).__name__):
                endpoint = _Endpoint(result=result)
                response = TestClient(_route_app(endpoint)).get(
                    CATALOG_PATH, headers=AUTHORIZATION
                )
                self.assertEqual(response.status_code, 503, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertEqual(response.json(), {"detail": "Channel setup is unavailable."})


def _route_app(endpoint, *, allowed=True, scope="local-node:test"):
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=FakeAuthorityVerifier(
                allowed=allowed, authority_scope=scope
            ),
            channel_setup_endpoint=endpoint,
        )
    )


class _Endpoint:
    def __init__(self, *, failure=None, result=None):
        self.failure = failure
        self.result = {"schema_version": 1, "channels": []} if result is None else result
        self.catalog_calls = 0
        self.command_calls = []

    def catalog(self):
        self.catalog_calls += 1
        if self.failure:
            raise self.failure
        return self.result

    def command(self, **values):
        self.command_calls.append(values)
        if self.failure:
            raise self.failure
        return {"schema_version": 1, "state": "review"}


if __name__ == "__main__":
    unittest.main()
