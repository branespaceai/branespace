from __future__ import annotations

from contextlib import closing

from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionBaseGeneration,
    RelevanceHostProjectionFacetDeclaration,
    RelevanceHostProjectionFacetSet,
    RelevanceHostProjectionGeneration,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionJobMetadata,
    RelevanceHostProjectionRankingDescriptor,
    derive_relevance_host_projection_maintenance_route_digest,
)

NOW = "2026-09-04T12:00:00.000Z"
OPERATION_ROUTE_DIGEST = "sha256:" + ("1" * 64)


def digest(character: str) -> str:
    return "sha256:" + (character * 64)


def acquire_without_maintenance_grant_for_test(*, home, custody, record, now):
    """Preserve legacy maintenance-flow fixtures while authority has focused tests."""

    with closing(connect_existing_database(database_path(home))) as connection:
        runtime = SQLiteRuntimeStore(connection)
        if runtime.get_job(record.job_id).state is JobState.QUEUED:
            custody.transition_job(record.job_id, JobState.RUNNING)
        return SQLiteRelevanceHostProjectionCoordinationStore(connection).acquire(
            job_id=record.job_id,
            authorization_digest=record.authorization_digest,
            expected_lifecycle_state=record.lifecycle_state,
            expected_acquisition_generation=record.acquisition_generation,
            now=now,
        )


def metadata(
    generation: int,
    *,
    base: RelevanceHostProjectionBaseGeneration | None = None,
    privacy_character: str = "3",
    runtime_character: str = "2",
    source_plugin_id: str = "crm.records",
    provider_id: str = "relevance.local_vector",
    provider_plugin_id: str = "relevance.provider",
    maintenance_authority_scope_digest: str = digest("5"),
) -> RelevanceHostProjectionJobMetadata:
    privacy_scope_digest = digest(privacy_character)
    facets = RelevanceHostProjectionFacetSet.from_declarations(
        source_plugin_id=source_plugin_id,
        declarations=(
            RelevanceHostProjectionFacetDeclaration("crm.name", digest("7")),
            RelevanceHostProjectionFacetDeclaration("crm.summary", digest("8")),
        ),
    )
    descriptor = RelevanceHostProjectionRankingDescriptor(
        algorithm_id="relevance.local.exact_f32",
        algorithm_digest=digest("9"),
        index_kind_id="relevance.index.exact_f32",
        index_kind_digest=digest("a"),
        index_generation=generation,
        ranking_space_id="relevance.space.crm",
        ranking_space_digest=digest("b"),
        projection_space_kind="vector",
        vector_space_digest=digest("c"),
        metric="cosine",
        normalization="unit_l2",
        dimensions=1536,
        exact_rerank_id="relevance.rerank.cosine_f32",
        exact_rerank_version=1,
        rerank_rule_digest=digest("d"),
    )
    route = derive_relevance_host_projection_maintenance_route_digest(
        operation_route_digest=OPERATION_ROUTE_DIGEST,
        source_authority_id="kernel.domain_records/core_local",
        source_corpus_id="kernel.domain_records",
        privacy_scope_digest=privacy_scope_digest,
        tenant_scope_digest=digest("4"),
        source_plugin_id=source_plugin_id,
        facet_set=facets,
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        provider_runtime_artifact_digest=digest(runtime_character),
        maintenance_authority_scope_digest=maintenance_authority_scope_digest,
    )
    target = RelevanceHostProjectionGeneration(
        generation=generation,
        maintenance_route_digest=route,
        projection_space_digest=descriptor.projection_space_digest,
        base_generation_digest=None if base is None else base.digest,
    )
    return RelevanceHostProjectionJobMetadata.from_parts(
        operation_route_digest=OPERATION_ROUTE_DIGEST,
        source_authority_id="kernel.domain_records/core_local",
        source_corpus_id="kernel.domain_records",
        privacy_scope_digest=privacy_scope_digest,
        tenant_scope_digest=digest("4"),
        source_plugin_id=source_plugin_id,
        facet_set=facets,
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        provider_runtime_artifact_digest=digest(runtime_character),
        embedding_target_digest=digest("e"),
        embedding_binding_digest=digest("f"),
        target_generation=target,
        base_generation=base,
        ranking_descriptor=descriptor,
        maintenance_authority_scope_digest=maintenance_authority_scope_digest,
    )


def authorization_for(
    job_metadata: RelevanceHostProjectionJobMetadata,
) -> RelevanceHostProjectionJobAuthorization:
    return RelevanceHostProjectionJobAuthorization.from_metadata(
        job_id="00000000-0000-4000-8000-000000000170",
        metadata=job_metadata,
    )
