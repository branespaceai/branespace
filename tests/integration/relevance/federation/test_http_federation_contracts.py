from __future__ import annotations

import copy
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

from branespace.app.server.features.relevance_federation.composition import (
    AppRelevanceFederationEndpoint,
)
from branespace.app.services.relevance.maintenance.authorization_ceremony import (
    RelevanceMaintenanceAuthorizationInspection,
    RelevanceMaintenanceAuthorizationRouteInspection,
    RelevanceMaintenanceAuthorizationState,
)
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceEmbeddingPermission,
)
from branespace.kernel.domain.models.model_embedding_authority import ModelEmbeddingAuthorityScope
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.surfaces.http.features.relevance.relevance_federation.contracts import (
    RelevanceFederationEndpointProjection,
)
from tests.integration.relevance.federation.test_http import (
    AUTHORIZATION,
    FOCUS_SESSION_ID,
    MAINTENANCE_AUTHORIZATIONS_PATH,
    PATH,
    _Endpoint,
    _maintenance_authorization_projection,
    _MaintenanceAuthorizationEndpoint,
    _projection,
    _route_app,
)
from tests.support.http.local_server import LocalHttpTestCase

EMBEDDING_GRANT_PATH = "/api/v1/relevance-federations/embedding-authorizations/grant"
BINDING = "sha256:" + "b" * 64


class RelevanceEmbeddingAuthorizationHttpTests(LocalHttpTestCase):
    def setUp(self) -> None:
        self.scope = ModelEmbeddingAuthorityScope.from_parts(
            provider_id="example.embedding",
            provider_plugin_id="example.models",
            provider_class="local_runtime",
            model_id="local-model",
            vector_space_digest="sha256:" + "a" * 64,
            data_egress_class="local_process",
            connection_type_id=None,
        )
        inspection = RelevanceMaintenanceAuthorizationInspection(
            routes=(
                RelevanceMaintenanceAuthorizationRouteInspection(
                    source_plugin_id="example.records",
                    state=RelevanceMaintenanceAuthorizationState.UNAVAILABLE,
                    reason_code="relevance.maintenance.embedding_permission_needed",
                    embedding_permission=RelevanceEmbeddingPermission(
                        "example.vector", self.scope, BINDING
                    ),
                ),
            )
        )
        self.ceremony = SimpleNamespace(
            inspect=MagicMock(return_value=inspection),
            grant_embedding=MagicMock(return_value=inspection),
        )
        self.http = self.client(
            _route_app(
                AppRelevanceFederationEndpoint(
                    query_service=None,
                    maintenance_authorization_ceremony=self.ceremony,
                )
            )
        )
        self.request = {
            "source_plugin_id": "example.records",
            "authority_scope_digest": self.scope.digest,
            "embedding_binding_digest": BINDING,
            "authorize_exact_scope": True,
        }

    def test_grant_requires_trusted_authority_exact_confirmation_and_closed_body(self) -> None:
        self.assertEqual(self.http.post(EMBEDDING_GRANT_PATH, json=self.request).status_code, 401)
        for invalid in (
            {**self.request, "authorize_exact_scope": False},
            {**self.request, "authorize_exact_scope": 1},
            {**self.request, "caller_plugin_id": "forged.caller"},
            {k: v for k, v in self.request.items() if k != "embedding_binding_digest"},
        ):
            with self.subTest(invalid=invalid):
                self.assertEqual(
                    self.http.post(
                        EMBEDDING_GRANT_PATH, headers=AUTHORIZATION, json=invalid
                    ).status_code,
                    422,
                )
        self.ceremony.grant_embedding.assert_not_called()
        response = self.http.post(EMBEDDING_GRANT_PATH, headers=AUTHORIZATION, json=self.request)
        self.assertEqual(response.status_code, 200, response.text)
        self.ceremony.grant_embedding.assert_called_once_with(**self.request)


class HttpRelevanceMaintenanceAuthorizationTests(LocalHttpTestCase):
    def test_scoped_inspection_rejects_ambiguous_queries_before_calling_owner(self) -> None:
        endpoint = _MaintenanceAuthorizationEndpoint(_maintenance_authorization_projection())
        client = self.client(_route_app(endpoint))
        source = "ai.branespace.crm.simple"
        response = client.get(
            MAINTENANCE_AUTHORIZATIONS_PATH,
            headers=AUTHORIZATION,
            params={"source_plugin_id": source},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            endpoint.calls,
            [("inspect", {"caller_coordinate": "local-node:test", "source_plugin_id": source})],
        )
        for query in (
            [("source_plugin_id", source), ("source_plugin_id", source)],
            {"source_plugin_id": "INVALID"},
            {"source_plugin_id": ""},
            {"source_plugin_id": "example." + "a" * 256},
            {"source_plugin_id": source, "unexpected": "value"},
        ):
            with self.subTest(query=query):
                response = client.get(
                    MAINTENANCE_AUTHORIZATIONS_PATH, headers=AUTHORIZATION, params=query
                )
                self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(len(endpoint.calls), 1)


class HttpRelevanceFederationIntegrityTests(LocalHttpTestCase):
    def setUp(self) -> None:
        self.source = _projection()
        self.endpoint = _Endpoint(self.source)
        self.http = self.client(_route_app(self.endpoint))

    def test_surface_returns_immutable_messages_without_version_lineage(self) -> None:
        response = self._response_for(self._immutable_message_payload())
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()["results"][0]
        self.assertEqual(result["target"]["brane_type_id"], "core.message")
        self.assertEqual(result["source_lineage"], [])
        self.assertEqual(result["contributions"][0]["source_lineage"], [])

    def _immutable_message_payload(self) -> dict[str, object]:
        payload = self._payload()
        result = payload["results"][0]
        for item in (result, *result["contributions"]):
            target = item["target"]
            target["brane_type_id"] = target["version_brane_type_id"] = "core.message"
            target["version_brane_id"] = target["brane_id"]
            item["presentable_parent"] = copy.deepcopy(target)
            item["source_lineage"] = []
        return payload

    def test_surface_reconciles_contributions_with_route_claim_counts(self) -> None:
        zero_claims = self._payload()
        zero_claims["routes"]["participating"][0]["claim_count"] = 0
        self.assertEqual(self._response_for(zero_claims).status_code, 503)

        duplicate_route = self._payload()
        duplicate_route["results"][0]["contributions"].append(
            copy.deepcopy(duplicate_route["results"][0]["contributions"][0])
        )
        self.assertEqual(self._response_for(duplicate_route).status_code, 503)

        nonqueryable = self._payload()
        nonqueryable_route = nonqueryable["routes"]["participating"][0]
        nonqueryable_route.update(
            {
                "state": "indexing",
                "coverage": "partial",
                "freshness": "indeterminate",
                "claim_count": 0,
            }
        )
        nonqueryable["routes"]["incomplete"] = [copy.deepcopy(nonqueryable_route)]
        nonqueryable["results"][0]["contributions"][0]["basis"].update(
            {"coverage": "partial", "freshness": "indeterminate"}
        )
        nonqueryable["state"] = "partial"
        self.assertEqual(self._response_for(nonqueryable).status_code, 503)

        rank_beyond_claims = self._payload()
        rank_beyond_claims["results"][0]["contributions"][0]["provider_rank"] = 2
        self.assertEqual(self._response_for(rank_beyond_claims).status_code, 503)

    def _payload(self) -> dict[str, object]:
        return to_json_compatible(self.source.payload)

    def _response_for(self, payload: dict[str, object]):
        self.endpoint._projection = RelevanceFederationEndpointProjection(payload=payload)
        previous = len(self.endpoint.calls)
        response = self.http.post(
            PATH,
            headers=AUTHORIZATION,
            json={"focus_session_id": FOCUS_SESSION_ID, "max_results": 4},
        )
        self.assertEqual(len(self.endpoint.calls), previous + 1)
        return response


if __name__ == "__main__":
    unittest.main()
