from __future__ import annotations

import unittest
from dataclasses import replace

from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionBaseGeneration,
    RelevanceHostProjectionCheckpoint,
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionFacetDeclaration,
    RelevanceHostProjectionFacetSet,
    RelevanceHostProjectionGeneration,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionJobMetadata,
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionOperationKind,
    RelevanceHostProjectionPromotionMetadata,
    RelevanceHostProjectionRankingDescriptor,
    RelevanceHostProjectionReadinessState,
    RelevanceHostProjectionValidationError,
    derive_relevance_host_projection_maintenance_route_digest,
)
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)

JOB_ID = "00000000-0000-4000-8000-000000000161"
OPERATION_ROUTE_DIGEST = "sha256:" + ("1" * 64)
RUNTIME_DIGEST = "sha256:" + ("2" * 64)
PRIVACY_DIGEST = "sha256:" + ("3" * 64)
TENANT_DIGEST = "sha256:" + ("4" * 64)
SCOPE_DIGEST = "sha256:" + ("5" * 64)
RECEIPT_DIGEST = "sha256:" + ("6" * 64)
NOW = "2026-09-04T12:00:00.000Z"


def _digest(character: str) -> str:
    return "sha256:" + (character * 64)


def _facet_set(*, reverse: bool = False) -> RelevanceHostProjectionFacetSet:
    declarations = [
        RelevanceHostProjectionFacetDeclaration("crm.name", _digest("7")),
        RelevanceHostProjectionFacetDeclaration("crm.summary", _digest("8")),
    ]
    if reverse:
        declarations.reverse()
    return RelevanceHostProjectionFacetSet.from_declarations(
        source_plugin_id="crm.records",
        declarations=declarations,
    )


def _descriptor(number: int = 1) -> RelevanceHostProjectionRankingDescriptor:
    return RelevanceHostProjectionRankingDescriptor(
        algorithm_id="relevance.local.exact_f32",
        algorithm_digest=_digest("9"),
        index_kind_id="relevance.index.exact_f32",
        index_kind_digest=_digest("a"),
        index_generation=number,
        ranking_space_id="relevance.space.crm",
        ranking_space_digest=_digest("b"),
        projection_space_kind="vector",
        vector_space_digest=_digest("c"),
        metric="cosine",
        normalization="unit_l2",
        dimensions=1536,
        exact_rerank_id="relevance.rerank.cosine_f32",
        exact_rerank_version=1,
        rerank_rule_digest=_digest("d"),
    )


def _maintenance_route(
    *,
    source_corpus_id: str = "kernel.domain_records",
    tenant_scope_digest: str = TENANT_DIGEST,
    maintenance_authority_scope_digest: str = SCOPE_DIGEST,
) -> str:
    return derive_relevance_host_projection_maintenance_route_digest(
        operation_route_digest=OPERATION_ROUTE_DIGEST,
        source_authority_id="kernel.domain_records/core_local",
        source_corpus_id=source_corpus_id,
        privacy_scope_digest=PRIVACY_DIGEST,
        tenant_scope_digest=tenant_scope_digest,
        source_plugin_id="crm.records",
        facet_set=_facet_set(),
        provider_id="relevance.local_vector",
        provider_plugin_id="relevance.provider",
        provider_runtime_artifact_digest=RUNTIME_DIGEST,
        maintenance_authority_scope_digest=maintenance_authority_scope_digest,
    )


def _metadata(
    number: int = 1,
    *,
    base: RelevanceHostProjectionBaseGeneration | None = None,
) -> RelevanceHostProjectionJobMetadata:
    descriptor = _descriptor(number)
    generation = RelevanceHostProjectionGeneration(
        generation=number,
        maintenance_route_digest=_maintenance_route(),
        projection_space_digest=descriptor.projection_space_digest,
        base_generation_digest=None if base is None else base.digest,
    )
    return RelevanceHostProjectionJobMetadata.from_parts(
        operation_route_digest=OPERATION_ROUTE_DIGEST,
        source_authority_id="kernel.domain_records/core_local",
        source_corpus_id="kernel.domain_records",
        privacy_scope_digest=PRIVACY_DIGEST,
        tenant_scope_digest=TENANT_DIGEST,
        source_plugin_id="crm.records",
        facet_set=_facet_set(),
        provider_id="relevance.local_vector",
        provider_plugin_id="relevance.provider",
        provider_runtime_artifact_digest=RUNTIME_DIGEST,
        embedding_target_digest=_digest("e"),
        embedding_binding_digest=_digest("f"),
        target_generation=generation,
        base_generation=base,
        ranking_descriptor=descriptor,
        maintenance_authority_scope_digest=SCOPE_DIGEST,
    )


def _authorization(
    number: int = 1,
    *,
    base: RelevanceHostProjectionBaseGeneration | None = None,
) -> RelevanceHostProjectionJobAuthorization:
    return RelevanceHostProjectionJobAuthorization.from_metadata(
        job_id=JOB_ID,
        metadata=_metadata(number, base=base),
    )


class RelevanceHostProjectionJobDomainTests(unittest.TestCase):
    def test_full_facet_set_is_canonical_and_rejects_duplicate_ids(self) -> None:
        self.assertEqual(_facet_set(), _facet_set(reverse=True))
        self.assertEqual(
            [item.facet_id for item in _facet_set().declarations],
            ["crm.name", "crm.summary"],
        )
        duplicate = RelevanceHostProjectionFacetDeclaration("crm.name", _digest("e"))
        with self.assertRaisesRegex(RelevanceHostProjectionValidationError, "repeat"):
            RelevanceHostProjectionFacetSet.from_declarations(
                source_plugin_id="crm.records",
                declarations=[_facet_set().declarations[0], duplicate],
            )

    def test_maintenance_route_binds_concrete_corpus_and_tenant(self) -> None:
        route = _maintenance_route()
        self.assertNotEqual(route, OPERATION_ROUTE_DIGEST)
        self.assertNotEqual(route, _maintenance_route(source_corpus_id="other.corpus"))
        self.assertNotEqual(
            route,
            _maintenance_route(tenant_scope_digest=_digest("f")),
        )
        self.assertEqual(
            route,
            _maintenance_route(
                maintenance_authority_scope_digest=_digest("e"),
            ),
        )

    def test_descriptor_is_provider_neutral_but_vector_facts_are_closed(self) -> None:
        vector = _descriptor()
        self.assertEqual(vector.metric, "cosine")
        with self.assertRaisesRegex(
            RelevanceHostProjectionValidationError,
            "vector projection space facts",
        ):
            replace(vector, dimensions=None)
        private = RelevanceHostProjectionRankingDescriptor(
            algorithm_id="relevance.bm25",
            algorithm_digest=_digest("1"),
            index_kind_id="relevance.index.inverted",
            index_kind_digest=_digest("2"),
            index_generation=1,
            ranking_space_id="relevance.space.lexical",
            ranking_space_digest=_digest("3"),
            projection_space_kind="provider_private",
            vector_space_digest=None,
            metric=None,
            normalization=None,
            dimensions=None,
            exact_rerank_id="relevance.rerank.none",
            exact_rerank_version=1,
            rerank_rule_digest=_digest("4"),
        )
        self.assertIsNone(private.vector_space_digest)

    def test_job_authorization_is_exact_content_free_and_round_trips(self) -> None:
        metadata = _metadata()
        authorization = _authorization()
        self.assertEqual(metadata.payload["job_type"], RELEVANCE_HOST_PROJECTION_JOB_TYPE)
        self.assertEqual(authorization.payload["job_metadata_digest"], metadata.digest)
        self.assertEqual(
            authorization.payload["embedding_target_digest"],
            metadata.payload["embedding_target_digest"],
        )
        self.assertEqual(
            authorization.payload["embedding_binding_digest"],
            metadata.payload["embedding_binding_digest"],
        )
        self.assertEqual(authorization.facet_set, _facet_set())
        self.assertFalse(metadata.payload["payload_persisted"])
        self.assertFalse(metadata.payload["response_data_persisted"])
        serialized = repr(dict(authorization.payload)).lower()
        for forbidden in ("document_text", "embedding_values", "credential", "secret"):
            self.assertNotIn(forbidden, serialized)
        self.assertEqual(
            RelevanceHostProjectionJobAuthorization.from_payload(authorization.payload),
            authorization,
        )
        drifted = dict(metadata.payload)
        drifted["tenant_scope_digest"] = _digest("f")
        with self.assertRaisesRegex(
            RelevanceHostProjectionValidationError,
            "maintenance route digest",
        ):
            RelevanceHostProjectionJobMetadata.from_payload(drifted)
        missing_embedding_fence = dict(metadata.payload)
        del missing_embedding_fence["embedding_target_digest"]
        with self.assertRaisesRegex(
            RelevanceHostProjectionValidationError,
            "fields are not exact",
        ):
            RelevanceHostProjectionJobMetadata.from_payload(missing_embedding_fence)

    def test_base_must_match_earlier_compatible_generation(self) -> None:
        descriptor = _descriptor()
        base = RelevanceHostProjectionBaseGeneration(
            job_id=JOB_ID,
            generation=1,
            maintenance_route_digest=_maintenance_route(),
            projection_space_digest=descriptor.projection_space_digest,
            target_generation_digest=_digest("5"),
            ranking_descriptor_digest=descriptor.digest,
            checkpoint_digest=_digest("6"),
            indexed_through_revision=12,
            provider_receipt_digest=_digest("7"),
        )
        self.assertEqual(_metadata(2, base=base).base_generation, base)
        historical_route = replace(base, maintenance_route_digest=_digest("e"))
        self.assertEqual(
            _metadata(2, base=historical_route).base_generation,
            historical_route,
        )
        with self.assertRaisesRegex(
            RelevanceHostProjectionValidationError,
            "earlier promoted generation",
        ):
            _metadata(2, base=replace(base, projection_space_digest=_digest("e")))
        with self.assertRaisesRegex(
            RelevanceHostProjectionValidationError,
            "earlier promoted generation",
        ):
            _metadata(1, base=base)

    def test_promotion_requires_a_settled_finalize_checkpoint(self) -> None:
        authorization = _authorization()
        checkpoint = RelevanceHostProjectionCheckpoint(
            revision=1,
            target_revision=0,
            target_corpus_revision=8,
            indexed_through_revision=8,
            coverage=RelevanceHostProjectionCoverageState.COMPLETE,
            settled_operation_id="00000000-0000-4000-8000-000000000162",
            settled_operation_kind=RelevanceHostProjectionOperationKind.FINALIZE,
            settled_batch_digest=None,
            provider_receipt_digest=RECEIPT_DIGEST,
        )
        promotion = RelevanceHostProjectionPromotionMetadata(
            target_generation_digest=authorization.target_generation.digest,
            ranking_descriptor_digest=authorization.ranking_descriptor.digest,
            checkpoint_digest=checkpoint.digest,
            corpus_revision=8,
            reserved_at=NOW,
            promoted_at=NOW,
        )
        record = RelevanceHostProjectionCoordinationRecord(
            authorization=authorization,
            authorization_digest=authorization.digest,
            lifecycle_state=RelevanceHostProjectionLifecycleState.PROMOTED,
            readiness_state=RelevanceHostProjectionReadinessState.READY,
            acquisition_generation=1,
            checkpoint=checkpoint,
            inflight_operation=None,
            promotion=promotion,
            created_at=NOW,
            updated_at=NOW,
            last_acquired_at=NOW,
            invalidated_at=None,
        )
        self.assertEqual(
            record.as_promoted_base_generation().checkpoint_digest,
            checkpoint.digest,
        )


if __name__ == "__main__":
    unittest.main()
