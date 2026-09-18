from __future__ import annotations

import importlib
import unittest
from collections.abc import Mapping

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
)
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractInstanceValidationError,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.capabilities.catalog import CapabilityCatalog
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from branespace.plugin_api.contracts.domain_records.external_authority_v1 import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCOPE_SCHEMA_ID,
    DomainRecordExternalAuthorityContractValidationError,
    DomainRecordExternalAuthorityRequest,
    DomainRecordExternalAuthorityResponse,
    validate_domain_record_external_authority_request_payload,
    validate_domain_record_external_authority_response_for_request,
)
from tools.repository.repository_paths import REPOSITORY_ROOT

PLUGIN_ROOT = REPOSITORY_ROOT / "plugins"

EXACT_FACADE_EXPORTS = (
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCOPE_SCHEMA_ID",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS",
    "DomainRecordExternalAuthorityContractValidationError",
    "DomainRecordExternalAuthorityRequest",
    "DomainRecordExternalAuthorityResponse",
    "validate_domain_record_external_authority_request_payload",
    "validate_domain_record_external_authority_response_for_request",
)

EXPECTED_CONTRACT_DIGEST = "sha256:cd4afa70d0d3e3e1216df2231a26f78f43e919317a11c953b27edcd7077100b8"
EXPECTED_SEMANTIC_PROFILE_DIGEST = (
    "sha256:25d1b3f3065c91c69a2040a93ecfe4caac909330a2901eb9eef1b1eeca0dc4af"
)
EXPECTED_REQUEST_SCHEMA_DIGEST = (
    "sha256:9cf8324d15257e0611090e5beb5bfcb0e6d17cc61355c0f9b80c7405bbaaed33"
)
EXPECTED_RESPONSE_SCHEMA_DIGEST = (
    "sha256:1a20913a72ff58d074d097a6f096eeee0e8357dd706d2d17bd90ce8bf874970c"
)

VALIDATION_BUDGET = CapabilityContractInstanceValidationBudget(
    max_nodes=10_000,
    max_depth=16,
    max_string_utf8_bytes=5_000_000,
    max_array_items=1_000,
    max_integer_bits=64,
)

PLUGIN_ID = "example.records"
RECORD_TYPE_ID = "example.record.v1"
OTHER_RECORD_TYPE_ID = "example.other_record.v1"
DECLARATION_DIGEST = "sha256:" + ("1" * 64)
OTHER_DECLARATION_DIGEST = "sha256:" + ("2" * 64)
REQUEST_DIGEST = "sha256:" + ("3" * 64)
CONTENT_DIGEST = "sha256:" + ("4" * 64)
ACTION_ID = "00000000-0000-4000-8000-000000000001"
OTHER_ACTION_ID = "00000000-0000-4000-8000-000000000002"
RECORD_ID = "00000000-0000-4000-8000-000000000003"
OTHER_RECORD_ID = "00000000-0000-4000-8000-000000000004"
VERSION_BRANE_ID = "00000000-0000-4000-8000-000000000005"
DOCUMENT_JSON = '{"label":"Example"}'


def _provider_trace() -> dict[str, object]:
    return {
        "provider_id": "example.records.external",
        "provider_plugin_id": PLUGIN_ID,
        "request_schema": DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID,
        "response_schema": DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID,
    }


def _record(
    *,
    record_id: str = RECORD_ID,
    record_type_id: str = RECORD_TYPE_ID,
    declaration_digest: str = DECLARATION_DIGEST,
    lifecycle_state: str = "active",
    include_document: bool = True,
) -> dict[str, object]:
    value: dict[str, object] = {
        "record_type_id": record_type_id,
        "declaration_digest": declaration_digest,
        "record_id": record_id,
        "revision": 4,
        "version_brane_id": VERSION_BRANE_ID,
        "content_digest": CONTENT_DIGEST,
        "lifecycle_state": lifecycle_state,
        "created_sequence": 1,
        "created_at": "2026-08-31T08:00:00Z",
        "changed_sequence": 4,
        "changed_at": "2026-08-31T09:00:00Z",
    }
    if include_document:
        value["document_json"] = DOCUMENT_JSON
    return value


def _request_payloads() -> dict[str, dict[str, object]]:
    return {
        "query": {
            "schema_version": 1,
            "operation": "query",
            "record_type_id": RECORD_TYPE_ID,
            "declaration_digest": DECLARATION_DIGEST,
            "limit": 2,
        },
        "read": {
            "schema_version": 1,
            "operation": "read",
            "record_type_id": RECORD_TYPE_ID,
            "declaration_digest": DECLARATION_DIGEST,
            "record_id": RECORD_ID,
        },
        "semantic_snapshot": {
            "schema_version": 1,
            "operation": "semantic_snapshot",
            "limit": 257,
        },
        "create": {
            "schema_version": 1,
            "operation": "create",
            "record_type_id": RECORD_TYPE_ID,
            "declaration_digest": DECLARATION_DIGEST,
            "action_id": ACTION_ID,
            "request_digest": REQUEST_DIGEST,
            "document_json": DOCUMENT_JSON,
        },
        "replace": {
            "schema_version": 1,
            "operation": "replace",
            "record_type_id": RECORD_TYPE_ID,
            "declaration_digest": DECLARATION_DIGEST,
            "action_id": ACTION_ID,
            "request_digest": REQUEST_DIGEST,
            "document_json": DOCUMENT_JSON,
            "record_id": RECORD_ID,
            "expected_revision": 3,
        },
        "tombstone": {
            "schema_version": 1,
            "operation": "tombstone",
            "record_type_id": RECORD_TYPE_ID,
            "declaration_digest": DECLARATION_DIGEST,
            "action_id": ACTION_ID,
            "request_digest": REQUEST_DIGEST,
            "record_id": RECORD_ID,
            "expected_revision": 3,
        },
        "inspect_action": {
            "schema_version": 1,
            "operation": "inspect_action",
            "action_id": ACTION_ID,
            "request_digest": REQUEST_DIGEST,
        },
    }


def _common_response(operation: str) -> dict[str, object]:
    return {
        "schema_version": 1,
        "operation": operation,
        "corpus_revision": 9,
        "provider_trace": _provider_trace(),
    }


def _response_payloads() -> dict[str, dict[str, object]]:
    return {
        "query": {
            **_common_response("query"),
            "record_type_id": RECORD_TYPE_ID,
            "declaration_digest": DECLARATION_DIGEST,
            "records": [_record()],
            "truncated": False,
        },
        "read": {
            **_common_response("read"),
            "record_type_id": RECORD_TYPE_ID,
            "declaration_digest": DECLARATION_DIGEST,
            "found": True,
            "record": _record(),
        },
        "semantic_snapshot": {
            **_common_response("semantic_snapshot"),
            "records": [_record()],
            "truncated": False,
        },
        "create": {
            **_common_response("create"),
            "record_type_id": RECORD_TYPE_ID,
            "declaration_digest": DECLARATION_DIGEST,
            "action_id": ACTION_ID,
            "request_digest": REQUEST_DIGEST,
            "result_state": "created",
            "replayed": False,
            "record": _record(),
        },
        "replace": {
            **_common_response("replace"),
            "record_type_id": RECORD_TYPE_ID,
            "declaration_digest": DECLARATION_DIGEST,
            "action_id": ACTION_ID,
            "request_digest": REQUEST_DIGEST,
            "result_state": "updated",
            "replayed": False,
            "record": _record(),
        },
        "tombstone": {
            **_common_response("tombstone"),
            "record_type_id": RECORD_TYPE_ID,
            "declaration_digest": DECLARATION_DIGEST,
            "action_id": ACTION_ID,
            "request_digest": REQUEST_DIGEST,
            "result_state": "tombstoned",
            "replayed": False,
            "record": _record(lifecycle_state="tombstoned", include_document=False),
        },
        "inspect_action": {
            **_common_response("inspect_action"),
            "action_id": ACTION_ID,
            "request_digest": REQUEST_DIGEST,
            "inspection_state": "missing",
        },
    }


class ExternalDomainRecordAuthorityCapabilityContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.discovery = discover_source_plugins([PLUGIN_ROOT])
        if cls.discovery.errors or cls.discovery.conflicts:
            raise AssertionError("plugin source catalog is not structurally valid")
        cls.contract_catalog = DeclaredCapabilityContractCatalog.from_source_records(
            cls.discovery.records
        )
        packages = {
            package.contract_id: package
            for package in cls.contract_catalog.packages()
            if package.declared_steward_plugin_id
            == DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID
        }
        cls.package = packages[DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID]
        cls.manifest = next(
            record.manifest
            for record in cls.discovery.records
            if record.manifest.id == DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID
        )

    def test_exact_universal_identities_and_high_risk_are_frozen(self) -> None:
        self.assertEqual(
            DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
            "domain.records.external_authority",
        )
        self.assertEqual(
            DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID,
            "ai.branespace.core.domain_records",
        )
        self.assertEqual(
            DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID,
            "domain.records.external_authority.v1",
        )
        self.assertEqual(
            DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID,
            "domain.records.external_authority.request.v1",
        )
        self.assertEqual(
            DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID,
            "domain.records.external_authority.response.v1",
        )
        self.assertEqual(
            DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCOPE_SCHEMA_ID,
            "domain.records.external_authority_scope.v1",
        )
        self.assertIs(DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS, RiskClass.HIGH)

    def test_steward_keeps_the_external_package_exact_after_additive_release(self) -> None:
        self.assertTrue(self.contract_catalog.structurally_valid())
        self.assertEqual(
            self.package.declared_steward_plugin_id,
            DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID,
        )
        self.assertEqual(
            self.package.capability_name,
            DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
        )
        self.assertEqual(
            self.package.contract_digest,
            DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST,
        )
        self.assertEqual(
            self.package.request_schema_id,
            DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID,
        )
        self.assertEqual(
            self.package.response_schema_id,
            DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID,
        )
        self.assertEqual(
            (
                self.package.contract_digest,
                self.package.semantic_profile_digest,
                self.package.request_schema_digest,
                self.package.response_schema_digest,
            ),
            (
                EXPECTED_CONTRACT_DIGEST,
                EXPECTED_SEMANTIC_PROFILE_DIGEST,
                EXPECTED_REQUEST_SCHEMA_DIGEST,
                EXPECTED_RESPONSE_SCHEMA_DIGEST,
            ),
        )
        self.assertEqual(
            self.package.profile_id,
            "domain.records.external_authority.semantics.v1",
        )
        self.assertEqual(
            {
                package.contract_id
                for package in self.contract_catalog.packages()
                if package.declared_steward_plugin_id
                == DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID
            },
            {
                DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID,
                "domain.records.plugin_local_authority.v1",
            },
        )

        providers = CapabilityCatalog.from_manifests([self.manifest])
        self.assertEqual(self.manifest.version, "0.1.1")
        self.assertEqual(self.manifest.entrypoints, {})
        self.assertEqual(self.manifest.capabilities.provides, ())
        self.assertEqual(self.manifest.capabilities.requires, ())
        self.assertEqual(self.manifest.capabilities.contract_requirements, ())
        self.assertEqual(self.manifest.runtime_artifacts, ())
        self.assertEqual(self.manifest.brane_types, ())
        self.assertEqual(self.manifest.relation_types, ())
        self.assertEqual(self.manifest.event_types, ())
        self.assertEqual(self.manifest.projections, ())
        self.assertEqual(self.manifest.streams, ())
        self.assertEqual(self.manifest.migrations, ())
        self.assertEqual(self.manifest.settings_schema, {})
        self.assertEqual(self.manifest.settings_actions, ())
        self.assertEqual(self.manifest.metadata_facet_schemas, ())
        self.assertEqual(self.manifest.connection_types, ())
        self.assertEqual(self.manifest.domain_record_types, ())
        self.assertEqual(self.manifest.domain_record_presentations, ())
        self.assertIsNone(self.manifest.domain_record_authority)
        self.assertEqual(self.manifest.view_types, ())
        self.assertEqual(
            providers.providers_for(DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME),
            (),
        )

    def test_manifest_schemas_are_closed_bounded_supersets_of_all_variants(self) -> None:
        operations = frozenset(
            {
                "query",
                "read",
                "semantic_snapshot",
                "create",
                "replace",
                "tombstone",
                "inspect_action",
            }
        )
        request = self.package.request_schema
        self.assertEqual(
            frozenset(request["properties"]),
            frozenset(
                {
                    "schema_version",
                    "operation",
                    "record_type_id",
                    "declaration_digest",
                    "limit",
                    "cursor",
                    "record_id",
                    "action_id",
                    "request_digest",
                    "expected_revision",
                    "document_json",
                }
            ),
        )
        self.assertEqual(frozenset(request["required"]), {"schema_version", "operation"})
        self.assertIs(request["additionalProperties"], False)
        self.assertEqual(frozenset(request["properties"]["operation"]["enum"]), operations)
        self.assertEqual(request["properties"]["limit"]["maximum"], 257)
        self.assertEqual(request["properties"]["cursor"]["maxLength"], 4_096)
        self.assertEqual(request["properties"]["document_json"]["maxLength"], 65_536)
        self.assertEqual(
            request["properties"]["expected_revision"]["maximum"],
            (1 << 53) - 1,
        )

        response = self.package.response_schema
        self.assertEqual(
            frozenset(response["required"]),
            {"schema_version", "operation", "corpus_revision", "provider_trace"},
        )
        self.assertIs(response["additionalProperties"], False)
        self.assertEqual(frozenset(response["properties"]["operation"]["enum"]), operations)
        self.assertEqual(response["properties"]["records"]["maxItems"], 257)
        self.assertEqual(
            response["properties"]["cursor"]["maxLength"],
            request["properties"]["cursor"]["maxLength"],
        )
        self.assertEqual(
            response["properties"]["record"],
            response["properties"]["records"]["items"],
        )
        record = response["properties"]["record"]
        self.assertIs(record["additionalProperties"], False)
        self.assertEqual(
            frozenset(record["required"]),
            frozenset(
                {
                    "record_type_id",
                    "declaration_digest",
                    "record_id",
                    "revision",
                    "version_brane_id",
                    "content_digest",
                    "lifecycle_state",
                    "created_sequence",
                    "created_at",
                    "changed_sequence",
                    "changed_at",
                }
            ),
        )
        self.assertEqual(record["properties"]["document_json"]["maxLength"], 65_536)
        trace = response["properties"]["provider_trace"]
        self.assertIs(trace["additionalProperties"], False)
        self.assertEqual(
            trace["properties"]["request_schema"]["const"],
            DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID,
        )
        self.assertEqual(
            trace["properties"]["response_schema"]["const"],
            DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID,
        )

    def test_semantic_profile_commits_the_security_and_effect_boundaries(self) -> None:
        document = self.package.semantic_profile_document
        for clause in (
            "required risk is high",
            "sole canonical record store",
            "Core retains no durable local record mirror",
            "bounded process-local opaque cursor custody",
            "Request data cannot select or widen them",
            "domain.records.external_authority_scope.v1",
            "Core never automatically retries a mutation whose effect may have occurred",
            "outcome_unknown",
            "at most 4 MiB of canonical record data",
            "Secrets, connection interiors, provider diagnostics",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, document)

    def test_every_tagged_variant_matches_schema_and_domain_validation(self) -> None:
        requests = _request_payloads()
        responses = _response_payloads()
        self.assertEqual(
            frozenset(requests),
            frozenset(
                {
                    "query",
                    "read",
                    "semantic_snapshot",
                    "create",
                    "replace",
                    "tombstone",
                    "inspect_action",
                }
            ),
        )
        self.assertEqual(frozenset(responses), frozenset(requests))

        for operation in requests:
            with self.subTest(operation=operation):
                request_payload = requests[operation]
                response_payload = responses[operation]
                validate_capability_contract_instance(
                    self.package.request_schema,
                    request_payload,
                    budget=VALIDATION_BUDGET,
                )
                validated_request = validate_domain_record_external_authority_request_payload(
                    request_payload
                )
                request = DomainRecordExternalAuthorityRequest.from_payload(request_payload)
                self.assertIsInstance(validated_request, Mapping)
                self.assertEqual(request.operation, operation)
                self.assertEqual(request.payload, validated_request)

                validate_capability_contract_instance(
                    self.package.response_schema,
                    response_payload,
                    budget=VALIDATION_BUDGET,
                )
                response = DomainRecordExternalAuthorityResponse.from_payload(response_payload)
                self.assertEqual(response.operation, operation)
                validate_domain_record_external_authority_response_for_request(
                    request,
                    response,
                )

    def test_variant_fields_are_closed_even_when_the_structural_schema_allows_them(self) -> None:
        query = _request_payloads()["query"]
        invalid_requests = (
            {**query, "action_id": ACTION_ID},
            {key: value for key, value in query.items() if key != "declaration_digest"},
            {**query, "cursor": None},
            {**_request_payloads()["tombstone"], "document_json": DOCUMENT_JSON},
            {**_request_payloads()["inspect_action"], "record_type_id": RECORD_TYPE_ID},
        )
        for payload in invalid_requests:
            with (
                self.subTest(payload=payload),
                self.assertRaises(DomainRecordExternalAuthorityContractValidationError),
            ):
                DomainRecordExternalAuthorityRequest.from_payload(payload)

        unknown_request_field = {**query, "provider_id": "caller.selected"}
        with self.assertRaises(CapabilityContractInstanceValidationError):
            validate_capability_contract_instance(
                self.package.request_schema,
                unknown_request_field,
                budget=VALIDATION_BUDGET,
            )
        with self.assertRaises(DomainRecordExternalAuthorityContractValidationError):
            DomainRecordExternalAuthorityRequest.from_payload(unknown_request_field)

        response = _response_payloads()["query"]
        unknown_response_field = {**response, "raw_provider_body": {}}
        with self.assertRaises(CapabilityContractInstanceValidationError):
            validate_capability_contract_instance(
                self.package.response_schema,
                unknown_response_field,
                budget=VALIDATION_BUDGET,
            )
        with self.assertRaises(DomainRecordExternalAuthorityContractValidationError):
            DomainRecordExternalAuthorityResponse.from_payload(unknown_response_field)

    def test_ids_digests_revisions_documents_and_operation_limits_fail_closed(self) -> None:
        invalid_requests = (
            {**_request_payloads()["query"], "limit": 0},
            {**_request_payloads()["query"], "limit": 51},
            {**_request_payloads()["semantic_snapshot"], "limit": 258},
            {**_request_payloads()["read"], "record_id": "not-a-uuid"},
            {**_request_payloads()["read"], "declaration_digest": "sha256:" + ("A" * 64)},
            {**_request_payloads()["replace"], "expected_revision": False},
            {**_request_payloads()["replace"], "expected_revision": 0},
            {**_request_payloads()["replace"], "expected_revision": 1 << 53},
            {**_request_payloads()["replace"], "expected_revision": 1 << 63},
            {**_request_payloads()["create"], "document_json": '{ "label":"Example"}'},
            {**_request_payloads()["create"], "document_json": '{"label":}'},
            {
                **_request_payloads()["create"],
                "document_json": '{"label":"' + ("x" * 65_536) + '"}',
            },
        )
        for payload in invalid_requests:
            with (
                self.subTest(payload_keys=tuple(payload)),
                self.assertRaises(DomainRecordExternalAuthorityContractValidationError),
            ):
                DomainRecordExternalAuthorityRequest.from_payload(payload)

        invalid_records = (
            {**_record(), "revision": 0},
            {**_record(), "changed_sequence": False},
            {**_record(), "created_sequence": 5, "changed_sequence": 4},
            {**_record(), "version_brane_id": "not-a-uuid"},
            {**_record(), "content_digest": "sha256:" + ("A" * 64)},
            {**_record(), "changed_at": "not-a-time"},
        )
        for record in invalid_records:
            payload = {**_response_payloads()["read"], "record": record}
            with (
                self.subTest(record=record),
                self.assertRaises(DomainRecordExternalAuthorityContractValidationError),
            ):
                DomainRecordExternalAuthorityResponse.from_payload(payload)

    def test_response_must_correlate_to_the_exact_request(self) -> None:
        cases = (
            (
                _request_payloads()["query"],
                _response_payloads()["read"],
            ),
            (
                _request_payloads()["read"],
                {
                    **_response_payloads()["read"],
                    "record": _record(record_id=OTHER_RECORD_ID),
                },
            ),
            (
                _request_payloads()["query"],
                {
                    **_response_payloads()["query"],
                    "declaration_digest": OTHER_DECLARATION_DIGEST,
                    "records": [
                        _record(
                            declaration_digest=OTHER_DECLARATION_DIGEST,
                        )
                    ],
                },
            ),
            (
                _request_payloads()["create"],
                {
                    **_response_payloads()["create"],
                    "action_id": OTHER_ACTION_ID,
                },
            ),
            (
                _request_payloads()["replace"],
                {
                    **_response_payloads()["replace"],
                    "record": _record(record_id=OTHER_RECORD_ID),
                },
            ),
        )
        for request_payload, response_payload in cases:
            request = DomainRecordExternalAuthorityRequest.from_payload(request_payload)
            response = DomainRecordExternalAuthorityResponse.from_payload(response_payload)
            with (
                self.subTest(
                    request_operation=request.operation,
                    response_operation=response.operation,
                ),
                self.assertRaises(DomainRecordExternalAuthorityContractValidationError),
            ):
                validate_domain_record_external_authority_response_for_request(
                    request,
                    response,
                )

        limited_request = DomainRecordExternalAuthorityRequest.from_payload(
            {**_request_payloads()["query"], "limit": 1}
        )
        second = _record(record_id=OTHER_RECORD_ID)
        second["version_brane_id"] = "00000000-0000-4000-8000-000000000006"
        excessive_response = DomainRecordExternalAuthorityResponse.from_payload(
            {
                **_response_payloads()["query"],
                "records": [_record(), second],
            }
        )
        with self.assertRaises(DomainRecordExternalAuthorityContractValidationError):
            validate_domain_record_external_authority_response_for_request(
                limited_request,
                excessive_response,
            )

    def test_missing_inspection_cannot_smuggle_a_stored_result(self) -> None:
        payload = {
            **_response_payloads()["inspect_action"],
            "original_operation": "create",
            "record_type_id": RECORD_TYPE_ID,
            "declaration_digest": DECLARATION_DIGEST,
            "result_state": "created",
            "replayed": False,
            "record": _record(),
        }
        with self.assertRaises(DomainRecordExternalAuthorityContractValidationError):
            DomainRecordExternalAuthorityResponse.from_payload(payload)

    def test_facade_is_the_exact_closed_alias_surface(self) -> None:
        facade = importlib.import_module(
            "branespace.plugin_api.contracts.domain_records.external_authority_v1"
        )
        intermediate = importlib.import_module("branespace.plugin_api.contracts.domain_records")
        canonical = importlib.import_module(
            "branespace.kernel.domain.domain_records.external_authority"
        )

        self.assertEqual(facade.__all__, EXACT_FACADE_EXPORTS)
        self.assertEqual(intermediate.__all__, ())
        for name in EXACT_FACADE_EXPORTS:
            with self.subTest(name=name):
                self.assertIs(getattr(facade, name), getattr(canonical, name))


if __name__ == "__main__":
    unittest.main()
