"""Current-route preparation for host-local relevance projection Jobs."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.extensions.domain_records.authority import (
    DomainRecordAuthorityUnavailable,
    ResolvedDomainRecordAuthority,
)
from branespace.app.services.extensions.domain_records.catalog import (
    ActivatedDomainRecordType,
    DomainRecordCatalogUnavailable,
    list_activated_domain_record_types,
)
from branespace.app.services.extensions.management.lifecycle.queries import (
    configuration_facts_for_session,
)
from branespace.app.services.extensions.management.settings import PluginSettingsQueryError
from branespace.app.services.extensions.runtime.facets.relevance_projection_worker_facets import (
    RELEVANCE_HOST_PROJECTION_WORKER_FACET_ID,
    RelevanceProjectionWorkerRuntimeFacet,
)
from branespace.app.services.extensions.runtime.facets.relevance_provider_facets import (
    RelevanceProviderRouteSupport,
    RelevanceProviderRuntimeFacet,
)
from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    RelevanceQueryMode,
    RelevanceRouteKind,
    SemanticMaterialKind,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    MAX_RELEVANCE_HOST_PROJECTION_REVISION,
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionRankingDescriptor,
    RelevanceHostProjectionReadinessState,
)
from branespace.kernel.domain.relevance.host_projection_maintenance_authority import (
    RelevanceHostProjectionMaintenanceAuthorityScope,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
    currently_activated_plugin_manifests,
)

from ..persistence.projections import RelevanceProjectionStorage
from ..sources.canonical import is_message_source, resolve_canonical_source_authority
from ..sources.catalog import RelevanceSourceCatalogUnavailable, list_activated_relevance_sources
from ..sources.coordinates import (
    RelevanceHostLocalSourceCoordinate,
    RelevanceSourceCoordinateUnavailable,
    resolve_core_local_domain_record_relevance_source_coordinate,
)
from ..sources.materialization import TEXT_FIELD_REPRESENTATION_RECIPE_ID
from ..sources.message_images import generated_image_position
from ..sources.routes import (
    ActivatedRelevanceSource,
    RelevanceProviderSelection,
    RelevanceRouteResolutionState,
    RelevanceRouteUnavailable,
    SealedRelevanceRoute,
    resolve_relevance_route,
)
from .authorization import (
    build_relevance_host_projection_maintenance_authority_scope,
)
from .contracts import (
    PreparedRelevanceHostProjection,
    PreparedRelevanceHostProjectionAuthorization,
    PreparedRelevanceHostProjectionRecovery,
    RelevanceHostProjectionEmbeddingPreplanResolver,
    RelevanceHostProjectionMaintenanceUnavailable,
    RelevanceHostProjectionProviderPlanCompleter,
    RelevanceHostProjectionRouteDrifted,
)
from .materialization import records_for_relevance_facet


class RelevanceHostProjectionPlanner:
    """Resolve exact current route/source/provider facts without executing work."""

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[Path],
        mounted_runtime: MountedPluginRuntime,
        resolve_embedding_preplan: RelevanceHostProjectionEmbeddingPreplanResolver,
        complete_provider_plan: RelevanceHostProjectionProviderPlanCompleter,
    ) -> None:
        self._app_home = resolve_home(app_home)
        self._plugin_source_roots = tuple(
            Path(root).expanduser().resolve() for root in plugin_source_roots
        )
        self._mounted_runtime = mounted_runtime
        self._storage = RelevanceProjectionStorage(
            self._app_home,
            mounted_runtime=mounted_runtime,
        )
        if not callable(resolve_embedding_preplan) or not callable(complete_provider_plan):
            raise ValueError("relevance projection planner composition is unavailable")
        self._resolve_embedding_preplan = resolve_embedding_preplan
        self._complete_provider_plan = complete_provider_plan

    @contextmanager
    def _read_storage(self):
        try:
            with self._storage.open(readonly=True) as storage, storage.snapshot():
                yield storage
        except (CoreStorageUnavailable, ConversationStorageError) as exc:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "relevance maintenance storage is unavailable"
            ) from exc

    def source_catalogs(
        self,
    ) -> tuple[
        tuple[ActivatedRelevanceSource, ...],
        dict[str, tuple[ActivatedDomainRecordType, ...]],
    ]:
        try:
            with self._read_storage() as storage:
                sources = list_activated_relevance_sources(
                    app_home=self._app_home,
                    plugin_source_roots=self._plugin_source_roots,
                    storage_session=storage.source.session,
                )
                records = list_activated_domain_record_types(
                    app_home=self._app_home,
                    plugin_source_roots=self._plugin_source_roots,
                    storage_session=storage.source.session,
                )
        except (
            RelevanceSourceCatalogUnavailable,
            DomainRecordCatalogUnavailable,
        ) as exc:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "relevance source catalogs are unavailable"
            ) from exc
        grouped: dict[str, list[ActivatedDomainRecordType]] = {}
        for record in records:
            grouped.setdefault(record.declaring_plugin_id, []).append(record)
        return sources, {plugin_id: tuple(values) for plugin_id, values in grouped.items()}

    def source_is_fully_promoted(
        self,
        *,
        source: ActivatedRelevanceSource,
        records: tuple[ActivatedDomainRecordType, ...],
        admit_route: Callable[[SealedRelevanceRoute, RelevanceHostLocalSourceCoordinate], None],
    ) -> bool:
        """Skip scheduling only; this does not establish query readiness or authority.

        An unchanged complete corpus needs no new maintenance operation. Provider
        settings/embedding drift still goes through independent fresh inspection
        and the explicit reindex command; a pending build always uses full planning.
        """
        _, sealed, coordinate = self._prepare_route_identity(source=source, records=records)
        admit_route(sealed, coordinate)
        with self._read_storage() as storage:
            store = storage.projections
            if (
                store.get_build_for_source(
                    source_authority_id=coordinate.source_authority_id,
                    source_corpus_id=coordinate.source_corpus_id,
                    source_plugin_id=source.source_plugin_id,
                )
                is not None
            ):
                return False
            promoted = store.get_promoted_for_route(coordinate.maintenance_route_digest(sealed))
            return (
                promoted is not None
                and promoted.lifecycle_state is RelevanceHostProjectionLifecycleState.PROMOTED
                and promoted.readiness_state is RelevanceHostProjectionReadinessState.READY
                and promoted.inflight_operation is None
                and promoted.checkpoint.coverage is RelevanceHostProjectionCoverageState.COMPLETE
                and promoted.checkpoint.indexed_through_revision
                == promoted.checkpoint.target_corpus_revision
                == coordinate.corpus_revision
            )

    def prepare_for_record(
        self,
        record: RelevanceHostProjectionCoordinationRecord,
        *,
        require_maintenance_authorization: Callable[
            [RelevanceHostProjectionMaintenanceAuthorityScope], None
        ],
    ) -> PreparedRelevanceHostProjection:
        sources, records_by_plugin = self.source_catalogs()
        source = next(
            (
                item
                for item in sources
                if item.source_plugin_id == record.authorization.payload["source_plugin_id"]
            ),
            None,
        )
        if source is None:
            raise RelevanceHostProjectionRouteDrifted("relevance source is no longer activated")
        authorization = self.prepare_authorization_route(
            source=source,
            records=records_by_plugin.get(source.source_plugin_id, ()),
            generation=record.authorization.target_generation.generation,
        )
        # Retire an obsolete job before requesting authority for its replacement.
        # This preplan is content-free; only the unchanged scope may proceed to
        # source reads and provider work under the existing maintenance grant.
        if (
            authorization.maintenance_authority_scope.digest
            != record.authorization.payload["maintenance_authority_scope_digest"]
        ):
            raise RelevanceHostProjectionRouteDrifted(
                "relevance projection maintenance scope changed"
            )
        prepared = self.complete_authorization_route(
            authorization=authorization,
            require_maintenance_authorization=require_maintenance_authorization,
        )
        if not record_matches_prepared(record, prepared):
            raise RelevanceHostProjectionRouteDrifted(
                "relevance projection authorization is no longer current"
            )
        return prepared

    def prepare_recovery_for_record(
        self,
        record: RelevanceHostProjectionCoordinationRecord,
        *,
        retirement: bool = False,
    ) -> PreparedRelevanceHostProjectionRecovery:
        """Reconstruct only content-free provider custody for one in-flight operation."""

        sources, records_by_plugin = self.source_catalogs()
        source = next(
            (
                item
                for item in sources
                if item.source_plugin_id == record.authorization.payload["source_plugin_id"]
            ),
            None,
        )
        if source is None:
            raise RelevanceHostProjectionRouteDrifted("relevance source is no longer activated")
        selected, sealed, coordinate = self._prepare_route_identity(
            source=source,
            records=records_by_plugin.get(source.source_plugin_id, ()),
        )
        prepared = PreparedRelevanceHostProjectionRecovery(
            source=source,
            selected_authority=selected,
            sealed_route=sealed,
            source_coordinate=coordinate,
            activated_provider=self._activated_provider_for_route(sealed),
            worker=self._worker_for_route(sealed),
        )
        if not record_matches_recovery(record, prepared, retirement=retirement):
            raise RelevanceHostProjectionRouteDrifted(
                "relevance projection recovery custody is no longer current"
            )
        return prepared

    def prepare_current_route(
        self,
        *,
        source: ActivatedRelevanceSource,
        records: tuple[ActivatedDomainRecordType, ...],
        generation: int | None,
        require_maintenance_authorization: Callable[
            [RelevanceHostProjectionMaintenanceAuthorityScope], None
        ],
    ) -> PreparedRelevanceHostProjection:
        authorization = self.prepare_authorization_route(
            source=source,
            records=records,
            generation=generation,
        )
        return self.complete_authorization_route(
            authorization=authorization,
            require_maintenance_authorization=require_maintenance_authorization,
        )

    def complete_authorization_route(
        self,
        *,
        authorization: PreparedRelevanceHostProjectionAuthorization,
        require_maintenance_authorization: Callable[
            [RelevanceHostProjectionMaintenanceAuthorityScope], None
        ],
    ) -> PreparedRelevanceHostProjection:
        """Read cardinality and ranking only after the exact scope is active."""

        if type(authorization) is not PreparedRelevanceHostProjectionAuthorization:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "relevance authorization preplan is unavailable"
            )
        require_maintenance_authorization(authorization.maintenance_authority_scope)
        plan = self._complete_provider_plan(
            source=authorization.source,
            activated_records=authorization.activated_records,
            sealed_route=authorization.sealed_route,
            source_coordinate=authorization.source_coordinate,
            generation=authorization.generation,
            embedding_preplan=authorization.embedding_preplan,
            require_maintenance_authorization=lambda: require_maintenance_authorization(
                authorization.maintenance_authority_scope
            ),
        )
        if (
            plan.activated_provider != authorization.embedding_preplan.activated_provider
            or plan.embedding_target_digest
            != authorization.embedding_preplan.embedding_target_digest
            or plan.embedding_binding_digest
            != authorization.embedding_preplan.embedding_binding_digest
            or plan.document_embedding_child
            != authorization.embedding_preplan.document_embedding_child
            or plan.compatible_promoted_generation
            != authorization.embedding_preplan.compatible_promoted_generation
            or plan.promoted_source_compatibility
            != authorization.embedding_preplan.promoted_source_compatibility
        ):
            raise RelevanceHostProjectionRouteDrifted(
                "relevance provider plan substituted its authorized embedding preplan"
            )
        worker = self._worker_for_route(authorization.sealed_route)
        prepared = PreparedRelevanceHostProjection(
            source=authorization.source,
            activated_records=authorization.activated_records,
            selected_authority=authorization.selected_authority,
            sealed_route=authorization.sealed_route,
            source_coordinate=authorization.source_coordinate,
            maintenance_authority_scope=authorization.maintenance_authority_scope,
            provider_plan=plan,
            worker=worker,
        )
        require_prepared_execution(prepared, generation=authorization.generation)
        return prepared

    def prepare_authorization_route(
        self,
        *,
        source: ActivatedRelevanceSource,
        records: tuple[ActivatedDomainRecordType, ...],
        generation: int | None,
        admit_route: Callable[[SealedRelevanceRoute, RelevanceHostLocalSourceCoordinate], None]
        | None = None,
    ) -> PreparedRelevanceHostProjectionAuthorization:
        """Resolve a content-free route/target/binding before source cardinality."""

        selected, sealed, coordinate = self._prepare_route_identity(
            source=source,
            records=records,
        )
        if admit_route is not None:
            admit_route(sealed, coordinate)
        generation = self._generation_for_route(
            source=source,
            sealed_route=sealed,
            source_coordinate=coordinate,
            generation=generation,
        )
        if not 1 <= generation <= MAX_RELEVANCE_HOST_PROJECTION_REVISION:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "relevance projection generation is exhausted"
            )
        with self._read_storage() as storage:
            reuse_record = promoted_source_generation(
                storage.projections,
                sealed_route=sealed,
                source_coordinate=coordinate,
            )
        reuse_source_proof = None
        if reuse_record is not None and reuse_record.maintenance_route_digest != (
            coordinate.maintenance_route_digest(sealed)
        ):
            from ..sources.compatibility import (
                RelevanceSourceSemanticsChanged,
                prove_promoted_source_compatibility,
            )

            try:
                with self._read_storage() as storage:
                    reuse_source_proof = prove_promoted_source_compatibility(
                        app_home=self._app_home,
                        source=source,
                        selected_authority=selected,
                        sealed_route=sealed,
                        source_coordinate=coordinate,
                        promoted_record=reuse_record,
                        storage=storage,
                    )
            except RelevanceSourceSemanticsChanged:
                reuse_record = None
            else:
                if reuse_source_proof is None:
                    raise RelevanceHostProjectionMaintenanceUnavailable(
                        "promoted relevance source compatibility is unavailable"
                    )
        preplan = self._resolve_embedding_preplan(
            source=source,
            sealed_route=sealed,
            source_coordinate=coordinate,
            generation=generation,
            reuse_record=reuse_record,
            reuse_source_proof=reuse_source_proof,
        )
        maintenance_authority_scope = build_relevance_host_projection_maintenance_authority_scope(
            sealed_route=sealed,
            source_coordinate=coordinate,
            provider_plan=preplan,
        )
        coordinate = replace(
            coordinate,
            maintenance_authority_scope_digest=maintenance_authority_scope.digest,
        )
        return PreparedRelevanceHostProjectionAuthorization(
            source=source,
            activated_records=tuple(records),
            selected_authority=selected,
            sealed_route=sealed,
            source_coordinate=coordinate,
            generation=generation,
            maintenance_authority_scope=maintenance_authority_scope,
            embedding_preplan=preplan,
        )

    def _generation_for_route(
        self,
        *,
        source: ActivatedRelevanceSource,
        sealed_route: SealedRelevanceRoute,
        source_coordinate: RelevanceHostLocalSourceCoordinate,
        generation: int | None,
    ) -> int:
        if generation is not None:
            return generation
        with self._read_storage() as storage:
            latest = storage.projections.get_latest_for_source_provider(
                source_authority_id=source_coordinate.source_authority_id,
                source_corpus_id=source_coordinate.source_corpus_id,
                source_plugin_id=source.source_plugin_id,
                provider_id=sealed_route.provider.provider_id,
                provider_plugin_id=sealed_route.provider.provider_plugin_id,
            )
        return 1 if latest is None else latest.authorization.target_generation.generation + 1

    def _prepare_route_identity(
        self,
        *,
        source: ActivatedRelevanceSource,
        records: tuple[ActivatedDomainRecordType, ...],
    ) -> tuple[
        ResolvedDomainRecordAuthority,
        SealedRelevanceRoute,
        RelevanceHostLocalSourceCoordinate,
    ]:
        with self._read_storage() as storage:
            return self._prepare_route_identity_in_snapshot(
                source=source, records=records, storage=storage
            )

    def _prepare_route_identity_in_snapshot(self, *, source, records, storage):
        try:
            selected = resolve_canonical_source_authority(
                app_home=self._app_home,
                source=source,
                records=records,
                storage_session=storage.source.session,
            )
        except (DomainRecordAuthorityUnavailable, ValueError) as exc:
            if not isinstance(exc.__cause__, PluginSettingsQueryError):
                raise RelevanceHostProjectionRouteDrifted(
                    "relevance source authority is no longer current"
                ) from exc
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "relevance source authority is unavailable"
            ) from exc
        if selected.mode.kind is not DomainRecordAuthorityKind.CORE_LOCAL:
            raise RelevanceHostProjectionRouteDrifted(
                "this executor owns only the Core-local canonical record feed"
            )
        declaration = next(
            (
                item
                for item in source.relevance_routes
                if item.authority_mode_id == selected.mode.id
            ),
            None,
        )
        if declaration is None or declaration.kind is not RelevanceRouteKind.HOST_LOCAL_PROJECTION:
            raise RelevanceHostProjectionRouteDrifted(
                "source no longer selects host-local relevance projection"
            )
        selection = self._provider_selection(
            selected_kind=selected.mode.kind,
            route_kind=declaration.kind,
        )
        try:
            resolution = resolve_relevance_route(
                source=source,
                selected_authority=selected,
                mounted_runtime=self._mounted_runtime,
                provider_selection=selection,
            )
            if (
                resolution.state is not RelevanceRouteResolutionState.RESOLVED
                or resolution.sealed_route is None
            ):
                raise ValueError
            sealed = resolution.sealed_route
            coordinate = resolve_core_local_domain_record_relevance_source_coordinate(
                source=source,
                selected_authority=selected,
                sealed_route=sealed,
                source_storage=storage.source,
            )
        except RelevanceSourceCoordinateUnavailable as exc:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "host-local relevance source coordinate is unavailable"
            ) from exc
        except (RelevanceRouteUnavailable, ValueError) as exc:
            raise RelevanceHostProjectionRouteDrifted(
                "host-local relevance route is no longer current"
            ) from exc
        return selected, sealed, coordinate

    def revalidate_prepared(
        self,
        *,
        record: RelevanceHostProjectionCoordinationRecord,
        prepared: PreparedRelevanceHostProjection,
        require_maintenance_authorization: Callable[
            [RelevanceHostProjectionMaintenanceAuthorityScope], None
        ],
    ) -> PreparedRelevanceHostProjection:
        """Recheck host-owned and provider-authored plan facts from current state."""

        sources, records_by_plugin = self.source_catalogs()
        source = next(
            (item for item in sources if item.source_plugin_id == prepared.source.source_plugin_id),
            None,
        )
        if source is None:
            raise RelevanceHostProjectionRouteDrifted("relevance source is no longer activated")
        current = self.prepare_current_route(
            source=source,
            records=records_by_plugin.get(source.source_plugin_id, ()),
            generation=record.authorization.target_generation.generation,
            require_maintenance_authorization=require_maintenance_authorization,
        )
        if not record_matches_prepared(record, current) or not same_prepared_execution(
            prepared, current
        ):
            raise RelevanceHostProjectionRouteDrifted(
                "relevance projection execution facts drifted"
            )
        return current

    def revalidate_recovery(
        self,
        *,
        record: RelevanceHostProjectionCoordinationRecord,
        prepared: PreparedRelevanceHostProjectionRecovery,
        retirement: bool = False,
    ) -> PreparedRelevanceHostProjectionRecovery:
        """Recheck exact content-free recovery custody from current host state."""

        current = (
            self.prepare_recovery_for_record(record, retirement=True)
            if retirement
            else self.prepare_recovery_for_record(record)
        )
        if not same_prepared_recovery_execution(prepared, current):
            raise RelevanceHostProjectionRouteDrifted(
                "relevance projection recovery execution facts drifted"
            )
        return current

    def require_supported_facets(
        self,
        prepared: PreparedRelevanceHostProjection,
    ) -> None:
        for facet in prepared.source.semantic_facets:
            if is_message_source(prepared.source):
                if generated_image_position(facet) is not None:
                    continue
                if (
                    facet.material_kind is not SemanticMaterialKind.TEXT
                    or facet.representation_recipe_id != "message.text.v1"
                ):
                    raise RelevanceHostProjectionRouteDrifted("message facet is unsupported")
                continue
            if (
                facet.material_kind is not SemanticMaterialKind.TEXT
                or facet.representation_recipe_id != TEXT_FIELD_REPRESENTATION_RECIPE_ID
                or len(
                    records_for_relevance_facet(
                        prepared.activated_records,
                        facet,
                    )
                )
                != 1
            ):
                raise RelevanceHostProjectionRouteDrifted(
                    "relevance facet materialization is unsupported"
                )

    def _provider_selection(
        self,
        *,
        selected_kind: DomainRecordAuthorityKind,
        route_kind: RelevanceRouteKind,
    ) -> RelevanceProviderSelection:
        candidates: list[tuple[RelevanceProviderRuntimeFacet, RelevanceProviderRouteSupport]] = []
        for facet in self._mounted_runtime.loading_result.relevance_provider_runtime_facets:
            for support in facet.route_supports:
                if (
                    support.authority_kind == selected_kind.value
                    and support.route_kind is route_kind
                    and support.connection_type_id is None
                ):
                    candidates.append((facet, support))
        if len(candidates) != 1:
            raise RelevanceHostProjectionRouteDrifted(
                "host-local relevance provider selection is no longer current"
            )
        facet, support = candidates[0]
        vector_digest = None
        if support.query_mode is RelevanceQueryMode.HOST_VECTOR:
            if len(support.host_vector_space_digests) != 1:
                raise RelevanceHostProjectionRouteDrifted(
                    "host-vector relevance space is no longer current"
                )
            vector_digest = support.host_vector_space_digests[0]
        return RelevanceProviderSelection(
            provider_id=facet.provider_id,
            query_mode=support.query_mode,
            destination_id=support.destination_id,
            data_egress_class=support.data_egress_class,
            vector_space_digest=vector_digest,
        )

    def _worker_for_route(
        self,
        sealed_route: SealedRelevanceRoute,
    ) -> RelevanceProjectionWorkerRuntimeFacet:
        matches = tuple(
            worker
            for worker in self._mounted_runtime.loading_result.relevance_projection_worker_runtime_facets
            if worker.worker_facet_id == RELEVANCE_HOST_PROJECTION_WORKER_FACET_ID
            and worker.provider_id == sealed_route.provider.provider_id
            and worker.provider_plugin_id == sealed_route.provider.provider_plugin_id
            and worker.provider_plugin_version == sealed_route.provider.provider_plugin_version
            and worker.activated_manifest_digest == sealed_route.provider.provider_manifest_digest
            and worker.runtime_artifact_revision
            == sealed_route.provider.provider_runtime_artifact_revision
            and worker.provider_artifact_digest
            == sealed_route.provider.provider_runtime_artifact_digest
            and worker.route_support is sealed_route._runtime_custody.support
        )
        if len(matches) != 1:
            raise RelevanceHostProjectionRouteDrifted(
                "exact relevance projection worker is no longer current"
            )
        return matches[0]

    def _activated_provider_for_route(
        self,
        sealed_route: SealedRelevanceRoute,
    ) -> ActivatedPluginManifest:
        runtime_snapshot = self._mounted_runtime.loading_result_for_host(
            app_home=self._app_home,
            source_roots=self._plugin_source_roots,
        )
        if runtime_snapshot is not self._mounted_runtime.loading_result:
            raise RelevanceHostProjectionRouteDrifted(
                "exact relevance provider runtime is no longer current"
            )
        discovery = discover_source_plugins(self._plugin_source_roots)
        if discovery.errors:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "exact relevance provider source inspection is unavailable"
            )
        if any(
            conflict.canonical_id == sealed_route.provider.provider_plugin_id
            for conflict in discovery.conflicts
        ):
            raise RelevanceHostProjectionRouteDrifted(
                "exact relevance provider source is no longer unique"
            )
        with self._read_storage() as storage:
            lifecycle_records, activation_statuses = configuration_facts_for_session(
                storage.source.session
            )
        route = sealed_route.provider
        candidates = discover_activation_manifest_candidates(discovery)
        if any(
            candidate.plugin_id == route.provider_plugin_id
            and candidate.validation_error is not None
            for candidate in candidates
        ):
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "exact relevance provider manifest inspection is unavailable"
            )
        matches = tuple(
            activated
            for activated in currently_activated_plugin_manifests(
                lifecycle_records=lifecycle_records,
                activation_candidates=candidates,
                activation_statuses=activation_statuses,
            )
            if activated.plugin_id == route.provider_plugin_id
            and activated.version == route.provider_plugin_version
            and activated.manifest_digest == route.provider_manifest_digest
            and activated.runtime_artifact_revision == route.provider_runtime_artifact_revision
            and any(
                identity.plugin_id == activated.plugin_id
                and identity.manifest_digest == activated.manifest_digest
                and identity.runtime_artifact_revision == activated.runtime_artifact_revision
                for identity in runtime_snapshot.activated_manifest_digests
            )
        )
        if len(matches) != 1:
            raise RelevanceHostProjectionRouteDrifted(
                "exact relevance provider activation is no longer current"
            )
        return matches[0]


def require_prepared_execution(
    prepared: PreparedRelevanceHostProjection,
    *,
    generation: int,
) -> None:
    route = prepared.sealed_route.provider
    plan = prepared.provider_plan
    child = plan.document_embedding_child
    vector_space = child.binding.vector_space
    ranking = plan.ranking_descriptor
    provider = plan.activated_provider
    worker = prepared.worker
    if (
        prepared.source_coordinate.facet_set.source_plugin_id != prepared.source.source_plugin_id
        or prepared.source_coordinate.maintenance_authority_scope_digest
        != prepared.maintenance_authority_scope.digest
        or route.route_kind is not RelevanceRouteKind.HOST_LOCAL_PROJECTION
        or ranking.index_generation != generation
        or ranking.vector_space_digest != child.binding.vector_space_digest
        or ranking.dimensions != vector_space.dimensions
        or provider.plugin_id != route.provider_plugin_id
        or provider.version != route.provider_plugin_version
        or provider.manifest_digest != route.provider_manifest_digest
        or provider.runtime_artifact_revision != route.provider_runtime_artifact_revision
        or worker.provider_id != route.provider_id
        or worker.provider_plugin_id != route.provider_plugin_id
        or worker.worker_facet_id != RELEVANCE_HOST_PROJECTION_WORKER_FACET_ID
    ):
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "relevance projection execution plan does not match its route"
        )


def promoted_source_generation(store, *, sealed_route, source_coordinate):
    """Read the latest promoted owner generation, including a previous release route."""
    return store.get_promoted_for_source(
        source_plugin_id=sealed_route.dataset.source_plugin_id,
        source_authority_id=source_coordinate.source_authority_id,
        source_corpus_id=source_coordinate.source_corpus_id,
        provider_id=sealed_route.provider.provider_id,
        provider_plugin_id=sealed_route.provider.provider_plugin_id,
    )


def record_matches_prepared(
    record: RelevanceHostProjectionCoordinationRecord,
    prepared: PreparedRelevanceHostProjection,
) -> bool:
    authorization = record.authorization.payload
    coordinate = prepared.source_coordinate
    route = prepared.sealed_route
    plan = prepared.provider_plan
    return (
        record.operation_route_digest == route.operation_route_digest
        and record.maintenance_route_digest == coordinate.maintenance_route_digest(route)
        and authorization["source_authority_id"] == coordinate.source_authority_id
        and authorization["source_corpus_id"] == coordinate.source_corpus_id
        and authorization["privacy_scope_digest"] == coordinate.privacy_scope_digest
        and authorization["tenant_scope_digest"] == coordinate.tenant_scope_digest
        and authorization["maintenance_authority_scope_digest"]
        == coordinate.maintenance_authority_scope_digest
        and record.facet_set == coordinate.facet_set
        and authorization["source_plugin_id"] == prepared.source.source_plugin_id
        and authorization["provider_id"] == route.provider.provider_id
        and authorization["provider_plugin_id"] == route.provider.provider_plugin_id
        and authorization["provider_runtime_artifact_digest"]
        == route.provider.provider_runtime_artifact_digest
        and authorization["embedding_target_digest"] == plan.embedding_target_digest
        and authorization["embedding_binding_digest"] == plan.embedding_binding_digest
        and record.ranking_descriptor == plan.ranking_descriptor
        and record.authorization.target_generation.maintenance_route_digest
        == record.maintenance_route_digest
        and record.authorization.target_generation.projection_space_digest
        == plan.ranking_descriptor.projection_space_digest
        and record.authorization.target_generation.base_generation_digest
        == (None if record.base_generation is None else record.base_generation.digest)
    )


def record_matches_recovery(
    record: RelevanceHostProjectionCoordinationRecord,
    prepared: PreparedRelevanceHostProjectionRecovery,
    *,
    retirement: bool = False,
) -> bool:
    """Match only durable/content-free facts needed to recover one exact operation."""

    authorization = record.authorization.payload
    coordinate = prepared.source_coordinate
    route = prepared.sealed_route
    provider = prepared.activated_provider
    worker = prepared.worker
    return (
        (retirement or record.operation_route_digest == route.operation_route_digest)
        and (
            retirement
            or record.maintenance_route_digest == coordinate.maintenance_route_digest(route)
        )
        and authorization["source_authority_id"] == coordinate.source_authority_id
        and authorization["source_corpus_id"] == coordinate.source_corpus_id
        and authorization["privacy_scope_digest"] == coordinate.privacy_scope_digest
        and authorization["tenant_scope_digest"] == coordinate.tenant_scope_digest
        and record.facet_set == coordinate.facet_set
        and authorization["source_plugin_id"] == prepared.source.source_plugin_id
        and authorization["provider_id"] == route.provider.provider_id
        and authorization["provider_plugin_id"] == route.provider.provider_plugin_id
        and (
            retirement
            or authorization["provider_runtime_artifact_digest"]
            == route.provider.provider_runtime_artifact_digest
        )
        and provider.plugin_id == route.provider.provider_plugin_id
        and provider.version == route.provider.provider_plugin_version
        and provider.manifest_digest == route.provider.provider_manifest_digest
        and provider.runtime_artifact_revision == route.provider.provider_runtime_artifact_revision
        and worker.provider_id == route.provider.provider_id
        and worker.provider_plugin_id == route.provider.provider_plugin_id
        and worker.worker_facet_id == RELEVANCE_HOST_PROJECTION_WORKER_FACET_ID
        and record.authorization.target_generation.maintenance_route_digest
        == record.maintenance_route_digest
    )


def same_prepared_execution(
    left: PreparedRelevanceHostProjection,
    right: PreparedRelevanceHostProjection,
) -> bool:
    return (
        left.source == right.source
        and left.activated_records == right.activated_records
        and left.selected_authority == right.selected_authority
        and left.sealed_route == right.sealed_route
        and left.source_coordinate.stable_identity_digest
        == right.source_coordinate.stable_identity_digest
        and left.provider_plan == right.provider_plan
        and left.worker is right.worker
    )


def same_prepared_recovery_execution(
    left: PreparedRelevanceHostProjectionRecovery,
    right: PreparedRelevanceHostProjectionRecovery,
) -> bool:
    """Compare recovery custody while ignoring the mutable corpus watermark."""

    return (
        left.source == right.source
        and left.selected_authority == right.selected_authority
        and left.sealed_route == right.sealed_route
        and left.source_coordinate.stable_identity_digest
        == right.source_coordinate.stable_identity_digest
        and left.activated_provider == right.activated_provider
        and left.worker is right.worker
    )


def same_relevance_host_projection_ranking_recipe(
    left: RelevanceHostProjectionRankingDescriptor,
    right: RelevanceHostProjectionRankingDescriptor,
) -> bool:
    """Compare provider ranking semantics without the new generation number."""

    if (
        type(left) is not RelevanceHostProjectionRankingDescriptor
        or type(right) is not RelevanceHostProjectionRankingDescriptor
    ):
        return False
    left_payload = dict(left.payload)
    right_payload = dict(right.payload)
    left_payload.pop("index_generation")
    right_payload.pop("index_generation")
    return left_payload == right_payload


__all__ = ("RelevanceHostProjectionPlanner",)
