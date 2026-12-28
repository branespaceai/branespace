from __future__ import annotations

import unittest
from dataclasses import replace as replace

from fastapi.testclient import TestClient

from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.memory.contracts import (
    MemoryRevectorizationCancelProjection,
    MemoryRevectorizationStartProjection,
    MemoryRevectorizationStatusProjection,
)
from tests.support.http.fakes import StaticStatusService
from tests.support.memory.revectorization.http import (
    JOB_ID,
    _cancel_projection,
    _start_projection,
    _status_projection,
)

PATH = "/api/v1/memory-revectorizations"
AUTHORIZATION = {"Authorization": "Bearer test"}
IDEMPOTENCY = {"Idempotency-Key": "memory-http-request-1"}


class HttpMemoryRevectorizationTests(unittest.TestCase):
    def test_authority_precedes_idempotency_body_and_path_validation(self) -> None:
        endpoint = _Endpoint()
        client = self._client(endpoint)

        start = client.post(PATH, content="PRIVATE_MALFORMED_BODY")
        cancel = client.post(f"{PATH}/not-a-job/cancel")
        status = client.get(f"{PATH}/not-a-job")

        for response in (start, cancel, status):
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn("PRIVATE_MALFORMED_BODY", response.text)
        self.assertEqual(endpoint.calls, [])

    def test_mutating_routes_reject_duplicate_idempotency_headers(self) -> None:
        endpoint = _Endpoint()
        client = self._client(endpoint)
        duplicated = [
            ("Authorization", "Bearer test"),
            ("Idempotency-Key", "memory-http-request-1"),
            ("Idempotency-Key", "memory-http-request-2"),
        ]

        start = client.post(PATH, headers=duplicated, json=_start_body())
        cancel = client.post(f"{PATH}/{JOB_ID}/cancel", headers=duplicated)

        for response in (start, cancel):
            self.assertEqual(response.status_code, 422)
            self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(endpoint.calls, [])

    def test_start_validation_and_conflicts_are_closed_and_no_store(self) -> None:
        endpoint = _Endpoint()
        client = self._client(endpoint)

        missing_key = client.post(PATH, headers=AUTHORIZATION, json=_start_body())
        padded = client.post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json={**_start_body(), "memory_provider_id": " provider"},
        )
        extra = client.post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json={**_start_body(), "authority_scope": "PRIVATE_SPOOF"},
        )

        self.assertEqual(missing_key.status_code, 422)
        self.assertEqual(padded.status_code, 422)
        self.assertEqual(extra.status_code, 422)
        for response in (missing_key, padded, extra):
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn("PRIVATE_SPOOF", response.text)
        self.assertEqual(endpoint.calls, [])

        endpoint.start_projection = _start_projection(
            result_state="revision_conflict",
            result_reason="Memory revectorization settings revision conflict.",
            job_id=None,
            job_state=None,
        )
        conflict = client.post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=_start_body(),
        )
        self.assertEqual(conflict.status_code, 409)

        oversized = client.post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json={**_start_body(), "memory_provider_id": "p" * 256},
        )
        self.assertEqual(oversized.status_code, 422)
        self.assertEqual(oversized.headers["cache-control"], "no-store")

    def test_unexpected_endpoint_failure_is_fixed_and_no_store(self) -> None:
        endpoint = _Endpoint()
        client = self._client(endpoint)
        self.addCleanup(client.close)

        def start():
            return client.post(PATH, headers={**AUTHORIZATION, **IDEMPOTENCY}, json=_start_body())

        def assert_unavailable(response):
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn("private", response.text.lower())

        endpoint.fail = True
        assert_unavailable(start())
        self.assertEqual(endpoint.calls[0][0], "start")

        endpoint.fail = False
        object.__setattr__(endpoint.start_projection, "result_state", "PRIVATE_UNKNOWN")
        object.__setattr__(endpoint.start_projection, "result_reason", "PRIVATE_REASON")
        assert_unavailable(start())

        endpoint.start_projection = _start_projection(
            result_state="unavailable",
            result_reason="PRIVATE_START_REASON",
            job_id=None,
            job_state=None,
        )
        private_start = start()
        endpoint.cancel_projection = _cancel_projection(
            result_state="unavailable",
            result_reason="PRIVATE_CANCEL_REASON",
            job_state=None,
            authorization_state=None,
        )
        private_cancel = client.post(
            f"{PATH}/{JOB_ID}/cancel",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
        )
        endpoint.status_projection = _status_projection(
            result_state="unavailable",
            result_reason="PRIVATE_STATUS_REASON",
            found=False,
        )
        private_status = client.get(
            f"{PATH}/{JOB_ID}",
            headers=AUTHORIZATION,
        )
        for response in (private_start, private_cancel, private_status):
            assert_unavailable(response)
        self.assertEqual(
            [name for name, _ in endpoint.calls], ["start", "start", "start", "cancel", "status"]
        )

    def _client(self, endpoint: _Endpoint) -> TestClient:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        return TestClient(
            create_asgi_app(
                services=HttpServices(
                    status_service=StaticStatusService(status),
                    local_http_command_authority_verifier=_Verifier(),
                    memory_revectorization_endpoint=endpoint,
                )
            )
        )


class _Verifier:
    @property
    def authority_scope(self) -> str:
        return "test-scope"

    def verify(
        self,
        *,
        authorization_header: str | None,
    ) -> LocalHttpCommandAuthorityDecision:
        allowed = authorization_header == AUTHORIZATION["Authorization"]
        return LocalHttpCommandAuthorityDecision(
            allowed=allowed,
            reason="allowed" if allowed else "denied",
            authority_scope="test-scope" if allowed else None,
        )


class _Endpoint:
    def __init__(self) -> None:
        self.start_projection = _start_projection()
        self.cancel_projection = _cancel_projection()
        self.status_projection = _status_projection()
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.fail = False

    async def start(self, **kwargs: str) -> MemoryRevectorizationStartProjection:
        self.calls.append(("start", kwargs))
        if self.fail:
            raise RuntimeError("private failure")
        return self.start_projection

    async def preview(self, **kwargs: str) -> MemoryRevectorizationStartProjection:
        self.calls.append(("preview", kwargs))
        return self.start_projection

    async def cancel(self, **kwargs: str) -> MemoryRevectorizationCancelProjection:
        self.calls.append(("cancel", kwargs))
        return self.cancel_projection

    async def status(self, **kwargs: str) -> MemoryRevectorizationStatusProjection:
        self.calls.append(("status", kwargs))
        return self.status_projection


def _start_body() -> dict[str, str]:
    return {
        "memory_provider_id": "memory.default",
        "memory_scope_id": "agent.memory.scope.default.v1",
        "expected_settings_revision": "settings-revision-1",
    }


if __name__ == "__main__":
    unittest.main()
