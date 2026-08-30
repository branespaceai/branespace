from __future__ import annotations

import unittest
import uuid

from fastapi.testclient import TestClient

from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.domain_records.contracts import (
    DomainRecordDisplayProjection,
    DomainRecordMutationProjection,
    DomainRecordPageProjection,
    DomainRecordTypeCatalogProjection,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService

AUTHORIZATION = {"Authorization": "Bearer domain-record-test"}


class HttpDomainRecordTests(unittest.TestCase):
    def test_catalog_is_joined_authorized_and_no_store(self) -> None:
        endpoint = _Endpoint()
        response = TestClient(_route_app(endpoint)).get(
            "/api/v1/domain-record-types",
            headers=AUTHORIZATION,
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        payload = response.json()
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["record_types"][0]["record_type_id"], "example.item.v1")
        self.assertEqual(payload["record_types"][0]["presentations"][0]["operation"], "read")

    def test_authority_precedes_body_read_and_parse(self) -> None:
        endpoint = _Endpoint()
        response = TestClient(_route_app(endpoint, allowed=False)).post(
            "/api/v1/domain-records/create",
            headers=AUTHORIZATION,
            content='{"private-sentinel":',
        )

        self.assertEqual(response.status_code, 401, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("private-sentinel", response.text)
        self.assertEqual(endpoint.create_calls, [])

    def test_create_uses_fixed_body_scope_and_exact_idempotency(self) -> None:
        endpoint = _Endpoint()
        action_id = str(uuid.uuid4())
        response = TestClient(_route_app(endpoint)).post(
            "/api/v1/domain-records/create",
            headers=AUTHORIZATION | {"Idempotency-Key": action_id},
            json={
                "declaring_plugin_id": "ai.example.item",
                "record_type_id": "example.item.v1",
                "declaration_digest": "sha256:" + "a" * 64,
                "action_id": action_id,
                "document": {"title": "Private value"},
            },
        )

        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("example.item", str(response.request.url))
        self.assertEqual(
            response.json(),
            {
                "schema_version": 1,
                "declaring_plugin_id": "ai.example.item",
                "record_type_id": "example.item.v1",
                "declaration_digest": "sha256:" + "a" * 64,
                "action_id": action_id,
                "result_state": "created",
                "record_id": endpoint.record_id,
                "revision": 1,
                "lifecycle_state": "active",
                "corpus_revision": 1,
                "replayed": False,
            },
        )
        self.assertEqual(endpoint.create_calls[0]["authority_scope"], "local-node:test")

    def test_query_response_uses_records_and_omits_exhausted_cursor(self) -> None:
        endpoint = _Endpoint()
        response = TestClient(_route_app(endpoint)).post(
            "/api/v1/domain-records/query",
            headers=AUTHORIZATION,
            json={
                "declaring_plugin_id": "ai.example.item",
                "record_type_id": "example.item.v1",
                "declaration_digest": "sha256:" + "a" * 64,
                "limit": 50,
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("next_cursor", response.json())
        self.assertEqual(response.json()["records"][0]["record_id"], endpoint.record_id)

    def test_mutation_rejects_header_action_mismatch_without_dispatch(self) -> None:
        endpoint = _Endpoint()
        response = TestClient(_route_app(endpoint)).post(
            "/api/v1/domain-records/create",
            headers=AUTHORIZATION | {"Idempotency-Key": str(uuid.uuid4())},
            json={
                "declaring_plugin_id": "ai.example.item",
                "record_type_id": "example.item.v1",
                "declaration_digest": "sha256:" + "a" * 64,
                "action_id": str(uuid.uuid4()),
                "document": {"title": "Private value"},
            },
        )

        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(endpoint.create_calls, [])


def _route_app(endpoint: object, *, allowed: bool = True) -> object:
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=FakeAuthorityVerifier(allowed=allowed),
            domain_record_endpoint=endpoint,
        )
    )


class _Endpoint:
    def __init__(self) -> None:
        self.record_id = str(uuid.uuid4())
        self.create_calls: list[dict[str, object]] = []

    def list_record_types(self) -> DomainRecordTypeCatalogProjection:
        return DomainRecordTypeCatalogProjection(
            record_types=(
                {
                    "declaring_plugin_id": "ai.example.item",
                    "declaration_digest": "sha256:" + "a" * 64,
                    "record_type_id": "example.item.v1",
                    "stable_brane_type": "example.item",
                    "version_brane_type": "example.item.version",
                    "has_version_relation_type": "example.item.has_version",
                    "version_content_relation_type": "example.item.content",
                    "created_event_type": "example.item.created",
                    "replaced_event_type": "example.item.replaced",
                    "tombstoned_event_type": "example.item.tombstoned",
                    "record_schema_id": "example.item.schema.v1",
                    "record_schema": {},
                    "display": {"label_field": "/title", "summary_fields": []},
                    "semantic_fields": ["/title"],
                    "presentations": [
                        {
                            "id": "example.item.read.v1",
                            "domain_record_type_id": "example.item.v1",
                            "operation": "read",
                            "title": "Item",
                            "description": "Read item.",
                            "fields": [],
                        }
                    ],
                },
            )
        )

    def query(self, **values: object) -> DomainRecordPageProjection:
        return DomainRecordPageProjection(
            declaring_plugin_id=str(values["declaring_plugin_id"]),
            record_type_id=str(values["record_type_id"]),
            declaration_digest=str(values["declaration_digest"]),
            corpus_revision=1,
            records=(self._display(),),
            next_cursor=None,
        )

    def create(self, **values: object) -> DomainRecordMutationProjection:
        self.create_calls.append(values)
        return DomainRecordMutationProjection(
            declaring_plugin_id=str(values["declaring_plugin_id"]),
            record_type_id=str(values["record_type_id"]),
            declaration_digest=str(values["declaration_digest"]),
            action_id=str(values["action_id"]),
            result_state="created",
            record_id=self.record_id,
            revision=1,
            lifecycle_state="active",
            corpus_revision=1,
            replayed=False,
        )

    def _display(self) -> DomainRecordDisplayProjection:
        return DomainRecordDisplayProjection(
            record_id=self.record_id,
            revision=1,
            lifecycle_state="active",
            label="Item",
            summary="",
            created_event_sequence=7,
            created_at="2026-08-29T00:00:00Z",
            changed_event_sequence=7,
            changed_at="2026-08-29T00:00:00Z",
        )


if __name__ == "__main__":
    unittest.main()
