from __future__ import annotations

import unittest
from dataclasses import replace

from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_DOCUMENT_PURPOSE
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionFacetDeclaration,
    RelevanceHostProjectionFacetSet,
)
from branespace.kernel.domain.relevance.host_projection_maintenance_authority import (
    RELEVANCE_HOST_PROJECTION_MAINTENANCE_CALLER_PLUGIN_ID,
    RELEVANCE_HOST_PROJECTION_MAINTENANCE_PERMISSION_NAME,
    RelevanceHostProjectionMaintenanceAuthorityScope,
)


def _digest(character: str) -> str:
    return "sha256:" + (character * 64)


def _scope() -> RelevanceHostProjectionMaintenanceAuthorityScope:
    return RelevanceHostProjectionMaintenanceAuthorityScope(
        operation_route_digest=_digest("1"),
        source_authority_id="kernel.domain_records/core_local",
        source_corpus_id="kernel.domain_records",
        authority_binding_digest=_digest("2"),
        privacy_scope_digest=_digest("3"),
        tenant_scope_digest=_digest("4"),
        source_plugin_id="ai.example.crm",
        source_plugin_version="1.2.3",
        source_manifest_digest=_digest("5"),
        source_runtime_artifact_revision=None,
        facet_set=RelevanceHostProjectionFacetSet.from_declarations(
            source_plugin_id="ai.example.crm",
            declarations=(
                RelevanceHostProjectionFacetDeclaration(
                    facet_id="crm.contact.summary",
                    facet_declaration_digest=_digest("6"),
                ),
            ),
        ),
        provider_id="relevance.local_vector",
        provider_plugin_id="ai.branespace.relevance.local_vector",
        provider_plugin_version="1.0.0",
        provider_manifest_digest=_digest("7"),
        provider_runtime_artifact_revision=_digest("8"),
        provider_runtime_artifact_digest=_digest("9"),
        route_destination_id="local.vector.index",
        route_data_egress_class="local_process",
        embedding_target_digest=_digest("a"),
        embedding_binding_digest=_digest("b"),
        embedding_provider_id="models.ollama.embed",
        embedding_provider_plugin_id="ai.branespace.models.ollama",
        embedding_model_id="qwen3-embedding:0.6b",
        embedding_vector_space_digest=_digest("c"),
        embedding_provider_artifact_digest=_digest("d"),
        embedding_data_egress_class="local_process",
    )


class RelevanceHostProjectionMaintenanceAuthorityScopeTests(unittest.TestCase):
    def test_scope_is_exact_content_free_and_uses_a_distinct_grant(self) -> None:
        scope = _scope()

        self.assertEqual(scope.payload["embedding"]["purpose"], MODEL_EMBED_DOCUMENT_PURPOSE)
        self.assertEqual(
            scope.payload["embedding"]["recipient"]["provider_id"],
            "models.ollama.embed",
        )
        self.assertEqual(
            scope.grant.caller_plugin_id, RELEVANCE_HOST_PROJECTION_MAINTENANCE_CALLER_PLUGIN_ID
        )
        self.assertEqual(
            scope.grant.capability_name,
            RELEVANCE_HOST_PROJECTION_MAINTENANCE_PERMISSION_NAME,
        )
        self.assertEqual(scope.grant.risk_class, RiskClass.HIGH)
        self.assertNotEqual(scope.grant.capability_name, "model.embed")
        self.assertNotEqual(scope.grant.capability_name, "relevance.query")
        serialized = repr(dict(scope.payload)).lower()
        for forbidden in (
            "content",
            "embedding_values",
            "vector_values",
            "credential",
            "secret",
            "token",
        ):
            self.assertNotIn(forbidden, serialized)

    def test_every_requested_authority_coordinate_changes_the_scope(self) -> None:
        scope = _scope()
        variants = (
            replace(scope, source_corpus_id="other.corpus"),
            replace(scope, privacy_scope_digest=_digest("e")),
            replace(scope, tenant_scope_digest=_digest("f")),
            replace(scope, operation_route_digest=_digest("e")),
            replace(scope, provider_runtime_artifact_digest=_digest("e")),
            replace(scope, embedding_target_digest=_digest("e")),
            replace(scope, embedding_binding_digest=_digest("e")),
            replace(scope, embedding_data_egress_class="external_provider"),
        )

        self.assertTrue(all(variant.digest != scope.digest for variant in variants))

    def test_persisted_scope_round_trips_only_through_the_exact_schema(self) -> None:
        scope = _scope()

        self.assertEqual(
            RelevanceHostProjectionMaintenanceAuthorityScope.from_payload(scope.payload),
            scope,
        )
        malformed = dict(scope.payload)
        malformed["unexpected"] = "widened"
        with self.assertRaisesRegex(ValueError, "scope is invalid"):
            RelevanceHostProjectionMaintenanceAuthorityScope.from_payload(malformed)


if __name__ == "__main__":
    unittest.main()
