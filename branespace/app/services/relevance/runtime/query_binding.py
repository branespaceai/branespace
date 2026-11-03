"""Bind current query authority to one immutable promoted relevance generation."""

from dataclasses import replace

from branespace.app.services.models.embedding.bound_invocations import _PresealedModelEmbeddingChild
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_QUERY_PURPOSE
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)

from ..maintenance.authorization import (
    build_relevance_host_projection_maintenance_authority_scope,
    require_relevance_host_projection_maintenance_authorization,
)
from ..maintenance.planner_protocol import RelevanceHostProjectionPlannerPhase
from ..persistence.projections import uses_original_projection_reader
from ..persistence.query_reads import RelevanceQueryStorageReads
from ..query.local_execution import (
    RelevanceHostLocalExecutionUnavailable,
    prepare_relevance_host_local_query_execution_binding,
)
from ..sources.catalog import resolve_current_activated_relevance_source
from ..sources.coordinates import RelevanceHostLocalSourceCoordinate
from ..sources.routes import SealedRelevanceRoute
from .context import RelevanceQueryLocalExecutionBinding
from .projection_compatibility import selection_reuses_record
from .query_recovery import prepare_query_recovery_revalidation


def resolve_query_binding(
    resolver,
    *,
    sealed_route: SealedRelevanceRoute,
    source_coordinate: RelevanceHostLocalSourceCoordinate,
    promoted_record: RelevanceHostProjectionCoordinationRecord,
) -> RelevanceQueryLocalExecutionBinding:
    try:
        generation = promoted_record.authorization.target_generation.generation
        expected_descriptor = promoted_record.ranking_descriptor
        expected_target_digest = promoted_record.authorization.payload["embedding_target_digest"]
        expected_binding_digest = promoted_record.authorization.payload["embedding_binding_digest"]
        selected = resolver._revalidate_ranking(
            sealed_route=sealed_route,
            source_coordinate=source_coordinate,
            generation=generation,
            expected_descriptor=expected_descriptor,
            expected_target_digest=expected_target_digest,
            expected_binding_digest=expected_binding_digest,
            reuse_record=promoted_record,
        )
        maintenance_preplan = resolver._embedding_preplan(selected)
        maintenance_scope = build_relevance_host_projection_maintenance_authority_scope(
            sealed_route=sealed_route,
            source_coordinate=source_coordinate,
            provider_plan=maintenance_preplan,
        )
        source_coordinate = replace(
            source_coordinate,
            maintenance_authority_scope_digest=(
                promoted_record.authorization.payload["maintenance_authority_scope_digest"]
                if selection_reuses_record(selected, promoted_record)
                else maintenance_scope.digest
            ),
        )

        reads = RelevanceQueryStorageReads(
            lambda: resolver._storage.open(readonly=True),
            open_projection=resolver._storage.query_snapshot,
            open_read=(resolver._storage.read
                       if uses_original_projection_reader(resolver._storage) else None),
        )

        def revalidate_selected_storage_authority(storage) -> None:
            require_relevance_host_projection_maintenance_authorization(
                authority_scope=maintenance_scope,
                storage=storage,
            )

        def revalidate_operation_authority() -> None:
            with reads.snapshot() as storage:
                revalidate_selected_storage_authority(storage)

        revalidate_operation_authority()
        with reads.snapshot() as storage:
            source = resolve_current_activated_relevance_source(
                app_home=resolver._app_home,
                plugin_source_roots=resolver._plugin_source_roots,
                source_plugin_id=sealed_route.dataset.source_plugin_id,
                source_plugin_version=sealed_route.source_plugin_version,
                source_manifest_digest=sealed_route.source_manifest_digest,
                source_runtime_artifact_revision=sealed_route.source_runtime_artifact_revision,
                storage_session=storage.source.session,
            )
        query_child = _PresealedModelEmbeddingChild(
            binding=selected.binding,
            authority_scope=selected.authority_scope,
            purpose=MODEL_EMBED_QUERY_PURPOSE,
        )
        revalidate_local_dependencies = prepare_query_recovery_revalidation(
            resolver=resolver,
            sealed_route=sealed_route,
            selected=selected,
            maintenance_scope=maintenance_scope,
        )
        if revalidate_local_dependencies is None:
            raise RelevanceHostLocalExecutionUnavailable(
                "host-local relevance query dependencies are unavailable."
            )

        def revalidate_release_currentness() -> None:
            # This query retains one exact index/vector-space snapshot.
            # Model metadata was resolved at admission; any new embedding
            # independently verifies that binding at its effect boundary.
            # Paging and release recheck local authority and the pure
            # recipe, without multiplying remote model-option requests.
            revalidate_local_dependencies()
            request = resolver._ranking_request(
                phase=RelevanceHostProjectionPlannerPhase.REVALIDATE_RANKING,
                sealed_route=sealed_route,
                source_coordinate=source_coordinate,
                generation=generation,
                selected=selected,
                expected_descriptor=expected_descriptor,
            )
            response = resolver._invoke_planner(selected.facts.planner, request)
            if response.ranking_descriptor != expected_descriptor:
                raise RelevanceHostLocalExecutionUnavailable(
                    "host-local relevance query plan is no longer current."
                )
            revalidate_local_dependencies()

        return prepare_relevance_host_local_query_execution_binding(
            app_home=resolver._app_home,
            plugin_source_roots=resolver._plugin_source_roots,
            activated_provider=selected.facts.activated_provider,
            sealed_route=sealed_route,
            source_coordinate=source_coordinate,
            promoted_projection=promoted_record,
            embedding_child=query_child,
            revalidate_operation_authority=revalidate_operation_authority,
            semantic_facets=source.semantic_facets,
            selected_storage_history=resolver._storage.history,
            selected_storage_snapshot=lambda: reads.projection_snapshot(
                generation=promoted_record.as_promoted_base_generation(),
                authorization_digest=promoted_record.authorization_digest,
                vector_space=selected.binding.vector_space,
            ),
            revalidate_selected_storage_authority=revalidate_selected_storage_authority,
            revalidate_release_currentness=revalidate_release_currentness,
            revalidate_recovery_currentness=revalidate_local_dependencies,
            invocation_read_scope=reads.scope,
            _mounted_runtime=resolver._mounted_runtime,
            vault=resolver._vault,
        )
    except RelevanceHostLocalExecutionUnavailable:
        raise
    except Exception:
        raise RelevanceHostLocalExecutionUnavailable(
            "production host-local relevance query binding is unavailable."
        ) from None
