from __future__ import annotations

import base64
import copy
import importlib
import struct
import unittest

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractInstanceValidationError,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.relevance.query_v1 import (
    validate_relevance_query_request_for_grant,
)
from branespace.kernel.services.capabilities.catalog import CapabilityCatalog
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from branespace.plugin_api.contracts.relevance.query_v1 import (
    RELEVANCE_FEDERATION_PROJECTION_SCHEMA_ID,
    RELEVANCE_QUERY_AUTHORITY_KINDS,
    RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_CONTRACT_DIGEST,
    RELEVANCE_QUERY_CONTRACT_ID,
    RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID,
    RELEVANCE_QUERY_DISCLOSURE_CLASSES,
    RELEVANCE_QUERY_EGRESS_CLASSES,
    RELEVANCE_QUERY_REQUEST_DIGEST_PROTOCOL,
    RelevanceQueryAuthorityScope,
    RelevanceQueryContractValidationError,
    RelevanceQueryOperationSeal,
    RelevanceQueryRequest,
    RelevanceQueryResponse,
    relevance_query_authority_scope_digest,
    relevance_query_request_digest,
    relevance_query_route_digest,
    validate_relevance_query_authority_scope_payload,
    validate_relevance_query_operation_seal_payload,
    validate_relevance_query_response_for_request,
)

from ._query_v1_test_support import (
    _BUDGET,
    _EXACT_FACADE_EXPORTS,
    _EXPECTED_DIGESTS,
    _PLUGIN_ROOT,
    _authority,
    _authority_query_request,
    _bind_request_authority,
    _claim,
    _host_local_authority_query_request,
    _host_local_vector_request,
    _host_vector_request,
    _id,
    _independent_contract_digests,
    _plugin_local_request,
    _response,
    _route,
    _sha,
)


class RelevanceQueryV1ContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.discovery = discover_source_plugins([_PLUGIN_ROOT])
        cls.catalog = DeclaredCapabilityContractCatalog.from_source_records(cls.discovery.records)
        cls.package = next(
            package
            for package in cls.catalog.packages()
            if package.declared_steward_plugin_id == RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID
        )
        cls.manifest = next(
            record.manifest
            for record in cls.discovery.records
            if record.manifest.id == RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID
        )

    def test_inert_steward_owns_one_exact_reproduced_package(self) -> None:
        self.assertEqual(self.discovery.errors, ())
        self.assertEqual(self.discovery.conflicts, ())
        self.assertTrue(self.catalog.structurally_valid())
        self.assertEqual(self.manifest.version, "0.1.0")
        self.assertEqual(self.package.contract_id, RELEVANCE_QUERY_CONTRACT_ID)
        self.assertEqual(self.package.capability_name, RELEVANCE_QUERY_CAPABILITY_NAME)
        self.assertEqual(self.package.contract_digest, RELEVANCE_QUERY_CONTRACT_DIGEST)
        self.assertEqual(_independent_contract_digests(), _EXPECTED_DIGESTS)

        capability_catalog = CapabilityCatalog.from_manifests([self.manifest])
        self.assertEqual(self.manifest.entrypoints, {})
        self.assertEqual(self.manifest.capabilities.provides, ())
        self.assertEqual(self.manifest.capabilities.requires, ())
        self.assertEqual(self.manifest.capabilities.contract_requirements, ())
        self.assertEqual(self.manifest.runtime_artifacts, ())
        self.assertEqual(
            capability_catalog.providers_for(RELEVANCE_QUERY_CAPABILITY_NAME),
            (),
        )

    def test_facade_is_the_exact_external_leaf(self) -> None:
        facade = importlib.import_module("branespace.plugin_api.contracts.relevance.query_v1")
        self.assertEqual(facade.__all__, _EXACT_FACADE_EXPORTS)
        self.assertEqual(
            RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
            "relevance.query.authority_scope.v1",
        )
        self.assertEqual(
            RELEVANCE_FEDERATION_PROJECTION_SCHEMA_ID,
            "relevance.federation.v1",
        )
        self.assertEqual(
            RELEVANCE_QUERY_DISCLOSURE_CLASSES,
            frozenset({"query_vector", "query_content"}),
        )
        self.assertEqual(
            RELEVANCE_QUERY_AUTHORITY_KINDS,
            frozenset({"core_local", "plugin_local_provider", "external_provider"}),
        )
        self.assertEqual(
            RELEVANCE_QUERY_EGRESS_CLASSES,
            frozenset(
                {
                    "local_process",
                    "local_network",
                    "user_owned_remote",
                    "external_provider",
                }
            ),
        )

    def test_authority_scope_is_closed_content_free_and_exactly_bound(self) -> None:
        payload = _authority_query_request()
        raw_scope = payload["authority_scope"]
        scope = RelevanceQueryAuthorityScope.from_payload(raw_scope)
        self.assertEqual(scope.schema_id, RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID)
        self.assertEqual(scope.disclosure_class, "query_content")
        self.assertEqual(
            scope.digest,
            payload["route"]["authority_scope_digest"],  # type: ignore[index]
        )
        self.assertEqual(
            validate_relevance_query_authority_scope_payload(raw_scope),
            scope.payload,
        )
        self.assertEqual(relevance_query_authority_scope_digest(scope), scope.digest)

        vector_payload = _host_vector_request()
        vector_scope = RelevanceQueryAuthorityScope.from_payload(vector_payload["authority_scope"])
        self.assertEqual(vector_scope.disclosure_class, "query_vector")
        self.assertEqual(
            vector_scope.payload["disclosure"]["vector_space_digest"],
            vector_payload["query"]["vector_space_digest"],  # type: ignore[index]
        )

        leaked_content = _authority_query_request()["authority_scope"]
        leaked_content["disclosure"]["content"] = "Acme renewal risk"  # type: ignore[index]
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "fields"):
            RelevanceQueryAuthorityScope.from_payload(leaked_content)

        leaked_secret = _authority_query_request()["authority_scope"]
        leaked_secret["connection"]["secret"] = "forbidden"  # type: ignore[index]
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "fields"):
            RelevanceQueryAuthorityScope.from_payload(leaked_secret)

        unclassified = _authority_query_request()["authority_scope"]
        unclassified["destination"]["egress_class"] = "none"  # type: ignore[index]
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "egress_class"):
            RelevanceQueryAuthorityScope.from_payload(unclassified)

        caller_drift = _authority_query_request()
        caller_drift["authority_scope"]["caller"]["purpose_id"] = (  # type: ignore[index]
            "spatial.other.v1"
        )
        drift_scope = RelevanceQueryAuthorityScope.from_payload(caller_drift["authority_scope"])
        drift_route = caller_drift["route"]
        drift_route["authority_scope_digest"] = drift_scope.digest  # type: ignore[index]
        drift_route_without_digest = {  # type: ignore[union-attr]
            key: nested
            for key, nested in drift_route.items()  # type: ignore[union-attr]
            if key != "route_digest"
        }
        drift_route["route_digest"] = relevance_query_route_digest(  # type: ignore[index]
            drift_route_without_digest
        )
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "does not match"):
            RelevanceQueryRequest.from_payload(caller_drift)

        scope_digest_drift = _authority_query_request()
        scope_digest_drift["route"]["authority_scope_digest"] = _sha("0")  # type: ignore[index]
        drift_route = scope_digest_drift["route"]
        drift_route_without_digest = {  # type: ignore[union-attr]
            key: nested
            for key, nested in drift_route.items()  # type: ignore[union-attr]
            if key != "route_digest"
        }
        drift_route["route_digest"] = relevance_query_route_digest(  # type: ignore[index]
            drift_route_without_digest
        )
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "scope digest"):
            RelevanceQueryRequest.from_payload(scope_digest_drift)

    def test_operation_seal_and_scoped_grant_are_exact_request_bindings(self) -> None:
        request = RelevanceQueryRequest.from_payload(_authority_query_request())
        seal = request.operation_seal
        self.assertIsInstance(seal, RelevanceQueryOperationSeal)
        self.assertNotEqual(seal.operation_nonce, request.payload["operation_id"])
        self.assertEqual(seal.payload["operation_id"], request.payload["operation_id"])
        self.assertEqual(
            seal.payload["caller_plugin_id"],
            request.payload["caller"]["plugin_id"],
        )
        self.assertEqual(seal.payload["capability_name"], RELEVANCE_QUERY_CAPABILITY_NAME)
        self.assertEqual(seal.payload["risk_class"], RiskClass.HIGH.value)
        self.assertEqual(
            RELEVANCE_QUERY_REQUEST_DIGEST_PROTOCOL,
            "relevance.query.request_digest.v1",
        )
        request_body = {
            key: nested for key, nested in request.payload.items() if key != "operation_seal"
        }
        self.assertEqual(
            seal.payload["request_digest"],
            relevance_query_request_digest(request_body),
        )
        self.assertEqual(
            validate_relevance_query_operation_seal_payload(seal.payload),
            seal.payload,
        )
        route = request.payload["route"]
        grant = ScopedPermissionGrant(
            caller_plugin_id=request.payload["caller"]["plugin_id"],
            capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=route["authority_scope_schema_id"],
            authority_scope_digest=route["authority_scope_digest"],
        )
        validate_relevance_query_request_for_grant(request, grant)

        seal_drift = _authority_query_request()
        seal_drift["operation_seal"]["deadline_unix_ms"] += 1  # type: ignore[index,operator]
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "operation seal"):
            RelevanceQueryRequest.from_payload(seal_drift)

        reused_operation_id = _authority_query_request()
        reused_operation_id["operation_seal"]["operation_nonce"] = reused_operation_id[  # type: ignore[index]
            "operation_id"
        ]
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "distinct"):
            RelevanceQueryRequest.from_payload(reused_operation_id)

        request_mutations = {
            "operation_id": lambda item: item.__setitem__("operation_id", _id(901)),
            "focus": lambda item: item["focus"].__setitem__(  # type: ignore[union-attr]
                "completed_content_revision", 13
            ),
            "query": lambda item: item["query"]["items"][0].__setitem__(  # type: ignore[index]
                "text", "changed under the same operation seal"
            ),
            "target_classes": lambda item: item["target_classes"][0].__setitem__(  # type: ignore[index]
                "facet_declaration_digest", _sha("1")
            ),
            "max_results": lambda item: item.__setitem__("max_results", 3),
            "deadline_unix_ms": lambda item: item.__setitem__(
                "deadline_unix_ms", 1_788_489_600_001
            ),
        }
        for component, mutate in request_mutations.items():
            mutated = copy.deepcopy(_authority_query_request())
            mutate(mutated)
            with (
                self.subTest(component=component),
                self.assertRaisesRegex(
                    RelevanceQueryContractValidationError,
                    "request digest",
                ),
            ):
                RelevanceQueryRequest.from_payload(mutated)

        coherent_mutations: list[tuple[str, dict[str, object]]] = []

        caller_mutation = _authority_query_request()
        caller_seal = copy.deepcopy(caller_mutation["operation_seal"])
        caller_mutation["caller"]["purpose_id"] = "spatial.audit.relevance.v1"  # type: ignore[index]
        _bind_request_authority(caller_mutation)
        caller_mutation["operation_seal"] = caller_seal
        coherent_mutations.append(("caller", caller_mutation))

        scope_mutation = _authority_query_request()
        scope_seal = copy.deepcopy(scope_mutation["operation_seal"])
        scope_mutation["route"]["privacy_scope_digest"] = _sha("1")  # type: ignore[index]
        _bind_request_authority(scope_mutation)
        scope_mutation["operation_seal"] = scope_seal
        coherent_mutations.append(("authority_scope", scope_mutation))

        route_mutation = _authority_query_request()
        route_seal = copy.deepcopy(route_mutation["operation_seal"])
        route_mutation["route"]["ranking"]["index_generation"] = 4  # type: ignore[index]
        _bind_request_authority(route_mutation)
        route_mutation["operation_seal"] = route_seal
        coherent_mutations.append(("route", route_mutation))

        for component, mutated in coherent_mutations:
            with (
                self.subTest(component=component),
                self.assertRaisesRegex(
                    RelevanceQueryContractValidationError,
                    "request digest",
                ),
            ):
                RelevanceQueryRequest.from_payload(mutated)

        grant_drifts = (
            {
                "caller_plugin_id": "ai.branespace.other",
                "capability_name": RELEVANCE_QUERY_CAPABILITY_NAME,
                "risk_class": RiskClass.HIGH,
                "authority_scope_schema_id": route["authority_scope_schema_id"],
                "authority_scope_digest": route["authority_scope_digest"],
            },
            {
                "caller_plugin_id": request.payload["caller"]["plugin_id"],
                "capability_name": RELEVANCE_QUERY_CAPABILITY_NAME,
                "risk_class": RiskClass.MEDIUM,
                "authority_scope_schema_id": route["authority_scope_schema_id"],
                "authority_scope_digest": route["authority_scope_digest"],
            },
            {
                "caller_plugin_id": request.payload["caller"]["plugin_id"],
                "capability_name": RELEVANCE_QUERY_CAPABILITY_NAME,
                "risk_class": RiskClass.HIGH,
                "authority_scope_schema_id": route["authority_scope_schema_id"],
                "authority_scope_digest": _sha("0"),
            },
        )
        for values in grant_drifts:
            with (
                self.subTest(values=values),
                self.assertRaisesRegex(
                    RelevanceQueryContractValidationError,
                    "does not authorize",
                ),
            ):
                validate_relevance_query_request_for_grant(
                    request,
                    ScopedPermissionGrant(**values),  # type: ignore[arg-type]
                )

    def test_authority_query_and_scored_claim_match_closed_schemas(self) -> None:
        request_payload = _authority_query_request()
        response_payload = _response()
        validate_capability_contract_instance(
            self.package.request_schema,
            request_payload,
            budget=_BUDGET,
        )
        validate_capability_contract_instance(
            self.package.response_schema,
            response_payload,
            budget=_BUDGET,
        )

        request = RelevanceQueryRequest.from_payload(request_payload)
        response = RelevanceQueryResponse.from_payload(response_payload)
        validate_relevance_query_response_for_request(request, response)

        uuid_authority = _response()
        uuid_authority["claims"][0]["target"]["authority_id"] = _id(1)  # type: ignore[index]
        with self.assertRaisesRegex(
            RelevanceQueryContractValidationError,
            "plugin/mode authority coordinate",
        ):
            RelevanceQueryResponse.from_payload(uuid_authority)

        self.assertEqual(request.request_mode, "authority_query")
        self.assertEqual(response.claims[0]["rank"], 1)
        self.assertFalse(response.proves_no_match)
        request_payload["query"]["items"][0]["text"] = "changed"  # type: ignore[index]
        self.assertEqual(request.payload["query"]["items"][0]["text"], "Acme renewal risk")

    def test_specialized_validator_closes_tagged_variants_beyond_adr117_schema(self) -> None:
        incomplete_disclosure = _authority_query_request()
        incomplete_disclosure["authority_scope"]["disclosure"] = {  # type: ignore[index]
            "class": "query_content"
        }
        validate_capability_contract_instance(
            self.package.request_schema,
            incomplete_disclosure,
            budget=_BUDGET,
        )
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "fields"):
            RelevanceQueryRequest.from_payload(incomplete_disclosure)

        incomplete_connection = _authority_query_request()
        incomplete_connection["route"]["connection"] = {"kind": "bound"}  # type: ignore[index]
        validate_capability_contract_instance(
            self.package.request_schema,
            incomplete_connection,
            budget=_BUDGET,
        )
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "fields"):
            RelevanceQueryRequest.from_payload(incomplete_connection)

    def test_host_vector_is_finite_exact_space_data(self) -> None:
        request = RelevanceQueryRequest.from_payload(_host_vector_request())
        self.assertEqual(request.request_mode, "host_vector")
        host_local = RelevanceQueryRequest.from_payload(_host_local_vector_request())
        self.assertEqual(host_local.payload["route"]["route_kind"], "host_local_projection")
        explicit_local = RelevanceQueryRequest.from_payload(
            _host_local_vector_request(explicit_settings=True)
        )
        self.assertEqual(explicit_local.payload["route"]["settings"]["kind"], "revision")
        local_content = RelevanceQueryRequest.from_payload(_host_local_authority_query_request())
        self.assertEqual(local_content.request_mode, "authority_query")

        invalid = _host_vector_request()
        invalid["query"]["data"] = base64.b64encode(  # type: ignore[index]
            struct.pack("<3f", float("nan"), 0.0, 1.0)
        ).decode("ascii")
        with self.assertRaisesRegex(
            RelevanceQueryContractValidationError,
            "finite float32",
        ):
            RelevanceQueryRequest.from_payload(invalid)

        noncanonical = _host_vector_request()
        noncanonical["query"].update(  # type: ignore[union-attr]
            {"dimensions": 1, "data": "AAAAAB=="}
        )
        with self.assertRaisesRegex(
            RelevanceQueryContractValidationError,
            "canonical base64",
        ):
            RelevanceQueryRequest.from_payload(noncanonical)

    def test_plugin_local_routes_are_connectionless_and_local_process(self) -> None:
        host_local_payload = _plugin_local_request(route_kind="host_local_projection")
        host_route = host_local_payload["route"]
        host_route.update(  # type: ignore[union-attr]
            {
                "provider_plugin_id": "ai.branespace.core.relevance",
                "provider_plugin_version": "0.1.0",
                "provider_manifest_digest": _sha("0"),
            }
        )
        _bind_request_authority(host_local_payload)
        host_local = RelevanceQueryRequest.from_payload(host_local_payload)
        self.assertEqual(host_local.payload["route"]["query_mode"], "host_vector")
        self.assertNotEqual(
            host_local.payload["route"]["provider_plugin_id"],
            host_local.payload["route"]["source_plugin_id"],
        )
        self.assertEqual(
            host_local.payload["route"]["settings"]["kind"],
            "default_without_record",
        )

        authority_local_payload = _plugin_local_request(
            route_kind="authority_local_provider",
            settings={"kind": "revision", "revision": "plugin-settings-4"},
        )
        validate_capability_contract_instance(
            self.package.request_schema,
            authority_local_payload,
            budget=_BUDGET,
        )
        authority_local = RelevanceQueryRequest.from_payload(authority_local_payload)
        self.assertEqual(authority_local.request_mode, "authority_query")
        self.assertEqual(authority_local.payload["route"]["connection"], {"kind": "none"})
        self.assertEqual(
            authority_local.payload["route"]["destination"]["egress_class"],
            "local_process",
        )

        invalid_routes = []
        plugin_connected = _plugin_local_request(route_kind="authority_local_provider")["route"]
        plugin_connected["connection"] = {"kind": "bound", "binding_digest": _sha("c")}  # type: ignore[index]
        invalid_routes.append((plugin_connected, "connection"))

        plugin_remote = _plugin_local_request(route_kind="authority_local_provider")["route"]
        plugin_remote["destination"]["egress_class"] = "user_owned_remote"  # type: ignore[index]
        invalid_routes.append((plugin_remote, "local_process"))

        plugin_missing_settings = _plugin_local_request(route_kind="authority_local_provider")[
            "route"
        ]
        plugin_missing_settings["settings"] = {"kind": "none"}  # type: ignore[index]
        invalid_routes.append((plugin_missing_settings, "settings"))

        plugin_missing_runtime = _plugin_local_request(route_kind="authority_local_provider")[
            "route"
        ]
        plugin_missing_runtime["source_runtime"] = {"kind": "none"}  # type: ignore[index]
        invalid_routes.append((plugin_missing_runtime, "runtime artifact"))

        plugin_foreign_provider = _plugin_local_request(route_kind="authority_local_provider")[
            "route"
        ]
        plugin_foreign_provider["provider_plugin_id"] = "ai.branespace.other"  # type: ignore[index]
        invalid_routes.append((plugin_foreign_provider, "same-release"))

        plugin_wrong_provider_class = _plugin_local_request(route_kind="authority_local_provider")[
            "route"
        ]
        plugin_wrong_provider_class["provider_class"] = "cloud_api"  # type: ignore[index]
        invalid_routes.append((plugin_wrong_provider_class, "local_runtime"))

        core_wrong_provider_class = _host_local_authority_query_request()["route"]
        core_wrong_provider_class["provider_class"] = "cloud_api"  # type: ignore[index]
        invalid_routes.append((core_wrong_provider_class, "local_runtime"))

        for invalid_route, message in invalid_routes:
            invalid_route.pop("route_digest")  # type: ignore[union-attr]
            with (
                self.subTest(message=message),
                self.assertRaisesRegex(
                    RelevanceQueryContractValidationError,
                    message,
                ),
            ):
                relevance_query_route_digest(invalid_route)

    def test_brane_references_are_generic_bounded_identities_not_forced_uuids(self) -> None:
        request_payload = _authority_query_request()
        request_payload["focus"].update(  # type: ignore[union-attr]
            {
                "conversation_brane_id": "conversation:team/ostrava",
                "conversation_version_brane_id": "conversation:team/ostrava@v12",
            }
        )
        request_payload["query"]["items"][0].update(  # type: ignore[index]
            {
                "content_brane_id": "message:weather",
                "content_version_brane_id": "message:weather@v2",
            }
        )
        _bind_request_authority(request_payload)
        response_payload = _response()
        claim = response_payload["claims"][0]  # type: ignore[index]
        claim["target"].update(  # type: ignore[union-attr]
            {"brane_id": "crm:record/42", "version_brane_id": "crm:record/42@v9"}
        )
        claim["presentable_parent"].update(  # type: ignore[union-attr]
            {"brane_id": "crm:account/acme", "version_brane_id": "crm:account/acme@v3"}
        )
        claim["source_lineage"][0]["source"].update(  # type: ignore[index]
            {"brane_id": "crm:account/acme", "version_brane_id": "crm:account/acme@v3"}
        )

        request = RelevanceQueryRequest.from_payload(request_payload)
        response = RelevanceQueryResponse.from_payload(response_payload)
        validate_relevance_query_response_for_request(request, response)

    def test_authority_query_enforces_item_and_aggregate_text_bounds(self) -> None:
        invalid = _authority_query_request()
        template = invalid["query"]["items"][0]  # type: ignore[index]
        invalid["query"]["items"] = [  # type: ignore[index]
            {
                **template,
                "content_brane_id": _id(20 + index * 2),
                "content_version_brane_id": _id(21 + index * 2),
                "text": "x" * 32_768,
            }
            for index in range(3)
        ]
        with self.assertRaisesRegex(
            RelevanceQueryContractValidationError,
            "aggregate UTF-8 byte limit",
        ):
            RelevanceQueryRequest.from_payload(invalid)

    def test_complete_empty_response_is_only_a_request_bound_structural_report(self) -> None:
        request = RelevanceQueryRequest.from_payload(_authority_query_request())
        response = RelevanceQueryResponse.from_payload(_response(claims=[]))
        self.assertFalse(response.proves_no_match)
        self.assertTrue(response.reports_complete_current_zero_results_for(request))

        expired_payload = _authority_query_request()
        expired_payload["deadline_unix_ms"] = 1
        _bind_request_authority(expired_payload)
        expired_request = RelevanceQueryRequest.from_payload(expired_payload)
        self.assertTrue(response.reports_complete_current_zero_results_for(expired_request))
        self.assertFalse(response.proves_no_match)

        provider_selected_old_revision = _response(claims=[])
        provider_selected_old_revision["corpus_revision"] = 8
        provider_selected_old_revision["indexed_through_revision"] = 8
        stale_response = RelevanceQueryResponse.from_payload(provider_selected_old_revision)
        self.assertFalse(stale_response.proves_no_match)
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "corpus revision"):
            stale_response.reports_complete_current_zero_results_for(request)

        partial = _response(claims=[])
        partial.update(
            {
                "state": "degraded",
                "coverage": "partial",
                "freshness": "indeterminate",
            }
        )
        partial_response = RelevanceQueryResponse.from_payload(partial)
        self.assertFalse(partial_response.proves_no_match)
        self.assertFalse(partial_response.reports_complete_current_zero_results_for(request))

        lagging = _response(claims=[])
        lagging.update(
            {
                "state": "degraded",
                "coverage": "lagging",
                "freshness": "stale",
                "indexed_through_revision": 8,
            }
        )
        lagging_response = RelevanceQueryResponse.from_payload(lagging)
        self.assertFalse(lagging_response.proves_no_match)
        self.assertFalse(lagging_response.reports_complete_current_zero_results_for(request))

    def test_request_rejects_shape_route_and_source_drift(self) -> None:
        extra = _authority_query_request()
        extra["query"]["provider_override"] = "forbidden"  # type: ignore[index]
        with self.assertRaises(RelevanceQueryContractValidationError):
            RelevanceQueryRequest.from_payload(extra)

        oversized_version = _authority_query_request()
        oversized_version["route"]["source_plugin_version"] = "1.0." + (  # type: ignore[index]
            "7" * 65
        )
        with self.assertRaises(CapabilityContractInstanceValidationError):
            validate_capability_contract_instance(
                self.package.request_schema,
                oversized_version,
                budget=_BUDGET,
            )
        with self.assertRaisesRegex(
            RelevanceQueryContractValidationError,
            "source_plugin_version",
        ):
            RelevanceQueryRequest.from_payload(oversized_version)

        route_drift = _authority_query_request()
        route_drift["route"]["provider_manifest_digest"] = _sha("b")  # type: ignore[index]
        route_drift["route"]["source_manifest_digest"] = _sha("b")  # type: ignore[index]
        with self.assertRaisesRegex(
            RelevanceQueryContractValidationError,
            "route_digest",
        ):
            RelevanceQueryRequest.from_payload(route_drift)

        source_drift = _authority_query_request()
        source_drift["target_classes"][0]["source_plugin_id"] = "example.other"  # type: ignore[index]
        with self.assertRaisesRegex(
            RelevanceQueryContractValidationError,
            "route source plugin",
        ):
            RelevanceQueryRequest.from_payload(source_drift)

        authority_coordinate_drift = _route()
        authority_coordinate_drift["authority_id"] = _authority("ai.branespace.other", "supabase")
        authority_coordinate_drift.pop("route_digest")
        with self.assertRaisesRegex(
            RelevanceQueryContractValidationError,
            "source plugin and mode",
        ):
            relevance_query_route_digest(authority_coordinate_drift)

        mode_drift = _authority_query_request()
        mode_drift["route"]["query_mode"] = "host_vector"  # type: ignore[index]
        mode_drift["route"]["query_space"] = {  # type: ignore[index]
            "kind": "vector_space",
            "vector_space_digest": _sha("4"),
        }
        route_without_digest = {  # type: ignore[union-attr]
            key: nested
            for key, nested in mode_drift["route"].items()  # type: ignore[union-attr]
            if key != "route_digest"
        }
        mode_drift["route"]["route_digest"] = relevance_query_route_digest(  # type: ignore[index]
            route_without_digest
        )
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "mode"):
            RelevanceQueryRequest.from_payload(mode_drift)

        vector_space_drift = _host_vector_request()
        vector_space_drift["route"]["query_space"]["vector_space_digest"] = _sha(  # type: ignore[index]
            "5"
        )
        vector_space_route = {  # type: ignore[union-attr]
            key: nested
            for key, nested in vector_space_drift["route"].items()  # type: ignore[union-attr]
            if key != "route_digest"
        }
        vector_space_drift["route"]["route_digest"] = relevance_query_route_digest(  # type: ignore[index]
            vector_space_route
        )
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "input space"):
            RelevanceQueryRequest.from_payload(vector_space_drift)

        connected_host_route = _route()
        connected_host_route["route_kind"] = "host_local_projection"
        connected_host_route["authority_kind"] = "core_local"
        connected_host_route["settings"] = {"kind": "none"}
        connected_host_route["destination"] = {
            "destination_id": "ai.branespace.crm.simple.relevance",
            "egress_class": "local_process",
        }
        connected_host_route.pop("route_digest")
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "connection"):
            relevance_query_route_digest(connected_host_route)

        core_default_without_record = _host_local_vector_request()["route"]
        core_default_without_record["settings"] = {"kind": "default_without_record"}  # type: ignore[index]
        core_default_without_record.pop("route_digest")  # type: ignore[union-attr]
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "settings"):
            relevance_query_route_digest(core_default_without_record)

        remote_host_route = _host_local_vector_request()["route"]
        remote_host_route["destination"]["egress_class"] = "external_provider"  # type: ignore[index]
        remote_host_route.pop("route_digest")  # type: ignore[union-attr]
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "local_process"):
            relevance_query_route_digest(remote_host_route)

        unbound_authority_route = _route()
        unbound_authority_route["connection"] = {"kind": "none"}
        unbound_authority_route.pop("route_digest")
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "external"):
            relevance_query_route_digest(unbound_authority_route)

        external_local_egress = _route()
        external_local_egress["destination"]["egress_class"] = "local_process"  # type: ignore[index]
        external_local_egress.pop("route_digest")
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "local_process"):
            relevance_query_route_digest(external_local_egress)

        external_missing_runtime = _route()
        external_missing_runtime["source_runtime"] = {"kind": "none"}
        external_missing_runtime.pop("route_digest")
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "runtime artifact"):
            relevance_query_route_digest(external_missing_runtime)

        external_foreign_provider = _route()
        external_foreign_provider["provider_plugin_id"] = "ai.branespace.other"
        external_foreign_provider.pop("route_digest")
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "same-release"):
            relevance_query_route_digest(external_foreign_provider)

        core_authority_local_route = _route()
        core_authority_local_route["authority_kind"] = "core_local"
        core_authority_local_route.pop("route_digest")
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "host-local"):
            relevance_query_route_digest(core_authority_local_route)

        unconfigured_authority_route = _route()
        unconfigured_authority_route["settings"] = {"kind": "none"}
        unconfigured_authority_route.pop("route_digest")
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "settings revision"):
            relevance_query_route_digest(unconfigured_authority_route)

    def test_response_rejects_rank_basis_score_and_freshness_drift(self) -> None:
        rank_drift = _response()
        rank_drift["claims"][0]["rank"] = 2  # type: ignore[index]
        with self.assertRaisesRegex(
            RelevanceQueryContractValidationError,
            "contiguous provider-local rank",
        ):
            RelevanceQueryResponse.from_payload(rank_drift)

        basis_drift = _response()
        basis_drift["claims"][0]["basis"]["index_generation"] = 4  # type: ignore[index]
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "claim basis"):
            RelevanceQueryResponse.from_payload(basis_drift)

        score_drift = _response()
        score_drift["claims"][0]["score"]["ranking_space_digest"] = _sha("a")  # type: ignore[index]
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "ranking space"):
            RelevanceQueryResponse.from_payload(score_drift)

        freshness_drift = _response(claims=[])
        freshness_drift["indexed_through_revision"] = 8
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "complete coverage"):
            RelevanceQueryResponse.from_payload(freshness_drift)

        forged_parent = _response()
        forged_parent["claims"][0]["presentable_parent"]["brane_id"] = (  # type: ignore[index]
            "crm:unrelated/stable"
        )
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "source lineage"):
            RelevanceQueryResponse.from_payload(forged_parent)

        same_version_id_different_stable_branes = _response(
            claims=[
                _claim(rank=1, stable=8, version=9),
                _claim(rank=2, stable=12, version=9),
            ]
        )
        self.assertEqual(
            len(
                RelevanceQueryResponse.from_payload(same_version_id_different_stable_branes).claims
            ),
            2,
        )

        exact_duplicate = _response(
            claims=[
                _claim(rank=1, stable=8, version=9),
                _claim(rank=2, stable=8, version=9),
            ]
        )
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "duplicate"):
            RelevanceQueryResponse.from_payload(exact_duplicate)

    def test_unavailable_is_not_an_empty_success_and_cannot_carry_claims(self) -> None:
        unavailable = _response()
        unavailable.update(
            {
                "state": "unavailable",
                "coverage": "partial",
                "freshness": "indeterminate",
            }
        )
        with self.assertRaisesRegex(
            RelevanceQueryContractValidationError,
            "cannot contain claims",
        ):
            RelevanceQueryResponse.from_payload(unavailable)

        unavailable["claims"] = []
        self.assertFalse(RelevanceQueryResponse.from_payload(unavailable).proves_no_match)

    def test_exchange_rejects_provider_target_facet_and_result_bound_drift(self) -> None:
        request = RelevanceQueryRequest.from_payload(_authority_query_request(max_results=1))

        provider_drift = _response()
        provider_drift["provider_trace"]["provider_id"] = "ai.branespace.other"  # type: ignore[index]
        provider_drift["claims"][0]["basis"]["provider_id"] = "ai.branespace.other"  # type: ignore[index]
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "sealed route"):
            validate_relevance_query_response_for_request(
                request,
                RelevanceQueryResponse.from_payload(provider_drift),
            )

        ranking_drift = _response()
        ranking_drift["provider_trace"]["index_generation"] = 4  # type: ignore[index]
        ranking_drift["claims"][0]["basis"]["index_generation"] = 4  # type: ignore[index]
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "ranking trace"):
            validate_relevance_query_response_for_request(
                request,
                RelevanceQueryResponse.from_payload(ranking_drift),
            )

        target_drift = _response()
        target_drift["claims"][0]["target"]["authority_id"] = _authority(  # type: ignore[index]
            "ai.branespace.other", "local"
        )
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "foreign target"):
            validate_relevance_query_response_for_request(
                request,
                RelevanceQueryResponse.from_payload(target_drift),
            )

        lineage_drift = _response()
        lineage_drift["claims"][0]["presentable_parent"]["authority_id"] = _authority(  # type: ignore[index]
            "ai.branespace.other", "local"
        )
        lineage_drift["claims"][0]["source_lineage"][0]["source"][  # type: ignore[index]
            "authority_id"
        ] = _authority("ai.branespace.other", "local")
        with self.assertRaisesRegex(
            RelevanceQueryContractValidationError,
            "foreign source-lineage",
        ):
            validate_relevance_query_response_for_request(
                request,
                RelevanceQueryResponse.from_payload(lineage_drift),
            )

        facet_drift = _response()
        facet_drift["claims"][0]["facet"]["facet_id"] = "crm.record.other.v1"  # type: ignore[index]
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "ineligible"):
            validate_relevance_query_response_for_request(
                request,
                RelevanceQueryResponse.from_payload(facet_drift),
            )

        too_many = _response(
            claims=[
                _claim(rank=1, stable=8, version=9),
                _claim(rank=2, stable=12, version=13),
            ]
        )
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "result bound"):
            validate_relevance_query_response_for_request(
                request,
                RelevanceQueryResponse.from_payload(too_many),
            )


if __name__ == "__main__":
    unittest.main()
