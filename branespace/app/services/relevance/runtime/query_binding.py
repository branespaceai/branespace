"""Bind current query authority to one immutable promoted relevance generation."""

from contextlib import nullcontext
from dataclasses import replace

from branespace.app.services.models.embedding.bound_invocations import _PresealedModelEmbeddingChild
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_QUERY_PURPOSE
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)

from ..maintenance.authorization import (
    build_relevance_host_projection_maintenance_authority_scope,
    require_relevance_host_projection_maintenance_authorization,
    require_relevance_host_projection_maintenance_grant_record,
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
from .planner_facts import planner_configuration
from .projection_compatibility import selection_reuses_record
from .query_recovery import prepare_query_recovery_revalidation


def revalidate_query_ranking(
    resolver,
    *,
    sealed_route,
    source_coordinate,
    generation,
    expected_descriptor,
    expected_target_digest,
    expected_binding_digest,
    reuse_record=None,
    configuration=None,
):
    """Reuse exact pure ranking output only after fresh embedding selection."""
    selected = resolver._select_embedding(
        sealed_route=sealed_route,
        source_coordinate=source_coordinate,
        generation=generation,
        reuse_record=reuse_record,
        configuration=configuration,
    )
    if selected is None:
        return None
    reused_expected_generation = (
        selection_reuses_record(selected, reuse_record)
        and expected_descriptor == reuse_record.ranking_descriptor
        and expected_target_digest == reuse_record.authorization.payload["embedding_target_digest"]
        and expected_binding_digest
        == reuse_record.authorization.payload["embedding_binding_digest"]
    )
    if (
        selected.target.digest != expected_target_digest
        or selected.binding.digest != expected_binding_digest
    ) and not reused_expected_generation:
        raise RelevanceHostLocalExecutionUnavailable(
            "promoted relevance embedding target is no longer current."
        )
    if reused_expected_generation:
        # The compatibility owner already revalidated the current pure recipe.
        return selected
    request = resolver._ranking_request(
        phase=RelevanceHostProjectionPlannerPhase.REVALIDATE_RANKING,
        sealed_route=sealed_route,
        source_coordinate=source_coordinate,
        generation=generation,
        selected=selected,
        expected_descriptor=expected_descriptor,
        storage=None if configuration is None else configuration.storage,
    )
    describe = (
        resolver._embedding_bindings.describe_ranking
        if configuration is None
        else resolver._embedding_bindings.retained_ranking
    )
    descriptor = describe(
        resolver=resolver,
        facts=selected.facts,
        request=request,
    )
    if descriptor is None and configuration is not None:
        return None
    if descriptor != expected_descriptor:
        raise RelevanceHostLocalExecutionUnavailable(
            "promoted relevance ranking is no longer current."
        )
    return selected


def resolve_query_binding(
    resolver,
    *,
    sealed_route: SealedRelevanceRoute,
    source_coordinate: RelevanceHostLocalSourceCoordinate,
    promoted_record: RelevanceHostProjectionCoordinationRecord,
    selected_storage=None,
) -> RelevanceQueryLocalExecutionBinding | None:
    try:
        generation = promoted_record.authorization.target_generation.generation
        expected_descriptor = promoted_record.ranking_descriptor
        expected_target_digest = promoted_record.authorization.payload["embedding_target_digest"]
        expected_binding_digest = promoted_record.authorization.payload["embedding_binding_digest"]
        coordinates = dict(
            sealed_route=sealed_route,
            source_coordinate=source_coordinate,
            generation=generation,
            expected_descriptor=expected_descriptor,
            expected_target_digest=expected_target_digest,
            expected_binding_digest=expected_binding_digest,
            reuse_record=promoted_record,
        )
        reads = RelevanceQueryStorageReads(
            lambda: resolver._storage.open(readonly=True),
            open_projection=resolver._storage.query_snapshot,
            open_read=(
                resolver._storage.read
                if uses_original_projection_reader(resolver._storage)
                else None
            ),
        )

        def revalidate_selected_storage_authority(storage) -> None:
            require_relevance_host_projection_maintenance_authorization(
                authority_scope=maintenance_scope,
                storage=storage,
            )

        def revalidate_operation_authority() -> None:
            if uses_original_projection_reader(resolver._storage):
                record = reads.grant_record(resolver._storage, maintenance_scope.grant)
                require_relevance_host_projection_maintenance_grant_record(
                    record=record,
                    authority_scope=maintenance_scope,
                )
                return
            with reads.snapshot() as storage:
                revalidate_selected_storage_authority(storage)

        def ranking_request(storage):
            return resolver._ranking_request(
                phase=RelevanceHostProjectionPlannerPhase.REVALIDATE_RANKING,
                sealed_route=sealed_route,
                source_coordinate=source_coordinate,
                generation=generation,
                selected=selected,
                expected_descriptor=expected_descriptor,
                storage=storage,
            )

        def prepare(selected, storage, configuration):
            maintenance_scope = build_relevance_host_projection_maintenance_authority_scope(
                sealed_route=sealed_route,
                source_coordinate=source_coordinate,
                provider_plan=resolver._embedding_preplan(selected),
            )
            coordinate = replace(
                source_coordinate,
                maintenance_authority_scope_digest=(
                    promoted_record.authorization.payload["maintenance_authority_scope_digest"]
                    if selection_reuses_record(selected, promoted_record)
                    else maintenance_scope.digest
                ),
            )
            require_relevance_host_projection_maintenance_authorization(
                authority_scope=maintenance_scope,
                storage=storage,
            )
            source = resolve_current_activated_relevance_source(
                app_home=resolver._app_home,
                plugin_source_roots=resolver._plugin_source_roots,
                source_plugin_id=sealed_route.dataset.source_plugin_id,
                source_plugin_version=sealed_route.source_plugin_version,
                source_manifest_digest=sealed_route.source_manifest_digest,
                source_runtime_artifact_revision=sealed_route.source_runtime_artifact_revision,
                storage_session=storage.source.session,
                _activation_candidates=(
                    None
                    if selected.facts.runtime_snapshot._publication_metadata is None
                    else selected.facts.runtime_snapshot._publication_metadata.materialize_activation_candidates()
                ),
            )
            revalidate = prepare_query_recovery_revalidation(
                resolver=resolver,
                sealed_route=sealed_route,
                selected=selected,
                maintenance_scope=maintenance_scope,
                configuration=configuration,
            )
            request = resolver._ranking_request(
                phase=RelevanceHostProjectionPlannerPhase.REVALIDATE_RANKING,
                sealed_route=sealed_route,
                source_coordinate=coordinate,
                generation=generation,
                selected=selected,
                expected_descriptor=expected_descriptor,
                storage=storage,
            )
            return coordinate, maintenance_scope, source, revalidate, request

        prepared = None
        if resolver._embedding_bindings.has_retained_binding(include_prepared=True):
            with (
                (
                    reads.snapshot() if selected_storage is None else nullcontext(selected_storage)
                ) as storage,
                planner_configuration(resolver, selected_storage=storage) as configuration,
            ):
                # This path reuses only exact pure output. A miss releases the
                # native snapshot before any planner or model provider callback.
                selected = revalidate_query_ranking(
                    resolver, **coordinates, configuration=configuration
                )
                if selected is not None:
                    prepared = prepare(selected, storage, configuration)
        if prepared is None:
            if selected_storage is not None:
                return None  # The caller must close before any provider fallback.
            selected = resolver._revalidate_ranking(**coordinates)
            with (
                reads.snapshot() as storage,
                planner_configuration(
                    resolver,
                    selected_storage=storage,
                ) as configuration,
            ):
                prepared = prepare(selected, storage, configuration)
        (
            source_coordinate,
            maintenance_scope,
            source,
            revalidate_local_dependencies,
            prepared_request,
        ) = prepared
        retained_descriptor = resolver._embedding_bindings.retained_ranking(
            resolver=resolver,
            facts=selected.facts,
            request=prepared_request,
        )
        query_child = _PresealedModelEmbeddingChild(
            binding=selected.binding,
            authority_scope=selected.authority_scope,
            purpose=MODEL_EMBED_QUERY_PURPOSE,
        )
        if revalidate_local_dependencies is None:
            raise RelevanceHostLocalExecutionUnavailable(
                "host-local relevance query dependencies are unavailable."
            )

        def revalidate_selected_currentness(storage) -> None:
            request = revalidate_local_dependencies(
                prepare=ranking_request,
                selected_storage=storage,
            )
            if retained_descriptor != expected_descriptor or request != prepared_request:
                raise RelevanceHostLocalExecutionUnavailable("query plan dependencies changed")
            scope = resolver._mounted_runtime.open_operation_scope()
            try:
                scope._run_while_active(lambda: None)
            finally:
                scope.revoke()

        def revalidate_release_currentness() -> None:
            # This query retains one exact index/vector-space snapshot.
            # Model metadata was resolved at admission; any new embedding
            # independently verifies that binding at its effect boundary.
            # Paging and release recheck local authority and the pure
            # recipe, without multiplying remote model-option requests.
            request = revalidate_local_dependencies(prepare=ranking_request)
            if retained_descriptor == expected_descriptor and request == prepared_request:
                # Reuse only an exact pure planner result. The preceding owned
                # read freshly checked settings, activation, recipients, grants
                # and native index capabilities, then confirmed its cleanup.
                scope = resolver._mounted_runtime.open_operation_scope()
                try:
                    return scope._run_while_active(lambda: None)
                finally:
                    scope.revoke()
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
            open_authority_snapshot=reads.snapshot,
            revalidate_release_currentness=revalidate_release_currentness,
            revalidate_selected_currentness=revalidate_selected_currentness,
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
