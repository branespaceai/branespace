from __future__ import annotations

import unittest
from dataclasses import replace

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
from tests.support.memory_revectorization.http import (
    JOB_ID,
    _cancel_projection,
    _start_projection,
    _status_projection,
)

PATH = "/api/v1/memory-revectorizations"
AUTHORIZATION = {"Authorization": "Bearer test"}
IDEMPOTENCY = {"Idempotency-Key": "memory-http-request-1"}


class HttpMemoryRevectorizationTests(unittest.TestCase):
    def test_preview_requires_authority_and_never_starts_a_job(self) -> None:
        endpoint = _Endpoint()
        endpoint.start_projection = replace(
            _start_projection(),
            result_state="ready",
            result_reason="Memory collection rebuild is ready for approval.",
            job_id=None,
            job_state=None,
            approval_digest="sha256:" + "a" * 64,
            source_model_id="old",
            target_model_id="new",
            target_provider_id="cloud.embed",
            external_egress=True,
        )
        client = self._client(endpoint)
        denied = client.post(f"{PATH}/preview", json=_start_body())
        self.assertEqual(denied.status_code, 401)
        self.assertEqual(endpoint.calls, [])
        preview = client.post(f"{PATH}/preview", headers=AUTHORIZATION, json=_start_body())
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.headers["cache-control"], "no-store")
        self.assertEqual(preview.json()["approval_digest"], "sha256:" + "a" * 64)
        self.assertEqual([name for name, _ in endpoint.calls], ["preview"])
        self.assertNotIn("idempotency_key", endpoint.calls[0][1])
        rejected = client.post(
            f"{PATH}/preview",
            headers=AUTHORIZATION,
            json=_start_body() | {"approved_rebuild_digest": "sha256:" + "a" * 64},
        )
        self.assertEqual(rejected.status_code, 422)
        self.assertEqual(len(endpoint.calls), 1)

    def test_start_passes_the_exact_reviewed_collection_digest(self) -> None:
        endpoint = _Endpoint()
        response = self._client(endpoint).post(
            PATH,
            headers=AUTHORIZATION | IDEMPOTENCY,
            json=_start_body() | {"approved_rebuild_digest": "sha256:" + "b" * 64},
        )
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(endpoint.calls[0][1]["approved_rebuild_digest"], "sha256:" + "b" * 64)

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

    def test_every_route_rejects_duplicate_authorization_headers(self) -> None:
        endpoint = _Endpoint()
        client = self._client(endpoint)
        duplicated = [
            ("Authorization", "Bearer test"),
            ("Authorization", "Bearer evil"),
            ("Idempotency-Key", IDEMPOTENCY["Idempotency-Key"]),
        ]

        start = client.post(PATH, headers=duplicated, json=_start_body())
        cancel = client.post(f"{PATH}/{JOB_ID}/cancel", headers=duplicated)
        status = client.get(
            f"{PATH}/{JOB_ID}",
            headers=duplicated[:2],
        )

        for response in (start, cancel, status):
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.headers["cache-control"], "no-store")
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

    def test_start_queues_exact_job_and_empty_start_is_a_noop(self) -> None:
        endpoint = _Endpoint()
        client = self._client(endpoint)

        queued = client.post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=_start_body(),
        )

        self.assertEqual(queued.status_code, 202, queued.text)
        self.assertEqual(queued.headers["cache-control"], "no-store")
        self.assertEqual(queued.json()["result_state"], "queued")
        self.assertEqual(endpoint.calls[0][1]["authority_scope"], "test-scope")
        self.assertEqual(
            endpoint.calls[0][1]["idempotency_key"],
            IDEMPOTENCY["Idempotency-Key"],
        )
        self.assertNotIn("app_home", queued.json())
        self.assertNotIn("binding", queued.json())

        endpoint.start_projection = _start_projection(
            result_state="no_generation",
            result_reason="Memory revectorization has no active generation.",
            job_id=None,
            job_state=None,
        )
        empty = client.post(
            PATH,
            headers={**AUTHORIZATION, "Idempotency-Key": "memory-http-empty"},
            json=_start_body(),
        )

        self.assertEqual(empty.status_code, 200, empty.text)
        self.assertEqual(empty.json()["result_state"], "no_generation")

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

    def test_cancel_and_status_map_live_terminal_and_missing_results(self) -> None:
        endpoint = _Endpoint()
        client = self._client(endpoint)

        cancel = client.post(
            f"{PATH}/{JOB_ID}/cancel",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
        )
        self.assertEqual(cancel.status_code, 202, cancel.text)
        self.assertEqual(cancel.json()["result_state"], "cancel_requested")

        endpoint.cancel_projection = _cancel_projection(
            result_state="already_requested",
            result_reason="Memory revectorization cancellation was already requested.",
            job_state="queued",
            authorization_state="cancel_requested",
        )
        no_op = client.post(
            f"{PATH}/{JOB_ID}/cancel",
            headers={**AUTHORIZATION, "Idempotency-Key": "memory-http-cancel-2"},
        )
        self.assertEqual(no_op.status_code, 200, no_op.text)

        endpoint.cancel_projection = _cancel_projection(
            result_state="cutover_won",
            result_reason=(
                "Memory revectorization cutover won; completion reconciliation is required."
            ),
            job_state="running",
            authorization_state="cutover_reserved",
        )
        cutover = client.post(
            f"{PATH}/{JOB_ID}/cancel",
            headers={**AUTHORIZATION, "Idempotency-Key": "memory-http-cancel-3"},
        )
        self.assertEqual(cutover.status_code, 200, cutover.text)

        endpoint.cancel_projection = _cancel_projection(
            result_state="already_terminal",
            result_reason="Memory revectorization Job is already terminal.",
            job_state="cancelled",
            authorization_state="invalidated",
        )
        terminal = client.post(
            f"{PATH}/{JOB_ID}/cancel",
            headers={**AUTHORIZATION, "Idempotency-Key": "memory-http-cancel-4"},
        )
        self.assertEqual(terminal.status_code, 200, terminal.text)

        found = client.get(f"{PATH}/{JOB_ID}", headers=AUTHORIZATION)
        self.assertEqual(found.status_code, 200, found.text)
        self.assertEqual(found.headers["cache-control"], "no-store")
        self.assertEqual(found.json()["target_embedding_model_id"], "embed-model")
        self.assertNotIn("private_progress", found.json())

        endpoint.status_projection = _status_projection(
            result_state="not_found",
            result_reason="Memory revectorization Job not found.",
            found=False,
        )
        missing = client.get(f"{PATH}/{JOB_ID}", headers=AUTHORIZATION)
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.headers["cache-control"], "no-store")

    def test_unexpected_endpoint_failure_is_fixed_and_no_store(self) -> None:
        endpoint = _Endpoint()
        endpoint.fail = True
        response = self._client(endpoint).post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=_start_body(),
        )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(endpoint.calls[0][0], "start")

        endpoint.fail = False
        object.__setattr__(endpoint.start_projection, "result_state", "PRIVATE_UNKNOWN")
        object.__setattr__(endpoint.start_projection, "result_reason", "PRIVATE_REASON")
        invalid_projection = self._client(endpoint).post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=_start_body(),
        )
        self.assertEqual(invalid_projection.status_code, 503)
        self.assertEqual(invalid_projection.headers["cache-control"], "no-store")
        self.assertNotIn("PRIVATE", invalid_projection.text)

        endpoint.start_projection = _start_projection(
            result_state="unavailable",
            result_reason="PRIVATE_START_REASON",
            job_id=None,
            job_state=None,
        )
        private_start = self._client(endpoint).post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=_start_body(),
        )
        endpoint.cancel_projection = _cancel_projection(
            result_state="unavailable",
            result_reason="PRIVATE_CANCEL_REASON",
            job_state=None,
            authorization_state=None,
        )
        private_cancel = self._client(endpoint).post(
            f"{PATH}/{JOB_ID}/cancel",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
        )
        endpoint.status_projection = _status_projection(
            result_state="unavailable",
            result_reason="PRIVATE_STATUS_REASON",
            found=False,
        )
        private_status = self._client(endpoint).get(
            f"{PATH}/{JOB_ID}",
            headers=AUTHORIZATION,
        )
        for private_response in (private_start, private_cancel, private_status):
            self.assertEqual(private_response.status_code, 503)
            self.assertEqual(private_response.headers["cache-control"], "no-store")
            self.assertNotIn("PRIVATE", private_response.text)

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
