"""Current-route preparation for host-local relevance projection Jobs."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from contextlib import contextmanager, nullcontext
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
    domain_record_types_from_activated,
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
    RelevanceHostProjectionReadinessState,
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

from ..persistence.projections import projection_storage_owner
from ..sources.canonical import is_message_source, resolve_canonical_source_authority
from ..sources.catalog import (
    RelevanceSourceCatalogUnavailable,
    read_relevance_catalog_configuration,
    relevance_sources_from_activated,
)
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
    relevance_host_projection_maintenance_scope_matches_route,
)
from .contracts import (
    PreparedRelevanceHostProjection,
    PreparedRelevanceHostProjectionAuthorization,
    PreparedRelevanceHostProjectionRecovery,
    RelevanceHostProjectionEmbeddingPreplanResolver,
    RelevanceHostProjectionMaintenanceAuthorizer,
    RelevanceHostProjectionMaintenanceUnavailable,
    RelevanceHostProjectionPlanRevalidator,
    RelevanceHostProjectionProviderPlanCompleter,
    RelevanceHostProjectionRouteDrifted,
    record_matches_prepared,
    record_matches_recovery,
    same_prepared_execution,
    same_prepared_recovery_execution,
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
        revalidate_provider_plan: RelevanceHostProjectionPlanRevalidator | None = None,
        projection_storage=None,
        inspection_configuration=None,
    ) -> None:
        self._app_home = resolve_home(app_home)
        self._plugin_source_roots = tuple(
            Path(root).expanduser().resolve() for root in plugin_source_roots
        )
        self._mounted_runtime = mounted_runtime
        self._storage = projection_storage_owner(
            self._app_home,
            mounted_runtime=mounted_runtime,
            shared=projection_storage,
        )
        if (
            not callable(resolve_embedding_preplan)
            or not callable(complete_provider_plan)
            or revalidate_provider_plan is not None
            and not callable(revalidate_provider_plan)
        ):
            raise ValueError("relevance projection planner composition is unavailable")
        self._resolve_embedding_preplan = resolve_embedding_preplan
        self._complete_provider_plan = complete_provider_plan
        self._revalidate_provider_plan = revalidate_provider_plan
        self._inspection_configuration = inspection_configuration

    @contextmanager
    def _read_storage(self, *, current_request=None):
        try:
            with (
                self._storage.read()
                if current_request is None
                else self._storage.read_operation(current_request)
            ) as storage:
                yield storage
        except (CoreStorageUnavailable, ConversationStorageError) as exc:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "relevance maintenance storage is unavailable"
            ) from exc

    def source_catalogs(
        self,
        *,
        storage=None,
        configuration_reader=None,
    ) -> tuple[
        tuple[ActivatedRelevanceSource, ...],
        dict[str, tuple[ActivatedDomainRecordType, ...]],
    ]:
        try:
            with nullcontext(storage) if storage is not None else self._read_storage() as selected:
                discovery = discover_source_plugins(self._plugin_source_roots)
                try:
                    candidates, lifecycle, statuses = read_relevance_catalog_configuration(
                        discovery, selected.source.session, configuration_reader
                    )
                except Exception as exc:
                    raise RelevanceSourceCatalogUnavailable(
                        "Activated relevance declarations are temporarily unavailable."
                    ) from exc
                activated = currently_activated_plugin_manifests(
                    lifecycle_records=lifecycle,
                    activation_candidates=candidates,
                    activation_statuses=statuses,
                )
                sources = relevance_sources_from_activated(activated, statuses)
                records = domain_record_types_from_activated(activated)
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
            return self._source_is_fully_promoted_in_snapshot(source, sealed, coordinate, storage)

    def _source_is_fully_promoted_in_snapshot(self, source, sealed, coordinate, storage):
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

    def prepare_reconciliation_inputs(self, *, source, records, active_scopes, storage):
        """Read one source's finite host facts before any provider callback."""
        identity = self._prepare_route_identity_in_snapshot(
            source=source, records=records, storage=storage
        )
        _, sealed, coordinate = identity
        build = storage.projections.get_build_for_source(
            source_authority_id=coordinate.source_authority_id,
            source_corpus_id=coordinate.source_corpus_id,
            source_plugin_id=source.source_plugin_id,
        )
        if (
            build is not None
            and build.lifecycle_state is RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN
        ):
            from .contracts import RelevanceFrozenProjectionObserved

            raise RelevanceFrozenProjectionObserved(build.job_id)
        if not any(
            relevance_host_projection_maintenance_scope_matches_route(
                authority_scope=scope,
                sealed_route=sealed,
                source_coordinate=coordinate,
            )
            for scope in active_scopes
        ):
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "relevance maintenance permission is needed"
            )
        if self._source_is_fully_promoted_in_snapshot(source, sealed, coordinate, storage):
            return None
        return self._authorization_inputs(
            source=source,
            records=records,
            generation=None,
            storage=storage,
            current_identity=identity,
        )

    def prepare_for_record(
        self,
        record: RelevanceHostProjectionCoordinationRecord,
        *,
        require_maintenance_authorization: RelevanceHostProjectionMaintenanceAuthorizer,
        consume_prepared: Callable | None = None,
    ) -> PreparedRelevanceHostProjection:
        def consume(storage, authorization, plan):
            current = self._prepare_from_provider_plan(authorization, plan)
            if not record_matches_prepared(record, current):
                raise RelevanceHostProjectionRouteDrifted(
                    "relevance projection authorization is no longer current"
                )
            consume_prepared(storage, current)

        retained = None
        if self._revalidate_provider_plan is not None:
            from ..runtime.planner_facts import owned_planning_request

            fixed = owned_planning_request(self, record, None, None)
            retained = self._revalidate_provider_plan(
                read_authorization=lambda observation: self._prepare_record_authorization(
                    record,
                    source_plugin_id=record.authorization.payload["source_plugin_id"],
                    observation=observation,
                ),
                require_maintenance_authorization=require_maintenance_authorization,
                **({} if consume_prepared is None else {"consume_retained": consume}),
                **({} if fixed is None else {"planning_request": fixed}),
            )
        if retained is None:
            authorization = self._prepare_record_authorization(
                record, source_plugin_id=record.authorization.payload["source_plugin_id"]
            )
            if (
                authorization.maintenance_authority_scope.digest
                != (record.authorization.payload["maintenance_authority_scope_digest"])
            ):
                raise RelevanceHostProjectionRouteDrifted("relevance maintenance scope changed")
            prepared = self.complete_authorization_route(
                authorization=authorization,
                require_maintenance_authorization=require_maintenance_authorization,
            )
        else:
            prepared = self._prepare_from_provider_plan(*retained)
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
        require_maintenance_authorization: RelevanceHostProjectionMaintenanceAuthorizer,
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
        require_maintenance_authorization: RelevanceHostProjectionMaintenanceAuthorizer,
    ) -> PreparedRelevanceHostProjection:
        """Read cardinality and ranking only after the exact scope is active."""

        if type(authorization) is not PreparedRelevanceHostProjectionAuthorization:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "relevance authorization preplan is unavailable"
            )
        plan = self._complete_provider_plan(
            source=authorization.source,
            activated_records=authorization.activated_records,
            sealed_route=authorization.sealed_route,
            source_coordinate=authorization.source_coordinate,
            generation=authorization.generation,
            embedding_preplan=authorization.embedding_preplan,
            require_maintenance_authorization=lambda storage: require_maintenance_authorization(
                authorization.maintenance_authority_scope, storage=storage
            ),
        )
        return self._prepare_from_provider_plan(authorization, plan)

    def _prepare_from_provider_plan(self, authorization, plan):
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
            embedding_preplan=authorization.embedding_preplan,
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

        identity = None
        if admit_route is not None:
            identity = self._prepare_route_identity(source=source, records=records)
            admit_route(identity[1], identity[2])
        with self._read_storage() as storage:
            inputs = self._authorization_inputs(
                source=source,
                records=records,
                generation=generation,
                storage=storage,
                admitted_identity=identity,
            )
        return self._authorization_from_inputs(source=source, records=records, inputs=inputs)

    def _authorization_inputs(
        self, *, source, records, generation, storage, admitted_identity=None, current_identity=None
    ):
        """Read all host route inputs together, with no provider callback in this snapshot."""
        selected, sealed, coordinate = (
            self._prepare_route_identity_in_snapshot(
                source=source, records=records, storage=storage
            )
            if current_identity is None
            else current_identity
        )
        if admitted_identity is not None and admitted_identity != (selected, sealed, coordinate):
            raise RelevanceHostProjectionRouteDrifted("relevance route changed during admission")
        if generation is None:
            latest = storage.projections.get_latest_for_source_provider(
                source_authority_id=coordinate.source_authority_id,
                source_corpus_id=coordinate.source_corpus_id,
                source_plugin_id=source.source_plugin_id,
                provider_id=sealed.provider.provider_id,
                provider_plugin_id=sealed.provider.provider_plugin_id,
            )
            generation = (
                1 if latest is None else latest.authorization.target_generation.generation + 1
            )
        if not 1 <= generation <= MAX_RELEVANCE_HOST_PROJECTION_REVISION:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "relevance projection generation is exhausted"
            )
        reuse_record = promoted_source_generation(
            storage.projections, sealed_route=sealed, source_coordinate=coordinate, storage=storage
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
        return selected, sealed, coordinate, generation, reuse_record, reuse_source_proof

    def _authorization_from_inputs(
        self, *, source, records, inputs, embedding_preplan=None, configuration=None
    ):
        selected, sealed, coordinate, generation, reuse_record, reuse_source_proof = inputs
        preplan = embedding_preplan
        if (
            preplan is None
            or preplan.compatible_promoted_generation is not None
            or reuse_source_proof is not None
        ):
            preplan = self._resolve_embedding_preplan(
                source=source,
                sealed_route=sealed,
                source_coordinate=coordinate,
                generation=generation,
                reuse_record=reuse_record,
                reuse_source_proof=reuse_source_proof,
                **({} if configuration is None else {"configuration": configuration}),
            )
        if configuration is not None and preplan is None:
            return None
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

    def _prepare_record_authorization(
        self,
        record,
        *,
        source_plugin_id,
        embedding_preplan=None,
        observation=None,
        current_request=None,
    ):
        with (
            self._read_storage(current_request=current_request)
            if observation is None
            else nullcontext(observation.storage)
        ) as storage:
            source, records, inputs = self._record_authorization_inputs(
                record,
                source_plugin_id=source_plugin_id,
                storage=storage,
                configuration_reader=None
                if observation is None
                else observation.read_configuration,
            )
        if observation is not None and inputs[-1] is not None:
            return None  # Compatibility needs ordinary preparation outside this observation.
        authorization = self._authorization_from_inputs(
            source=source,
            records=records,
            inputs=inputs,
            embedding_preplan=embedding_preplan,
            configuration=observation,
        )
        if (
            observation is not None
            and authorization is not None
            and (
                authorization.maintenance_authority_scope.digest
                != record.authorization.payload["maintenance_authority_scope_digest"]
            )
        ):
            raise RelevanceHostProjectionRouteDrifted("relevance maintenance scope changed")
        return authorization

    def _record_authorization_inputs(
        self, record, *, source_plugin_id, storage, configuration_reader=None
    ):
        sources, records_by_plugin = self.source_catalogs(
            storage=storage, configuration_reader=configuration_reader
        )
        source = next((s for s in sources if s.source_plugin_id == source_plugin_id), None)
        if source is None:
            raise RelevanceHostProjectionRouteDrifted("relevance source is no longer activated")
        records = records_by_plugin.get(source_plugin_id, ())
        inputs = self._authorization_inputs(
            source=source,
            records=records,
            storage=storage,
            generation=record.authorization.target_generation.generation,
        )
        return source, records, inputs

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
        require_maintenance_authorization: RelevanceHostProjectionMaintenanceAuthorizer,
        require_current_facts: Callable | None = None,
        current_request=None,
    ) -> PreparedRelevanceHostProjection:
        """Recheck host-owned and provider-authored plan facts from current state."""

        def read_current(observation):
            authorization = self._prepare_record_authorization(
                record,
                source_plugin_id=prepared.source.source_plugin_id,
                embedding_preplan=prepared.embedding_preplan,
                observation=observation,
            )
            if authorization is not None and require_current_facts is not None:
                require_current_facts(observation.storage, authorization)
            return authorization

        retained = None
        if self._revalidate_provider_plan is not None and (
            prepared.embedding_preplan.compatible_promoted_generation is None
        ):
            from ..runtime.planner_facts import owned_planning_request

            fixed = owned_planning_request(self, record, prepared, current_request)
            retained = self._revalidate_provider_plan(
                read_authorization=read_current,
                require_maintenance_authorization=require_maintenance_authorization,
                **({} if current_request is None else {"current_request": current_request}),
                **({} if fixed is None else {"planning_request": fixed}),
            )
        if retained is None:
            authorization = self._prepare_record_authorization(
                record,
                source_plugin_id=prepared.source.source_plugin_id,
                embedding_preplan=prepared.embedding_preplan,
                current_request=current_request,
            )
            if require_current_facts is not None:
                with self._read_storage(current_request=current_request) as storage:
                    require_current_facts(storage, authorization)
            current = self.complete_authorization_route(
                authorization=authorization,
                require_maintenance_authorization=require_maintenance_authorization,
            )
            if require_current_facts is not None:
                with self._read_storage(current_request=current_request) as storage:
                    require_current_facts(storage, authorization)
        else:
            current = self._prepare_from_provider_plan(*retained)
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
                storage.source.session, plugin_ids=(sealed_route.provider.provider_plugin_id,)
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


def promoted_source_generation(store, *, sealed_route, source_coordinate, storage=None):
    """Read the latest promoted owner generation, including a previous release route."""
    from ..persistence.projections import ProjectionStorageSession

    identity = dict(
        source_plugin_id=sealed_route.dataset.source_plugin_id,
        source_authority_id=source_coordinate.source_authority_id,
        source_corpus_id=source_coordinate.source_corpus_id,
        provider_id=sealed_route.provider.provider_id,
        provider_plugin_id=sealed_route.provider.provider_plugin_id,
    )
    if type(storage) is ProjectionStorageSession:
        promoted = storage.planning_promoted(**identity)
        if promoted is not NotImplemented:
            return promoted
    return store.get_promoted_for_source(**identity)


__all__ = ("RelevanceHostProjectionPlanner",)
