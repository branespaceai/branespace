from __future__ import annotations

import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import Mock

from fastapi.testclient import TestClient

from branespace.app.server.features.extensions.domain_records.composition import (
    AppDomainRecordEndpoint,
)
from branespace.app.services.extensions.domain_records.catalog import (
    list_activated_domain_record_types,
)
from branespace.app.services.extensions.domain_records.semantic_snapshots import (
    read_domain_record_semantic_snapshot,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.extensions.domain_records.contracts import (
    DomainRecordActionInspectionProjection,
    DomainRecordActionInspectionRecordProjection,
    DomainRecordDisplayProjection,
    DomainRecordEndpointConflict,
    DomainRecordEndpointOutcomeUnknown,
    DomainRecordMutationProjection,
    DomainRecordPageProjection,
    DomainRecordReadProjection,
    DomainRecordTypeCatalogProjection,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService
from tests.support.plugins.lifecycle import initialized_home, install_enable_activate_plugin

from . import test_domain_record_commands as record_fixture

AUTHORIZATION = {"Authorization": "Bearer domain-record-test"}


class HttpDomainRecordTests(unittest.TestCase):
    def test_multiline_notes_keep_canonical_text_through_create_replace_read_and_replay(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        app_home = initialized_home(root)
        sources = root / "sources"
        record_fixture._write_plugin(sources)
        manifest_path = sources / "catalog_item" / "plugin.json"
        manifest = json.loads(manifest_path.read_text())
        schema = manifest["domain_record_types"][0]["record_schema"]
        schema["properties"]["tags"] = {
            "type": "array",
            "maxItems": 10,
            "items": {"type": "string", "maxLength": 40},
        }
        manifest_path.write_text(json.dumps(manifest))
        install_enable_activate_plugin(app_home, record_fixture.PLUGIN_ID, sources)
        (activated,) = list_activated_domain_record_types(
            app_home=app_home, plugin_source_roots=(sources,)
        )
        endpoint = AppDomainRecordEndpoint(app_home=app_home, plugin_source_roots=(sources,))
        self.addCleanup(endpoint.close)
        client = self.enterContext(TestClient(_route_app(endpoint)))
        identity = {
            "declaring_plugin_id": record_fixture.PLUGIN_ID,
            "record_type_id": record_fixture.RECORD_TYPE_ID,
            "declaration_digest": activated.declaration_digest,
        }
        record_id = None
        cases = (
            (
                "create",
                "Original",
                "First\r\nSecond\tvalue\nThird\rFourth",
                "First Second value Third Fourth",
            ),
            (
                "replace",
                "Revised",
                "Updated\r\n\r\nline\tvalue\nFinal",
                "Updated  line value Final",
            ),
        )
        for revision, (operation, title, note, flattened) in enumerate(cases, start=1):
            with self.subTest(operation=operation):
                action_id = str(uuid.uuid4())
                document = {"title": title, "note": note, "tags": []}
                body = identity | {"action_id": action_id, "document": document}
                if record_id is not None:
                    body |= {"record_id": record_id, "expected_revision": revision - 1}
                headers = AUTHORIZATION | {"Idempotency-Key": action_id}
                mutation = client.post(
                    f"/api/v1/domain-records/{operation}", headers=headers, json=body
                )
                self.assertEqual(
                    mutation.status_code, 201 if operation == "create" else 200, mutation.text
                )
                self.assertFalse(mutation.json()["replayed"])
                self.assertEqual(mutation.json()["revision"], revision)
                record_id = mutation.json()["record_id"]
                read = client.post(
                    "/api/v1/domain-records/read",
                    headers=AUTHORIZATION,
                    json=identity | {"record_id": record_id},
                )
                self.assertEqual(read.status_code, 200, read.text)
                self.assertEqual(read.json()["document"], document)
                self.assertEqual(read.json()["record"]["label"], title)
                self.assertEqual(read.json()["record"]["summary"], flattened)
                semantic = read_domain_record_semantic_snapshot(
                    app_home=app_home, plugin_source_roots=(sources,)
                )
                self.assertEqual(len(semantic.rows), 1)
                self.assertEqual(semantic.rows[0].semantic_text, title + "\n" + flattened)
                self.assertEqual(semantic.rows[0].revision, revision)
                replay = client.post(
                    f"/api/v1/domain-records/{operation}", headers=headers, json=body
                )
                self.assertEqual(replay.status_code, 200, replay.text)
                self.assertTrue(replay.json()["replayed"])
                self.assertEqual(replay.json()["record_id"], record_id)
                self.assertEqual(replay.json()["revision"], revision)
                self.assertEqual(
                    read_domain_record_semantic_snapshot(
                        app_home=app_home, plugin_source_roots=(sources,)
                    ),
                    semantic,
                )

    def test_expected_authority_is_exact_optional_and_conflict_is_not_unknown(self) -> None:
        endpoint = _Endpoint()
        endpoint.read = Mock(side_effect=DomainRecordEndpointConflict("private sentinel"))
        endpoint.replace = Mock(side_effect=DomainRecordEndpointConflict("private sentinel"))
        client = TestClient(_route_app(endpoint))
        expected = {
            "mode_id": "local",
            "settings_revision": None,
            "scope_digest": "sha256:" + "e" * 64,
        }
        common = {
            "declaring_plugin_id": "ai.example.item",
            "record_type_id": "example.item.v1",
            "declaration_digest": "sha256:" + "a" * 64,
            "record_id": endpoint.record_id,
            "expected_authority": expected,
        }
        read = client.post("/api/v1/domain-records/read", headers=AUTHORIZATION, json=common)
        action = str(uuid.uuid4())
        mutation = client.post(
            "/api/v1/domain-records/replace",
            headers=AUTHORIZATION | {"Idempotency-Key": action},
            json=common | {"action_id": action, "expected_revision": 1, "document": {}},
        )
        for response in (read, mutation):
            self.assertEqual(response.status_code, 409, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn("private sentinel", response.text)
            self.assertNotIn("outcome_unknown", response.text)
        self.assertEqual(endpoint.read.call_args.kwargs["expected_authority"], expected)
        self.assertEqual(endpoint.replace.call_args.kwargs["expected_authority"], expected)
        for malformed in (
            {"mode_id": "local", "settings_revision": None},
            expected | {"provider_id": "other.provider"},
            expected | {"scope_digest": "invalid"},
        ):
            response = client.post(
                "/api/v1/domain-records/read",
                headers=AUTHORIZATION,
                json=common | {"expected_authority": malformed},
            )
            self.assertEqual(response.status_code, 422, response.text)
        endpoint.read.assert_called_once()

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

    def test_read_response_exposes_the_canonical_current_version_brane(self) -> None:
        endpoint = _Endpoint()
        response = TestClient(_route_app(endpoint)).post(
            "/api/v1/domain-records/read",
            headers=AUTHORIZATION,
            json={
                "declaring_plugin_id": "ai.example.item",
                "record_type_id": "example.item.v1",
                "declaration_digest": "sha256:" + "a" * 64,
                "record_id": endpoint.record_id,
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json()["version_brane_id"], endpoint.version_brane_id)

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

    def test_inspect_action_uses_exact_read_only_correlation_and_no_store(self) -> None:
        endpoint = _Endpoint()
        action_id = str(uuid.uuid4())
        request_digest = "sha256:" + "b" * 64
        authority_scope_digest = "sha256:" + "d" * 64
        response = TestClient(_route_app(endpoint)).post(
            "/api/v1/domain-records/inspect-action",
            headers=AUTHORIZATION,
            json={
                "declaring_plugin_id": "ai.example.item",
                "action_id": action_id,
                "request_digest": request_digest,
                "authority_scope_digest": authority_scope_digest,
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            endpoint.inspect_calls,
            [
                {
                    "declaring_plugin_id": "ai.example.item",
                    "action_id": action_id,
                    "request_digest": request_digest,
                    "authority_scope_digest": authority_scope_digest,
                }
            ],
        )
        self.assertEqual(
            response.json(),
            {
                "schema_version": 1,
                "declaring_plugin_id": "ai.example.item",
                "authority_kind": "external_provider",
                "action_id": action_id,
                "request_digest": request_digest,
                "authority_scope_digest": authority_scope_digest,
                "inspection_state": "missing",
                "corpus_revision": 7,
            },
        )

    def test_inspect_action_rejects_invalid_scope_digest_before_endpoint(self) -> None:
        endpoint = _Endpoint()
        response = TestClient(_route_app(endpoint)).post(
            "/api/v1/domain-records/inspect-action",
            headers=AUTHORIZATION,
            json={
                "declaring_plugin_id": "ai.example.item",
                "action_id": str(uuid.uuid4()),
                "request_digest": "sha256:" + "b" * 64,
                "authority_scope_digest": "not-a-scope-digest",
            },
        )

        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(endpoint.inspect_calls, [])

    def test_inspect_action_record_is_strict_minimal_mutation_identity(self) -> None:
        endpoint = _Endpoint()
        endpoint.inspected_record = DomainRecordActionInspectionRecordProjection(
            record_id=endpoint.record_id,
            revision=3,
            lifecycle_state="tombstoned",
        )
        action_id = str(uuid.uuid4())
        response = TestClient(_route_app(endpoint)).post(
            "/api/v1/domain-records/inspect-action",
            headers=AUTHORIZATION,
            json={
                "declaring_plugin_id": "ai.example.item",
                "action_id": action_id,
                "request_digest": "sha256:" + "b" * 64,
                "authority_scope_digest": "sha256:" + "d" * 64,
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json()["record"],
            {
                "record_id": endpoint.record_id,
                "revision": 3,
                "lifecycle_state": "tombstoned",
            },
        )
        self.assertNotIn("label", response.json()["record"])
        self.assertNotIn("summary", response.json()["record"])

    def test_external_outcome_unknown_returns_exact_recovery_custody(self) -> None:
        endpoint = _Endpoint()
        endpoint.outcome_unknown = True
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
        schema = TestClient(_route_app(_Endpoint())).get("/openapi.json").json()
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
