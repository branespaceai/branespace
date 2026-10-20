from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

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
    RelevanceSettingsReview,
)
from branespace.kernel.domain.models.model_embedding_authority import ModelEmbeddingAuthorityScope
from tests.integration.relevance.federation.test_http import AUTHORIZATION, _route_app

PATH = "/api/v1/relevance-federations/embedding-authorizations/grant"
INSPECT = "/api/v1/relevance-federations/maintenance-authorizations"
BINDING = "sha256:" + "b" * 64


class RelevanceEmbeddingAuthorizationHttpTests(unittest.TestCase):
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
        self.client = TestClient(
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

    def test_inspection_presents_exact_content_free_model_prerequisite(self) -> None:
        response = self.client.get(INSPECT, headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        permission = response.json()["routes"][0]["embedding_permission"]
        self.assertEqual(
            permission,
            {
                "includes_images": False,
                "caller_plugin_id": "example.vector",
                "provider_id": "example.embedding",
                "model_id": "local-model",
                "data_egress_class": "local_process",
                "authority_scope_digest": self.scope.digest,
                "binding_digest": BINDING,
            },
        )
        self.ceremony.grant_embedding.assert_not_called()

    def test_inspection_presents_only_release_coordinates_for_settings_review(self) -> None:
        self.ceremony.inspect.return_value = RelevanceMaintenanceAuthorizationInspection(
            routes=(
                RelevanceMaintenanceAuthorizationRouteInspection(
                    source_plugin_id="example.records",
                    state=RelevanceMaintenanceAuthorizationState.UNAVAILABLE,
                    reason_code="relevance.maintenance.settings_release_stale",
                    settings_review=RelevanceSettingsReview("example.vector", "1.0.0", "1.1.0"),
                ),
            )
        )
        response = self.client.get(INSPECT, headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json()["routes"],
            [
                {
                    "source_plugin_id": "example.records",
                    "state": "unavailable",
                    "reason_code": "relevance.maintenance.settings_release_stale",
                    "settings_review": {
                        "plugin_id": "example.vector",
                        "saved_version": "1.0.0",
                        "current_version": "1.1.0",
                    },
                }
            ],
        )
        self.ceremony.grant_embedding.assert_not_called()

    def test_grant_requires_trusted_authority_exact_confirmation_and_closed_body(self) -> None:
        self.assertEqual(self.client.post(PATH, json=self.request).status_code, 401)
        for invalid in (
            {**self.request, "authorize_exact_scope": False},
            {**self.request, "authorize_exact_scope": 1},
            {**self.request, "caller_plugin_id": "forged.caller"},
            {k: v for k, v in self.request.items() if k != "embedding_binding_digest"},
        ):
            with self.subTest(invalid=invalid):
                self.assertEqual(
                    self.client.post(PATH, headers=AUTHORIZATION, json=invalid).status_code, 422
                )
        self.ceremony.grant_embedding.assert_not_called()
        response = self.client.post(PATH, headers=AUTHORIZATION, json=self.request)
        self.assertEqual(response.status_code, 200, response.text)
        self.ceremony.grant_embedding.assert_called_once_with(**self.request)


if __name__ == "__main__":
    unittest.main()
