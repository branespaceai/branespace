from __future__ import annotations

import json
import unittest
import uuid

from fastapi.testclient import TestClient
from pydantic import ValidationError

from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.memory.memory_management import (
    MEMORY_MANAGEMENT_MAX_SAFE_INTEGER,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.memory.manager_contracts import (
    MemoryManagerEndpointOutcomeUnknown,
    MemoryManagerForgetProjection,
    MemoryManagerItemProjection,
    MemoryManagerQueryProjection,
)
from branespace.surfaces.http.features.memory.manager_schemas import (
    MemoryManagerForgetRequest,
    MemoryManagerForgetResponse,
    MemoryManagerItemResponse,
)
from tests.support.http.fakes import StaticStatusService

QUERY_PATH = "/api/v1/memory/items/query"
FORGET_PATH = "/api/v1/memory/items/forget"
AUTHORIZATION = {"Authorization": "Bearer memory-manager-test"}


class HttpMemoryManagerTests(unittest.TestCase):
    def test_query_uses_fixed_post_body_and_omits_exhausted_cursor(self) -> None:
        endpoint = _Endpoint()
        response = TestClient(_route_app(endpoint)).post(
            QUERY_PATH,
            headers=AUTHORIZATION,
            json={"limit": 25, "search": "von Neumann"},
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            response.json(),
            {
                "schema_version": 1,
                "items": [
                    {
                        "memory_id": "memory-1",
                        "memory_scope_id": "scope-1",
                        "revision": 2,
                        "retained_sequence": 7,
                        "text": "private retained text",
                    }
                ],
            },
        )
        self.assertNotIn(b"search", response.request.url.query)
        self.assertEqual(
            endpoint.query_calls,
            [{"limit": 25, "search": "von Neumann", "cursor": None}],
        )

    def test_forget_echoes_validated_binding_and_outcome(self) -> None:
        endpoint = _Endpoint()
        action_id = str(uuid.uuid4())
        response = TestClient(_route_app(endpoint)).post(
            FORGET_PATH,
            headers=AUTHORIZATION,
            json={
                "action_id": action_id,
                "memory_id": "memory-1",
                "memory_scope_id": "scope-1",
                "expected_revision": 2,
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            response.json(),
            {
                "schema_version": 1,
                "memory_id": "memory-1",
                "memory_scope_id": "scope-1",
                "expected_revision": 2,
                "outcome": "forgotten",
            },
        )
        self.assertNotIn(b"memory-1", response.request.url.query)
        self.assertEqual(endpoint.forget_calls[0]["action_id"], action_id)

    def test_authority_precedes_private_body_parsing(self) -> None:
        endpoint = _Endpoint()
        response = TestClient(_route_app(endpoint, allowed=False)).post(
            QUERY_PATH,
            headers=AUTHORIZATION,
            content='{"private-sentinel":"raw"}',
        )

        self.assertEqual(response.status_code, 401, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("private-sentinel", response.text)
        self.assertEqual(endpoint.query_calls, [])

    def test_requests_are_bounded_closed_and_never_select_a_provider(self) -> None:
        endpoint = _Endpoint()
        client = TestClient(_route_app(endpoint))
        extra = client.post(
            QUERY_PATH,
            headers=AUTHORIZATION,
            json={"limit": 1, "provider_id": "private-sentinel"},
        )
        oversized = client.post(
            QUERY_PATH,
            headers=AUTHORIZATION,
            content="{" + " " * 4_100,
        )

        self.assertEqual(extra.status_code, 422, extra.text)
        self.assertNotIn("private-sentinel", extra.text)
        self.assertEqual(oversized.status_code, 413, oversized.text)
        self.assertEqual(endpoint.query_calls, [])
        self.assertEqual(extra.headers["cache-control"], "no-store")
        self.assertEqual(oversized.headers["cache-control"], "no-store")

    def test_forget_accepts_maximum_unicode_identifiers_within_transport_bound(self) -> None:
        endpoint = _Endpoint()
        action_id = str(uuid.uuid4())
        memory_id = "\U00010000" * 255
        memory_scope_id = "\U00010001" * 255
        content = json.dumps(
            {
                "action_id": action_id,
                "memory_id": memory_id,
                "memory_scope_id": memory_scope_id,
                "expected_revision": 1,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        self.assertGreater(len(content), 2_048)
        self.assertLessEqual(len(content), 4_096)

        response = TestClient(_route_app(endpoint)).post(
            FORGET_PATH,
            headers=AUTHORIZATION | {"Content-Type": "application/json"},
            content=content,
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(endpoint.forget_calls[0]["memory_id"], memory_id)
        self.assertEqual(endpoint.forget_calls[0]["memory_scope_id"], memory_scope_id)

    def test_forget_rejects_each_identifier_at_maximum_plus_one(self) -> None:
        action_id = str(uuid.uuid4())
        for field_name in ("memory_id", "memory_scope_id"):
            with self.subTest(field_name=field_name):
                endpoint = _Endpoint()
                payload = {
                    "action_id": action_id,
                    "memory_id": "memory-1",
                    "memory_scope_id": "scope-1",
                    "expected_revision": 1,
                }
                payload[field_name] = "x" * 256
                response = TestClient(_route_app(endpoint)).post(
                    FORGET_PATH,
                    headers=AUTHORIZATION,
                    json=payload,
                )

                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertEqual(endpoint.forget_calls, [])

    def test_http_revision_schemas_enforce_cross_language_integer_boundary(self) -> None:
        action_id = str(uuid.uuid4())
        valid_item = {
            "memory_id": "memory-1",
            "memory_scope_id": "scope-1",
            "revision": MEMORY_MANAGEMENT_MAX_SAFE_INTEGER,
            "retained_sequence": MEMORY_MANAGEMENT_MAX_SAFE_INTEGER,
            "text": "retained text",
        }
        MemoryManagerItemResponse.model_validate(valid_item)
        MemoryManagerForgetRequest.model_validate(
            {
                "action_id": action_id,
                "memory_id": "memory-1",
                "memory_scope_id": "scope-1",
                "expected_revision": MEMORY_MANAGEMENT_MAX_SAFE_INTEGER,
            }
        )
        MemoryManagerForgetResponse.model_validate(
            {
                "schema_version": 1,
                "memory_id": "memory-1",
                "memory_scope_id": "scope-1",
                "expected_revision": MEMORY_MANAGEMENT_MAX_SAFE_INTEGER,
                "outcome": "forgotten",
            }
        )

        for field_name in ("revision", "retained_sequence"):
            with self.subTest(model="item", field_name=field_name):
                invalid_item = dict(valid_item)
                invalid_item[field_name] = MEMORY_MANAGEMENT_MAX_SAFE_INTEGER + 1
                with self.assertRaises(ValidationError):
                    MemoryManagerItemResponse.model_validate(invalid_item)

        for model, payload in (
            (
                MemoryManagerForgetRequest,
                {
                    "action_id": action_id,
                    "memory_id": "memory-1",
                    "memory_scope_id": "scope-1",
                    "expected_revision": MEMORY_MANAGEMENT_MAX_SAFE_INTEGER + 1,
                },
            ),
            (
                MemoryManagerForgetResponse,
                {
                    "schema_version": 1,
                    "memory_id": "memory-1",
                    "memory_scope_id": "scope-1",
                    "expected_revision": MEMORY_MANAGEMENT_MAX_SAFE_INTEGER + 1,
                    "outcome": "forgotten",
                },
            ),
        ):
            with self.subTest(model=model.__name__), self.assertRaises(ValidationError):
                model.model_validate(payload)

    def test_forget_outcome_unknown_is_explicit_and_not_success(self) -> None:
        action_id = str(uuid.uuid4())
        response = TestClient(_route_app(_OutcomeUnknownEndpoint())).post(
            FORGET_PATH,
            headers=AUTHORIZATION,
            json={
                "action_id": action_id,
                "memory_id": "memory-1",
                "memory_scope_id": "scope-1",
                "expected_revision": 2,
            },
        )

        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            response.json(),
            {"detail": ("Memory item forget outcome is unknown; refetch before another command.")},
        )


def _route_app(endpoint: object, *, allowed: bool = True) -> object:
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=_AuthorityVerifier(allowed),
            memory_manager_endpoint=endpoint,
        )
    )


class _AuthorityVerifier:
    def __init__(self, allowed: bool) -> None:
        self._allowed = allowed

    def verify(
        self,
        *,
        authorization_header: str | None,
    ) -> LocalHttpCommandAuthorityDecision:
        return LocalHttpCommandAuthorityDecision(
            allowed=self._allowed,
            reason="allowed" if self._allowed else "authority rejected",
            authority_scope="local-node:test" if self._allowed else None,
        )


class _Endpoint:
    def __init__(self) -> None:
        self.query_calls: list[dict[str, object]] = []
        self.forget_calls: list[dict[str, object]] = []

    def query(self, *, limit: int, search: str | None, cursor: str | None):
        self.query_calls.append({"limit": limit, "search": search, "cursor": cursor})
        return MemoryManagerQueryProjection(
            schema_version=1,
            items=(
                MemoryManagerItemProjection(
                    memory_id="memory-1",
                    memory_scope_id="scope-1",
                    revision=2,
                    retained_sequence=7,
                    text="private retained text",
                ),
            ),
            next_cursor=None,
        )

    def forget(
        self,
        *,
        action_id: str,
        memory_id: str,
        memory_scope_id: str,
        expected_revision: int,
    ) -> MemoryManagerForgetProjection:
        self.forget_calls.append(
            {
                "action_id": action_id,
                "memory_id": memory_id,
                "memory_scope_id": memory_scope_id,
                "expected_revision": expected_revision,
            }
        )
        return MemoryManagerForgetProjection(
            schema_version=1,
            memory_id=memory_id,
            memory_scope_id=memory_scope_id,
            expected_revision=expected_revision,
            outcome="forgotten",
        )


class _OutcomeUnknownEndpoint(_Endpoint):
    def forget(self, **_kwargs: object) -> MemoryManagerForgetProjection:
        raise MemoryManagerEndpointOutcomeUnknown


if __name__ == "__main__":
    unittest.main()
