from __future__ import annotations

import unittest
import uuid

from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.extensions.domain_records.contracts import (
    DomainRecordActionInspectionProjection,
    DomainRecordActionInspectionRecordProjection,
    DomainRecordDisplayProjection,
    DomainRecordEndpointOutcomeUnknown,
    DomainRecordMutationProjection,
    DomainRecordPageProjection,
    DomainRecordReadProjection,
    DomainRecordTypeCatalogProjection,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService
from tests.support.http.local_server import LocalHttpTestCase

AUTHORIZATION = {"Authorization": "Bearer domain-record-test"}


class HttpDomainRecordTests(LocalHttpTestCase):
    def test_catalog_is_joined_authorized_and_no_store(self) -> None:
        endpoint = _Endpoint()
        response = self.client(_route_app(endpoint)).get(
            "/api/v1/domain-record-types",
            headers=AUTHORIZATION,
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        payload = response.json()
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["record_types"][0]["record_type_id"], "example.item.v1")
        self.assertEqual(payload["record_types"][0]["presentations"][0]["operation"], "read")

    def test_inspect_action_uses_exact_read_only_correlation_and_no_store(self) -> None:
        endpoint = _Endpoint()
        client = self.client(_route_app(endpoint))
        for case in ("invalid scope", "missing", "tombstoned"):
            with self.subTest(case=case):
                endpoint.inspect_calls.clear()
                endpoint.inspected_record = None
                if case == "tombstoned":
                    endpoint.inspected_record = DomainRecordActionInspectionRecordProjection(
                        record_id=endpoint.record_id, revision=3, lifecycle_state="tombstoned"
                    )
                request = {
                    "declaring_plugin_id": "ai.example.item",
                    "action_id": str(uuid.uuid4()),
                    "request_digest": "sha256:" + "b" * 64,
                    "authority_scope_digest": "sha256:" + "d" * 64,
                }
                if case == "invalid scope":
                    request["authority_scope_digest"] = "not-a-scope-digest"
                response = client.post(
                    "/api/v1/domain-records/inspect-action", headers=AUTHORIZATION, json=request
                )
                self.assertEqual(response.headers["cache-control"], "no-store")
                if case == "invalid scope":
                    self.assertEqual(response.status_code, 422, response.text)
                    self.assertEqual(endpoint.inspect_calls, [])
                    continue

                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(endpoint.inspect_calls, [request])
                expected = {
                    **request,
                    "schema_version": 1,
                    "authority_kind": "external_provider",
                    "inspection_state": "missing",
                    "corpus_revision": 7,
                }
                if case == "tombstoned":
                    expected["record"] = {
                        "record_id": endpoint.record_id,
                        "revision": 3,
                        "lifecycle_state": "tombstoned",
                    }
                self.assertEqual(response.json(), expected)

    def test_external_outcome_unknown_returns_exact_recovery_custody(self) -> None:
        endpoint = _Endpoint()
        endpoint.outcome_unknown = True
        action_id = str(uuid.uuid4())
        response = self.client(_route_app(endpoint)).post(
            "/api/v1/domain-records/create",
            headers=AUTHORIZATION | {"Idempotency-Key": action_id},
            json=_create_body(action_id),
        )

        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("private", response.text.lower())
        self.assertEqual(
            response.json(),
            {
                "schema_version": 1,
                "result_state": "outcome_unknown",
                "detail": (
                    "Domain-record mutation outcome is unknown; inspect the exact action before "
                    "retrying."
                ),
                "recovery": {
                    "method": "POST",
                    "path": "/api/v1/domain-records/inspect-action",
                    "request": {
                        "declaring_plugin_id": "ai.example.item",
                        "action_id": action_id,
                        "request_digest": endpoint.request_digest,
                        "authority_scope_digest": endpoint.authority_scope_digest,
                    },
                },
            },
        )

    def test_mutation_routes_document_the_typed_outcome_unknown_recovery(self) -> None:
        schema = self.client(_route_app(_Endpoint())).get("/openapi.json").json()
        expected_reference = "#/components/schemas/DomainRecordMutationOutcomeUnknownResponse"
        for operation in ("create", "replace", "tombstone"):
            with self.subTest(operation=operation):
                response = schema["paths"][f"/api/v1/domain-records/{operation}"]["post"][
                    "responses"
                ]["503"]
                self.assertEqual(
                    response["content"]["application/json"]["schema"]["$ref"],
                    expected_reference,
                )

    def test_uncorrelated_outcome_unknown_is_typed_without_false_recovery(self) -> None:
        endpoint = _Endpoint()
        endpoint.outcome_unknown = True
        endpoint.request_digest = "invalid-correlation-must-not-escape"
        action_id = str(uuid.uuid4())
        response = self.client(_route_app(endpoint)).post(
            "/api/v1/domain-records/create",
            headers=AUTHORIZATION | {"Idempotency-Key": action_id},
            json=_create_body(action_id),
        )

        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            response.json(),
            {
                "schema_version": 1,
                "result_state": "outcome_unknown",
                "detail": (
                    "Domain-record mutation outcome is unknown. Do not retry automatically."
                ),
            },
        )
        self.assertNotIn("invalid-correlation", response.text)


def _item_identity() -> dict[str, str]:
    return {
        "declaring_plugin_id": "ai.example.item",
        "record_type_id": "example.item.v1",
        "declaration_digest": "sha256:" + "a" * 64,
    }


def _create_body(action_id: str) -> dict[str, object]:
    return {**_item_identity(), "action_id": action_id, "document": {"title": "Private value"}}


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
        self.version_brane_id = str(uuid.uuid4())
        self.create_calls: list[dict[str, object]] = []
        self.inspect_calls: list[dict[str, object]] = []
        self.outcome_unknown = False
        self.request_digest = "sha256:" + "c" * 64
        self.authority_scope_digest = "sha256:" + "d" * 64
        self.inspected_record: DomainRecordActionInspectionRecordProjection | None = None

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

    def read(self, **values: object) -> DomainRecordReadProjection:
        return DomainRecordReadProjection(
            declaring_plugin_id=str(values["declaring_plugin_id"]),
            record_type_id=str(values["record_type_id"]),
            declaration_digest=str(values["declaration_digest"]),
            corpus_revision=1,
            version_brane_id=self.version_brane_id,
            record=self._display(),
            document={"title": "Item"},
        )

    def create(self, **values: object) -> DomainRecordMutationProjection:
        self.create_calls.append(values)
        if self.outcome_unknown:
            raise DomainRecordEndpointOutcomeUnknown(
                "private provider reason must not escape",
                declaring_plugin_id=str(values["declaring_plugin_id"]),
                action_id=str(values["action_id"]),
                request_digest=self.request_digest,
                authority_scope_digest=self.authority_scope_digest,
            )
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

    def inspect_action(self, **values: object) -> DomainRecordActionInspectionProjection:
        self.inspect_calls.append(values)
        return DomainRecordActionInspectionProjection(
            declaring_plugin_id=str(values["declaring_plugin_id"]),
            authority_kind="external_provider",
            action_id=str(values["action_id"]),
            request_digest=str(values["request_digest"]),
            authority_scope_digest=str(values["authority_scope_digest"]),
            inspection_state="missing",
            corpus_revision=7,
            original_operation=None,
            record_type_id=None,
            declaration_digest=None,
            result_state=None,
            replayed=None,
            record=self.inspected_record,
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
