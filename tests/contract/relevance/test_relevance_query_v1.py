from __future__ import annotations

import importlib
import unittest

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractInstanceValidationError,
)
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from branespace.plugin_api.contracts.relevance.query_v1 import (
    RELEVANCE_FEDERATION_PROJECTION_SCHEMA_ID,
    RELEVANCE_QUERY_AUTHORITY_KINDS,
    RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
    RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID,
    RELEVANCE_QUERY_DISCLOSURE_CLASSES,
    RELEVANCE_QUERY_EGRESS_CLASSES,
    RelevanceQueryContractValidationError,
    RelevanceQueryRequest,
    RelevanceQueryResponse,
    relevance_query_route_digest,
    validate_relevance_query_response_for_request,
)

from ._query_v1_test_support import (
    _BUDGET,
    _EXACT_FACADE_EXPORTS,
    _PLUGIN_ROOT,
    _authority,
    _authority_query_request,
    _bind_request_authority,
    _claim,
    _host_local_authority_query_request,
    _host_local_vector_request,
    _host_vector_request,
    _plugin_local_request,
    _response,
    _route,
    _sha,
)


def _refresh_route_digest(request: dict[str, object]) -> None:
    # Preserve the deliberately stale authority scope and operation seal.
    route = request["route"]
    assert isinstance(route, dict)
    route["route_digest"] = relevance_query_route_digest(
        {key: value for key, value in route.items() if key != "route_digest"}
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

    def _assert_invalid_route(self, route: object, message: str) -> None:
        assert isinstance(route, dict)
        route.pop("route_digest")
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, message):
            relevance_query_route_digest(route)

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

        def plugin_route(**changes: object) -> dict[str, object]:
            route = _plugin_local_request(route_kind="authority_local_provider")["route"]
            assert isinstance(route, dict)
            route.update(changes)
            return route

        remote = plugin_route()
        remote["destination"]["egress_class"] = "user_owned_remote"  # type: ignore[index]
        core = _host_local_authority_query_request()["route"]
        core["provider_class"] = "cloud_api"  # type: ignore[index]
        for route, message in (
            (plugin_route(connection={"kind": "bound", "binding_digest": _sha("c")}), "connection"),
            (remote, "local_process"),
            (plugin_route(settings={"kind": "none"}), "settings"),
            (plugin_route(source_runtime={"kind": "none"}), "runtime artifact"),
            (plugin_route(provider_plugin_id="ai.branespace.other"), "same-release"),
            (plugin_route(provider_class="cloud_api"), "local_runtime"),
            (core, "local_runtime"),
        ):
            with self.subTest(message=message):
                self._assert_invalid_route(route, message)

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
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "fields"):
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
        self._assert_invalid_route(authority_coordinate_drift, "source plugin and mode")

        mode_drift = _authority_query_request()
        mode_drift["route"]["query_mode"] = "host_vector"  # type: ignore[index]
        mode_drift["route"]["query_space"] = {  # type: ignore[index]
            "kind": "vector_space",
            "vector_space_digest": _sha("4"),
        }
        _refresh_route_digest(mode_drift)
        with self.assertRaisesRegex(RelevanceQueryContractValidationError, "mode"):
            RelevanceQueryRequest.from_payload(mode_drift)

        vector_space_drift = _host_vector_request()
        vector_space_drift["route"]["query_space"]["vector_space_digest"] = _sha(  # type: ignore[index]
            "5"
        )
        _refresh_route_digest(vector_space_drift)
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
        self._assert_invalid_route(connected_host_route, "connection")

        core_default_without_record = _host_local_vector_request()["route"]
        core_default_without_record["settings"] = {"kind": "default_without_record"}  # type: ignore[index]
        self._assert_invalid_route(core_default_without_record, "settings")

        remote_host_route = _host_local_vector_request()["route"]
        remote_host_route["destination"]["egress_class"] = "external_provider"  # type: ignore[index]
        self._assert_invalid_route(remote_host_route, "local_process")

        unbound_authority_route = _route()
        unbound_authority_route["connection"] = {"kind": "none"}
        self._assert_invalid_route(unbound_authority_route, "external")

        external_local_egress = _route()
        external_local_egress["destination"]["egress_class"] = "local_process"  # type: ignore[index]
        self._assert_invalid_route(external_local_egress, "local_process")

        external_missing_runtime = _route()
        external_missing_runtime["source_runtime"] = {"kind": "none"}
        self._assert_invalid_route(external_missing_runtime, "runtime artifact")

        external_foreign_provider = _route()
        external_foreign_provider["provider_plugin_id"] = "ai.branespace.other"
        self._assert_invalid_route(external_foreign_provider, "same-release")

        core_authority_local_route = _route()
        core_authority_local_route["authority_kind"] = "core_local"
        self._assert_invalid_route(core_authority_local_route, "host-local")

        unconfigured_authority_route = _route()
        unconfigured_authority_route["settings"] = {"kind": "none"}
        self._assert_invalid_route(unconfigured_authority_route, "settings revision")

    def test_exchange_rejects_provider_target_facet_and_result_bound_drift(self) -> None:
        request = RelevanceQueryRequest.from_payload(_authority_query_request(max_results=1))

        def assert_rejected(payload: dict[str, object], message: str) -> None:
            with self.assertRaisesRegex(RelevanceQueryContractValidationError, message):
                validate_relevance_query_response_for_request(
                    request, RelevanceQueryResponse.from_payload(payload)
                )

        provider_drift = _response()
        provider_drift["provider_trace"]["provider_id"] = "ai.branespace.other"  # type: ignore[index]
        provider_drift["claims"][0]["basis"]["provider_id"] = "ai.branespace.other"  # type: ignore[index]
        assert_rejected(provider_drift, "sealed route")

        ranking_drift = _response()
        ranking_drift["provider_trace"]["index_generation"] = 4  # type: ignore[index]
        ranking_drift["claims"][0]["basis"]["index_generation"] = 4  # type: ignore[index]
        assert_rejected(ranking_drift, "ranking trace")

        target_drift = _response()
        target_drift["claims"][0]["target"]["authority_id"] = _authority(  # type: ignore[index]
            "ai.branespace.other", "local"
        )
        assert_rejected(target_drift, "foreign target")

        lineage_drift = _response()
        lineage_drift["claims"][0]["presentable_parent"]["authority_id"] = _authority(  # type: ignore[index]
            "ai.branespace.other", "local"
        )
        lineage_drift["claims"][0]["source_lineage"][0]["source"][  # type: ignore[index]
            "authority_id"
        ] = _authority("ai.branespace.other", "local")
        assert_rejected(lineage_drift, "foreign source-lineage")

        facet_drift = _response()
        facet_drift["claims"][0]["facet"]["facet_id"] = "crm.record.other.v1"  # type: ignore[index]
        assert_rejected(facet_drift, "ineligible")

        too_many = _response(
            claims=[
                _claim(rank=1, stable=8, version=9),
                _claim(rank=2, stable=12, version=13),
            ]
        )
        assert_rejected(too_many, "result bound")


if __name__ == "__main__":
    unittest.main()
