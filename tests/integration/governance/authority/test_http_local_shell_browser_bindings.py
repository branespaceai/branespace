from __future__ import annotations

import asyncio
import json
import unittest
from threading import Event

from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from branespace.app.services.governance.local_access.browser_bindings.contracts import (
    BrowserBindingProtocolError,
)
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.governance.local_access.browser_binding_routes import (
    BrowserBindingHttpError,
)
from branespace.surfaces.http.features.governance.local_access.contracts import (
    BrowserBindingHttpProjection,
)
from tests.support.http.fakes import StaticStatusService

SHELL_ORIGIN = "http://127.0.0.1:5173"
SHELL_HOST = "127.0.0.1:5173"
BINDING_ID = "10000000-0000-4000-8000-000000000001"
REGISTRATION_REQUEST_ID = "10000000-0000-4000-8000-000000000002"
PRESENTER_ID = "10000000-0000-4000-8000-000000000003"

REGISTRATION_REQUEST = {
    "schema": "shell.browser_binding.registration_challenge_request.v2",
    "version": 2,
    "binding_id": BINDING_ID,
    "registration_request_id": REGISTRATION_REQUEST_ID,
    "launch_presenter_session_id": PRESENTER_ID,
    "credential_schema": "shell.browser_binding_credential.ecdsa_p256.v2",
    "public_spki_base64url": "A" * 122,
}


class StubBrowserBindingEndpoint:
    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []
        self.failure: BaseException | None = None

    def accepts_origin(self, *, origin: str) -> bool:
        self.calls.append(("origin", origin))
        return origin == SHELL_ORIGIN

    def accepts_shell_host(self, *, shell_host: str) -> bool:
        self.calls.append(("host", shell_host))
        return shell_host == SHELL_HOST

    def create_registration_challenge(
        self, payload: dict[str, object]
    ) -> BrowserBindingHttpProjection:
        self.calls.append(("registration-challenge", payload))
        if self.failure is not None:
            raise self.failure
        return BrowserBindingHttpProjection(
            status_code=201,
            payload={
                "schema": "shell.browser_binding.registration_challenge_result.v2",
                "version": 2,
            },
        )

    def complete_registration(self, payload: dict[str, object]) -> BrowserBindingHttpProjection:
        self.calls.append(("registration", payload))
        return BrowserBindingHttpProjection(status_code=201, payload={"registered": True})

    def create_renewal_challenge(
        self, *, binding_id: str, payload: dict[str, object]
    ) -> BrowserBindingHttpProjection:
        self.calls.append(("renewal-challenge", (binding_id, payload)))
        return BrowserBindingHttpProjection(status_code=201, payload={"created": True})

    def complete_renewal(
        self, *, binding_id: str, payload: dict[str, object]
    ) -> BrowserBindingHttpProjection:
        self.calls.append(("renewal", (binding_id, payload)))
        return BrowserBindingHttpProjection(status_code=201, payload={"renewed": True})

    def create_pairing_challenge(
        self, *, binding_id: str, payload: dict[str, object]
    ) -> BrowserBindingHttpProjection:
        self.calls.append(("pairing-challenge", (binding_id, payload)))
        return BrowserBindingHttpProjection(status_code=201, payload={"created": True})

    def complete_pairing(
        self, *, binding_id: str, payload: dict[str, object]
    ) -> BrowserBindingHttpProjection:
        self.calls.append(("pairing", (binding_id, payload)))
        return BrowserBindingHttpProjection(status_code=201, payload={"paired": True})

    def create_management_challenge(
        self, *, binding_id: str, payload: dict[str, object]
    ) -> BrowserBindingHttpProjection:
        self.calls.append(("management-challenge", (binding_id, payload)))
        return BrowserBindingHttpProjection(status_code=201, payload={"created": True})

    def complete_inventory(
        self, *, binding_id: str, payload: dict[str, object]
    ) -> BrowserBindingHttpProjection:
        self.calls.append(("inventory", (binding_id, payload)))
        return BrowserBindingHttpProjection(status_code=200, payload={"bindings": []})

    def complete_revocation(
        self, *, binding_id: str, payload: dict[str, object]
    ) -> BrowserBindingHttpProjection:
        self.calls.append(("revocation", (binding_id, payload)))
        return BrowserBindingHttpProjection(status_code=201, payload={"revoked": True})


class HttpLocalShellBrowserBindingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.endpoint = StubBrowserBindingEndpoint()
        self.client = TestClient(_app(self.endpoint))

    def test_waiting_renewal_does_not_block_unrelated_http_requests(self) -> None:
        entered, release, finished = Event(), Event(), Event()

        class WaitingEndpoint(StubBrowserBindingEndpoint):
            def complete_renewal(self, *, binding_id, payload):
                entered.set()
                try:
                    if not release.wait(2):
                        raise TimeoutError("test renewal was not released")
                    return super().complete_renewal(binding_id=binding_id, payload=payload)
                finally:
                    finished.set()

        async def scenario():
            endpoint = WaitingEndpoint()
            async with AsyncClient(
                transport=ASGITransport(app=_app(endpoint)), base_url="http://testserver"
            ) as client:
                renewal = asyncio.create_task(
                    client.post(
                        f"/api/v2/shell/browser-bindings/{BINDING_ID}/renewals",
                        headers={"Origin": SHELL_ORIGIN, "Branespace-Shell-Host": SHELL_HOST},
                        json={"schema": "test-proof"},
                    )
                )
                try:
                    self.assertTrue(await asyncio.to_thread(entered.wait, 1))
                    status = await asyncio.wait_for(client.get("/api/v1/status"), 1)
                    self.assertEqual(status.status_code, 200)
                    self.assertFalse(finished.is_set(), "renewal blocked the HTTP event loop")
                finally:
                    release.set()
                    response = await renewal
                self.assertEqual(response.status_code, 201)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertEqual(sum(call[0] == "renewal" for call in endpoint.calls), 1)

        asyncio.run(scenario())

    def test_registration_challenge_requires_authority_and_exact_proxy_context(self) -> None:
        response = self.client.post(
            "/api/v2/shell/browser-bindings/registration-challenges",
            headers={
                "Authorization": "Bearer local-secret",
                "Origin": SHELL_ORIGIN,
                "Branespace-Shell-Host": SHELL_HOST,
            },
            json=REGISTRATION_REQUEST,
        )

        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            response.json(),
            {
                "schema": "shell.browser_binding.registration_challenge_result.v2",
                "version": 2,
            },
        )
        self.assertEqual(
            self.endpoint.calls,
            [
                ("origin", SHELL_ORIGIN),
                ("host", SHELL_HOST),
                ("registration-challenge", REGISTRATION_REQUEST),
            ],
        )

    def test_context_and_authority_reject_before_body_read_or_endpoint_mutation(self) -> None:
        cases = (
            (
                "origin",
                {
                    "Authorization": "Bearer local-secret",
                    "Origin": "http://localhost:5173",
                    "Branespace-Shell-Host": SHELL_HOST,
                },
                403,
                "origin_mismatch",
            ),
            (
                "host",
                {
                    "Authorization": "Bearer local-secret",
                    "Origin": SHELL_ORIGIN,
                    "Branespace-Shell-Host": "127.0.0.1:9999",
                },
                421,
                "host_misdirected",
            ),
            (
                "authority",
                {
                    "Origin": SHELL_ORIGIN,
                    "Branespace-Shell-Host": SHELL_HOST,
                },
                401,
                "authority_required",
            ),
        )
        for label, headers, status, code in cases:
            with self.subTest(label=label):
                self.endpoint.calls.clear()
                response = self.client.post(
                    "/api/v2/shell/browser-bindings/registration-challenges",
                    headers=headers,
                    content="PRIVATE MALFORMED BODY",
                )
                self.assertEqual(response.status_code, status, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertEqual(response.json()["code"], code)
                self.assertNotIn("detail", response.json())
                self.assertNotIn("PRIVATE", response.text)
                self.assertFalse(
                    any(call[0] == "registration-challenge" for call in self.endpoint.calls)
                )

    def test_renewal_forbids_even_a_current_bearer_before_parsing(self) -> None:
        response = self.client.post(
            f"/api/v2/shell/browser-bindings/{BINDING_ID}/renewal-challenges",
            headers={
                "Authorization": "Bearer local-secret",
                "Origin": SHELL_ORIGIN,
                "Branespace-Shell-Host": SHELL_HOST,
            },
            content="PRIVATE MALFORMED BODY",
        )

        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["code"], "invalid_request")
        self.assertNotIn("detail", response.json())
        self.assertNotIn("PRIVATE", response.text)
        self.assertFalse(any(call[0] == "renewal-challenge" for call in self.endpoint.calls))

    def test_body_is_bounded_duplicate_free_and_exact_json_media_type(self) -> None:
        headers = {
            "Authorization": "Bearer local-secret",
            "Origin": SHELL_ORIGIN,
            "Branespace-Shell-Host": SHELL_HOST,
        }
        duplicate = json.dumps(REGISTRATION_REQUEST)[:-1] + ',"binding_id":"other"}'
        responses = (
            self.client.post(
                "/api/v2/shell/browser-bindings/registration-challenges",
                headers={**headers, "Content-Type": "application/json; charset=utf-8"},
                content=json.dumps(REGISTRATION_REQUEST),
            ),
            self.client.post(
                "/api/v2/shell/browser-bindings/registration-challenges",
                headers={**headers, "Content-Type": "application/json"},
                content=duplicate,
            ),
            self.client.post(
                "/api/v2/shell/browser-bindings/registration-challenges",
                headers={**headers, "Content-Type": "application/json"},
                content=b"{" + b" " * 16_384,
            ),
        )

        self.assertEqual([response.status_code for response in responses], [415, 400, 400])
        self.assertEqual(
            [response.json()["code"] for response in responses],
            ["media_type_unsupported", "invalid_request", "invalid_request"],
        )
        self.assertTrue(all("detail" not in response.json() for response in responses))
        self.assertFalse(any(call[0] == "registration-challenge" for call in self.endpoint.calls))

    def test_endpoint_failure_is_fail_closed_without_leaking_the_cause(self) -> None:
        self.endpoint.failure = RuntimeError("PRIVATE COORDINATOR FAILURE")
        response = self.client.post(
            "/api/v2/shell/browser-bindings/registration-challenges",
            headers={
                "Authorization": "Bearer local-secret",
                "Origin": SHELL_ORIGIN,
                "Branespace-Shell-Host": SHELL_HOST,
            },
            json=REGISTRATION_REQUEST,
        )

        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.json()["code"], "coordinator_unavailable")
        self.assertNotIn("detail", response.json())
        self.assertNotIn("PRIVATE", response.text)

    def test_pairing_and_management_require_bearer_before_body_parsing(self) -> None:
        paths = (
            f"/api/v2/shell/browser-bindings/{BINDING_ID}/pairing-challenges",
            f"/api/v2/shell/browser-bindings/{BINDING_ID}/pairings",
            f"/api/v2/shell/browser-bindings/{BINDING_ID}/management-challenges",
            f"/api/v2/shell/browser-bindings/{BINDING_ID}/inventory",
            f"/api/v2/shell/browser-bindings/{BINDING_ID}/revocations",
        )
        for path in paths:
            with self.subTest(path=path):
                self.endpoint.calls.clear()
                response = self.client.post(
                    path,
                    headers={
                        "Origin": SHELL_ORIGIN,
                        "Branespace-Shell-Host": SHELL_HOST,
                    },
                    content="PRIVATE MALFORMED BODY",
                )
                self.assertEqual(response.status_code, 401, response.text)
                self.assertEqual(response.json()["code"], "authority_required")
                self.assertNotIn("PRIVATE", response.text)
                self.assertFalse(
                    any(call[0] not in {"origin", "host"} for call in self.endpoint.calls)
                )

    def test_wrong_method_and_unknown_route_use_the_closed_v2_error_contract(self) -> None:
        for code in (
            "invalid_request",
            "authority_required",
            "origin_mismatch",
            "route_not_found",
            "method_unsupported",
            "media_type_unsupported",
            "host_misdirected",
            "coordinator_unavailable",
        ):
            surface = BrowserBindingHttpError(code).projection
            application = BrowserBindingProtocolError(code)
            self.assertEqual(surface.status_code, application.status_code)
            self.assertEqual(dict(surface.payload), application.to_payload())
        responses = (
            self.client.get("/api/v2/shell/browser-bindings/registration-challenges"),
            self.client.post(
                "/api/v2/shell/browser-bindings/not-a-declared-route",
                content="PRIVATE BODY",
            ),
        )

        self.assertEqual(
            [(response.status_code, response.json()["code"]) for response in responses],
            [(405, "method_unsupported"), (404, "route_not_found")],
        )
        self.assertTrue(
            all(response.headers["cache-control"] == "no-store" for response in responses)
        )
        self.assertTrue(all("detail" not in response.json() for response in responses))
        self.assertTrue(all("PRIVATE" not in response.text for response in responses))


def _app(endpoint: object):
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                expected_token="local-secret",
                authority_scope="app_home:/tmp/browser-bindings",
            ),
            browser_binding_endpoint=endpoint,
        )
    )


if __name__ == "__main__":
    unittest.main()
