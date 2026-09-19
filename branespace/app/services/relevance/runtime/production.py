"""Production composition for relevance query and host-local maintenance."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.extensions.domain_records.catalog import ActivatedDomainRecordType
from branespace.app.services.extensions.management.lifecycle.queries import (
    activation_statuses_for_home,
    lifecycle_records_for_home,
)
from branespace.app.services.extensions.management.settings import (
    PluginSettingsInspectResult,
    PluginSettingsSnapshotResult,
    get_plugin_settings,
)
from branespace.app.services.extensions.management.settings.commands import (
    resolve_activated_plugin_settings_schema,
)
from branespace.app.services.extensions.runtime.facets.model_embedding_artifact_facets import (
    ModelEmbeddingProviderRuntimeArtifactFacet,
)
from branespace.app.services.extensions.runtime.facets.relevance_projection_planner_facets import (
    RELEVANCE_HOST_PROJECTION_PLANNER_FACET_ID,
    RelevanceHostProjectionPlannerRuntimeFacet,
)
from branespace.app.services.extensions.runtime.loading.queries import PluginRuntimeLoadingResult
from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
from branespace.app.services.models.embedding.binding_evidence import (
    ModelEmbeddingBindingResolution,
    ModelEmbeddingOperationBindingContext,
)
from branespace.app.services.models.embedding.bindings import (
    resolve_model_embedding_binding,
)
from branespace.app.services.models.embedding.bound_invocations import (
    _PresealedModelEmbeddingChild,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    DatabaseSessionFactory,
    SQLiteDatabaseSessionFactory,
    database_path,
)
from branespace.data_layer.sqlite.extensions.domain_records.store import (
    SQLiteDomainRecordProjectionStore,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    ScopedPermissionGrantReadError,
    read_scoped_permission_grant_snapshot,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsModelSelector,
    PluginSettingsSchemaArtifact,
    ValidatedPluginSettingsDocument,
    validate_plugin_settings_document,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_DOCUMENT_PURPOSE,
    MODEL_EMBED_QUERY_PURPOSE,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionRankingDescriptor,
)
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
    currently_activated_plugin_manifests,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginRecord

from ..maintenance.authorization import (
    build_relevance_host_projection_maintenance_authority_scope,
    require_relevance_host_projection_maintenance_authorization,
)
from ..maintenance.authorization_ceremony import (
    RelevanceMaintenanceAuthorizationCeremony,
)
from ..maintenance.contracts import (
    RelevanceHostProjectionEmbeddingPreplan,
    RelevanceHostProjectionMaintenanceUnavailable,
    RelevanceHostProjectionProviderPlan,
    _canonical_digest,
)
from ..maintenance.materialization import records_for_relevance_facet
from ..maintenance.planner_protocol import (
    MAX_RELEVANCE_HOST_PROJECTION_SOURCE_ITEMS,
    RelevanceHostProjectionEmbeddingTarget,
    RelevanceHostProjectionPlannerPhase,
    RelevanceHostProjectionPlannerRequest,
    RelevanceHostProjectionPlannerResponse,
)
from ..maintenance.planning import RelevanceHostProjectionPlanner
from ..maintenance.runtime import (
    RelevanceHostProjectionMaintenanceRuntime,
    create_relevance_host_projection_maintenance_runtime,
)
from ..query.authorization import RelevanceAuthorizationCeremony
from ..query.local_execution import (
    RelevanceHostLocalExecutionUnavailable,
    prepare_relevance_host_local_query_execution_binding,
)
from ..query.preparation import ProductionRelevanceQueryService
from ..sources.canonical import canonical_source_changes, is_message_source
from ..sources.coordinates import RelevanceHostLocalSourceCoordinate
from ..sources.routes import ActivatedRelevanceSource, SealedRelevanceRoute
from .context import RelevanceQueryLocalExecutionBinding


@dataclass(frozen=True, slots=True, repr=False)
class ProductionRelevanceComposition:
    """One server generation's query, ceremony, and maintenance services."""

    query_service: ProductionRelevanceQueryService = field(repr=False)
    authorization_ceremony: RelevanceAuthorizationCeremony = field(repr=False)
    maintenance_authorization_ceremony: RelevanceMaintenanceAuthorizationCeremony = field(
        repr=False
    )
    maintenance_runtime: RelevanceHostProjectionMaintenanceRuntime = field(repr=False)

    def __post_init__(self) -> None:
        if (
            type(self.query_service) is not ProductionRelevanceQueryService
            or type(self.authorization_ceremony) is not RelevanceAuthorizationCeremony
            or type(self.maintenance_authorization_ceremony)
            is not RelevanceMaintenanceAuthorizationCeremony
            or type(self.maintenance_runtime) is not RelevanceHostProjectionMaintenanceRuntime
        ):
            raise ValueError("production relevance composition is unavailable")


@dataclass(frozen=True, slots=True, repr=False)
class _CurrentPlannerFacts:
    runtime_snapshot: PluginRuntimeLoadingResult = field(repr=False)
    activated_provider: ActivatedPluginManifest = field(repr=False)
    planner: RelevanceHostProjectionPlannerRuntimeFacet = field(repr=False)
    settings_revision: str
    settings_digest: str
    validated_settings: Mapping[str, Any] = field(repr=False)
    eligible_targets: tuple[RelevanceHostProjectionEmbeddingTarget, ...] = field(repr=False)


@dataclass(frozen=True, slots=True, repr=False)
class _SelectedEmbedding:
    facts: _CurrentPlannerFacts = field(repr=False)
    planning_key_digest: str
    selection_digest: str
    target: RelevanceHostProjectionEmbeddingTarget
    binding: ModelEmbeddingOperationBindingContext = field(repr=False)
    authority_scope: ModelEmbeddingAuthorityScope = field(repr=False)


class _ProductionRelevanceResolver:
    """Shared exact planner and embedding resolver for one mounted generation."""

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        database_sessions: DatabaseSessionFactory,
        vault: SecretVault | None,
    ) -> None:
        self._app_home = resolve_home(app_home)
        self._plugin_source_roots = tuple(
            Path(root).expanduser().resolve() for root in plugin_source_roots
        )
        if type(mounted_runtime) is not MountedPluginRuntime or (
            mounted_runtime.loading_result_for_host(
                app_home=self._app_home,
                source_roots=self._plugin_source_roots,
            )
            is None
        ):
            raise ValueError("production relevance resolver is unavailable")
        self._mounted_runtime = mounted_runtime
        self._database_sessions = database_sessions
        self._vault = vault

    def resolve_embedding_preplan(
        self,
        *,
        source: ActivatedRelevanceSource,
        sealed_route: SealedRelevanceRoute,
        source_coordinate: RelevanceHostLocalSourceCoordinate,
        generation: int,
    ) -> RelevanceHostProjectionEmbeddingPreplan:
        """Select and preseal one embedding target without reading source rows."""

        try:
            if source.source_plugin_id != sealed_route.dataset.source_plugin_id:
                raise ValueError
            selected = self._select_embedding(
                sealed_route=sealed_route,
                source_coordinate=source_coordinate,
                generation=generation,
            )
            return self._embedding_preplan(selected)
        except RelevanceHostProjectionMaintenanceUnavailable:
            raise
        except Exception:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "production relevance embedding preplan is unavailable"
            ) from None

    def complete_provider_plan(
        self,
        *,
        source: ActivatedRelevanceSource,
        activated_records: tuple[ActivatedDomainRecordType, ...],
        sealed_route: SealedRelevanceRoute,
        source_coordinate: RelevanceHostLocalSourceCoordinate,
        generation: int,
        embedding_preplan: RelevanceHostProjectionEmbeddingPreplan,
        require_maintenance_authorization: Callable[[], None],
    ) -> RelevanceHostProjectionProviderPlan:
        try:
            if source.source_plugin_id != sealed_route.dataset.source_plugin_id:
                raise ValueError
            selected = self._revalidate_embedding_preplan(
                sealed_route=sealed_route,
                source_coordinate=source_coordinate,
                generation=generation,
                embedding_preplan=embedding_preplan,
            )
            require_maintenance_authorization()
            source_item_upper_bound = self._source_item_upper_bound(
                source=source,
                activated_records=activated_records,
                source_coordinate=source_coordinate,
            )
            require_maintenance_authorization()
            request = self._ranking_request(
                phase=RelevanceHostProjectionPlannerPhase.DESCRIBE_RANKING,
                sealed_route=sealed_route,
                source_coordinate=source_coordinate,
                generation=generation,
                selected=selected,
                source_item_upper_bound=source_item_upper_bound,
            )
            response = self._invoke_planner(selected.facts.planner, request)
            descriptor = response.ranking_descriptor
            if type(descriptor) is not RelevanceHostProjectionRankingDescriptor:
                raise ValueError
            return RelevanceHostProjectionProviderPlan(
                activated_provider=selected.facts.activated_provider,
                ranking_descriptor=descriptor,
                embedding_target_digest=selected.target.digest,
                embedding_binding_digest=selected.binding.digest,
                document_embedding_child=embedding_preplan.document_embedding_child,
            )
        except RelevanceHostProjectionMaintenanceUnavailable:
            raise
        except Exception:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "production relevance provider plan is unavailable"
            ) from None

    def resolve_query_binding(
        self,
        *,
        sealed_route: SealedRelevanceRoute,
        source_coordinate: RelevanceHostLocalSourceCoordinate,
        promoted_record: RelevanceHostProjectionCoordinationRecord,
    ) -> RelevanceQueryLocalExecutionBinding:
        try:
            generation = promoted_record.authorization.target_generation.generation
            expected_descriptor = promoted_record.ranking_descriptor
            expected_target_digest = promoted_record.authorization.payload[
                "embedding_target_digest"
            ]
            expected_binding_digest = promoted_record.authorization.payload[
                "embedding_binding_digest"
            ]
            selected = self._revalidate_ranking(
                sealed_route=sealed_route,
                source_coordinate=source_coordinate,
                generation=generation,
                expected_descriptor=expected_descriptor,
                expected_target_digest=expected_target_digest,
                expected_binding_digest=expected_binding_digest,
            )
            maintenance_preplan = self._embedding_preplan(selected)
            maintenance_scope = build_relevance_host_projection_maintenance_authority_scope(
                sealed_route=sealed_route,
                source_coordinate=source_coordinate,
                provider_plan=maintenance_preplan,
            )
            source_coordinate = replace(
                source_coordinate,
                maintenance_authority_scope_digest=maintenance_scope.digest,
            )
            require_relevance_host_projection_maintenance_authorization(
                app_home=self._app_home,
                authority_scope=maintenance_scope,
            )
            query_child = _PresealedModelEmbeddingChild(
                binding=selected.binding,
                authority_scope=selected.authority_scope,
                purpose=MODEL_EMBED_QUERY_PURPOSE,
            )

            def revalidate_operation_authority() -> None:
                require_relevance_host_projection_maintenance_authorization(
                    app_home=self._app_home,
                    authority_scope=maintenance_scope,
                )

            def revalidate_release_currentness() -> None:
                current = self._revalidate_ranking(
                    sealed_route=sealed_route,
                    source_coordinate=source_coordinate,
                    generation=generation,
                    expected_descriptor=expected_descriptor,
                    expected_target_digest=expected_target_digest,
                    expected_binding_digest=expected_binding_digest,
                )
                current_preplan = self._embedding_preplan(current)
                current_scope = build_relevance_host_projection_maintenance_authority_scope(
                    sealed_route=sealed_route,
                    source_coordinate=source_coordinate,
                    provider_plan=current_preplan,
                )
                if (
                    current.facts.activated_provider != selected.facts.activated_provider
                    or current.target != selected.target
                    or current.binding != selected.binding
                    or current.binding.payload != selected.binding.payload
                    or current.binding.digest != selected.binding.digest
                    or current.authority_scope != selected.authority_scope
                    or current_scope != maintenance_scope
                    or current_scope.payload != maintenance_scope.payload
                ):
                    raise RelevanceHostLocalExecutionUnavailable(
                        "host-local relevance query plan is no longer current."
                    )
                require_relevance_host_projection_maintenance_authorization(
                    app_home=self._app_home,
                    authority_scope=current_scope,
                )

            return prepare_relevance_host_local_query_execution_binding(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                activated_provider=selected.facts.activated_provider,
                sealed_route=sealed_route,
                source_coordinate=source_coordinate,
                promoted_projection=promoted_record,
                embedding_child=query_child,
                revalidate_operation_authority=revalidate_operation_authority,
                revalidate_release_currentness=revalidate_release_currentness,
                vault=self._vault,
            )
        except RelevanceHostLocalExecutionUnavailable:
            raise
        except Exception:
            raise RelevanceHostLocalExecutionUnavailable(
                "production host-local relevance query binding is unavailable."
            ) from None

    def _revalidate_ranking(
        self,
        *,
        sealed_route: SealedRelevanceRoute,
        source_coordinate: RelevanceHostLocalSourceCoordinate,
        generation: int,
        expected_descriptor: RelevanceHostProjectionRankingDescriptor,
        expected_target_digest: str,
        expected_binding_digest: str,
    ) -> _SelectedEmbedding:
        selected = self._select_embedding(
            sealed_route=sealed_route,
            source_coordinate=source_coordinate,
            generation=generation,
        )
        if (
            selected.target.digest != expected_target_digest
            or selected.binding.digest != expected_binding_digest
        ):
            raise RelevanceHostLocalExecutionUnavailable(
                "promoted relevance embedding target is no longer current."
            )
        request = self._ranking_request(
            phase=RelevanceHostProjectionPlannerPhase.REVALIDATE_RANKING,
            sealed_route=sealed_route,
            source_coordinate=source_coordinate,
            generation=generation,
            selected=selected,
            expected_descriptor=expected_descriptor,
        )
        response = self._invoke_planner(selected.facts.planner, request)
        if response.ranking_descriptor != expected_descriptor:
            raise RelevanceHostLocalExecutionUnavailable(
                "promoted relevance ranking is no longer current."
            )
        return selected

    def _source_item_upper_bound(
        self,
        *,
        source: ActivatedRelevanceSource,
        activated_records: tuple[ActivatedDomainRecordType, ...],
        source_coordinate: RelevanceHostLocalSourceCoordinate,
    ) -> int:
        if is_message_source(source):
            with self._database_sessions.readonly() as connection:
                return canonical_source_changes(connection, source).count()
        if (
            type(source) is not ActivatedRelevanceSource
            or type(activated_records) is not tuple
            or not activated_records
            or not all(
                type(record) is ActivatedDomainRecordType
                and record.declaring_plugin_id == source.source_plugin_id
                for record in activated_records
            )
            or not source.semantic_facets
            or type(source_coordinate) is not RelevanceHostLocalSourceCoordinate
            or source_coordinate.facet_set.source_plugin_id != source.source_plugin_id
        ):
            raise ValueError
        multiplicities: dict[tuple[str, str], int] = {}
        for facet in source.semantic_facets:
            matching_records = records_for_relevance_facet(activated_records, facet)
            if len(matching_records) != 1:
                raise ValueError
            record = matching_records[0]
            identity = (record.declaration.record_type_id, record.declaration_digest)
            multiplicities[identity] = multiplicities.get(identity, 0) + 1
        identities = tuple(sorted(multiplicities))
        with self._database_sessions.readonly() as connection:
            active_record_counts = SQLiteDomainRecordProjectionStore(
                connection
            ).count_active_records_for_declarations(
                declaring_plugin_id=source.source_plugin_id,
                declaration_identities=identities,
                expected_corpus_revision=source_coordinate.corpus_revision,
            )
        upper_bound = sum(
            count * multiplicities[identity]
            for identity, count in zip(identities, active_record_counts, strict=True)
        )
        if upper_bound > MAX_RELEVANCE_HOST_PROJECTION_SOURCE_ITEMS:
            raise ValueError
        return upper_bound

    def _select_embedding(
        self,
        *,
        sealed_route: SealedRelevanceRoute,
        source_coordinate: RelevanceHostLocalSourceCoordinate,
        generation: int,
    ) -> _SelectedEmbedding:
        facts = self._current_planner_facts(sealed_route)
        request = self._base_request(
            phase=RelevanceHostProjectionPlannerPhase.SELECT_EMBEDDING_TARGET,
            sealed_route=sealed_route,
            source_coordinate=source_coordinate,
            generation=generation,
            facts=facts,
            eligible_embedding_targets=facts.eligible_targets,
        )
        selection = self._invoke_planner(facts.planner, request)
        target = selection.selected_embedding_target
        resolution = resolve_model_embedding_binding(
            home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            runtime_snapshot=facts.runtime_snapshot,
            caller_plugin_id=facts.activated_provider.plugin_id,
            provider_id=target.provider_id,
            model_id=target.model_id,
        )
        binding = self._require_binding_matches_target(
            resolution,
            target=target,
            activated_provider=facts.activated_provider,
        )
        authority_scope = ModelEmbeddingAuthorityScope.from_parts(
            provider_id=binding.provider_id,
            provider_plugin_id=binding.provider_plugin_id,
            provider_class=binding.provider_class,
            model_id=binding.model_id,
            vector_space_digest=binding.vector_space_digest,
            data_egress_class=binding.data_egress_class,
            connection_type_id=binding.connection_type_id,
        )
        self._require_active_embedding_grant(
            caller_plugin_id=facts.activated_provider.plugin_id,
            authority_scope=authority_scope,
        )
        return _SelectedEmbedding(
            facts=facts,
            planning_key_digest=request.planning_key_digest,
            selection_digest=selection.digest,
            target=target,
            binding=binding,
            authority_scope=authority_scope,
        )

    @staticmethod
    def _embedding_preplan(
        selected: _SelectedEmbedding,
    ) -> RelevanceHostProjectionEmbeddingPreplan:
        return RelevanceHostProjectionEmbeddingPreplan(
            activated_provider=selected.facts.activated_provider,
            planning_key_digest=selected.planning_key_digest,
            selection_digest=selected.selection_digest,
            selected_embedding_target=selected.target,
            document_embedding_child=_PresealedModelEmbeddingChild(
                binding=selected.binding,
                authority_scope=selected.authority_scope,
                purpose=MODEL_EMBED_DOCUMENT_PURPOSE,
            ),
        )

    def _revalidate_embedding_preplan(
        self,
        *,
        sealed_route: SealedRelevanceRoute,
        source_coordinate: RelevanceHostLocalSourceCoordinate,
        generation: int,
        embedding_preplan: RelevanceHostProjectionEmbeddingPreplan,
    ) -> _SelectedEmbedding:
        """Revalidate, but never repeat or substitute, the target selection."""

        if type(embedding_preplan) is not RelevanceHostProjectionEmbeddingPreplan:
            raise ValueError
        facts = self._current_planner_facts(sealed_route)
        request = self._base_request(
            phase=RelevanceHostProjectionPlannerPhase.SELECT_EMBEDDING_TARGET,
            sealed_route=sealed_route,
            source_coordinate=source_coordinate,
            generation=generation,
            facts=facts,
            eligible_embedding_targets=facts.eligible_targets,
        )
        target = embedding_preplan.selected_embedding_target
        if (
            request.planning_key_digest != embedding_preplan.planning_key_digest
            or facts.activated_provider != embedding_preplan.activated_provider
            or target not in facts.eligible_targets
        ):
            raise ValueError
        resolution = resolve_model_embedding_binding(
            home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            runtime_snapshot=facts.runtime_snapshot,
            caller_plugin_id=facts.activated_provider.plugin_id,
            provider_id=target.provider_id,
            model_id=target.model_id,
        )
        binding = self._require_binding_matches_target(
            resolution,
            target=target,
            activated_provider=facts.activated_provider,
        )
        authority_scope = ModelEmbeddingAuthorityScope.from_parts(
            provider_id=binding.provider_id,
            provider_plugin_id=binding.provider_plugin_id,
            provider_class=binding.provider_class,
            model_id=binding.model_id,
            vector_space_digest=binding.vector_space_digest,
            data_egress_class=binding.data_egress_class,
            connection_type_id=binding.connection_type_id,
        )
        child = embedding_preplan.document_embedding_child
        if (
            binding != child.binding
            or binding.payload != child.binding.payload
            or binding.digest != child.binding.digest
            or authority_scope != child.authority_scope
        ):
            raise ValueError
        self._require_active_embedding_grant(
            caller_plugin_id=facts.activated_provider.plugin_id,
            authority_scope=authority_scope,
        )
        return _SelectedEmbedding(
            facts=facts,
            planning_key_digest=request.planning_key_digest,
            selection_digest=embedding_preplan.selection_digest,
            target=target,
            binding=child.binding,
            authority_scope=child.authority_scope,
        )

    def _ranking_request(
        self,
        *,
        phase: RelevanceHostProjectionPlannerPhase,
        sealed_route: SealedRelevanceRoute,
        source_coordinate: RelevanceHostLocalSourceCoordinate,
        generation: int,
        selected: _SelectedEmbedding,
        source_item_upper_bound: int | None = None,
        expected_descriptor: RelevanceHostProjectionRankingDescriptor | None = None,
    ) -> RelevanceHostProjectionPlannerRequest:
        return self._base_request(
            phase=phase,
            sealed_route=sealed_route,
            source_coordinate=source_coordinate,
            generation=generation,
            facts=selected.facts,
            selection_digest=selected.selection_digest,
            selected_embedding_target=selected.target,
            embedding_binding_digest=selected.binding.digest,
            vector_space=selected.binding.vector_space,
            source_item_upper_bound=source_item_upper_bound,
            expected_ranking_descriptor=expected_descriptor,
        )

    @staticmethod
    def _base_request(
        *,
        phase: RelevanceHostProjectionPlannerPhase,
        sealed_route: SealedRelevanceRoute,
        source_coordinate: RelevanceHostLocalSourceCoordinate,
        generation: int,
        facts: _CurrentPlannerFacts,
        **phase_fields: Any,
    ) -> RelevanceHostProjectionPlannerRequest:
        return RelevanceHostProjectionPlannerRequest(
            phase=phase,
            operation_route_digest=sealed_route.operation_route_digest,
            maintenance_route_digest=source_coordinate.maintenance_route_digest(sealed_route),
            generation=generation,
            source_plugin_id=sealed_route.dataset.source_plugin_id,
            source_authority_id=source_coordinate.source_authority_id,
            source_corpus_id=source_coordinate.source_corpus_id,
            semantic_facet_set_digest=(sealed_route.dataset.semantic_facet_declaration_set_digest),
            provider_id=sealed_route.provider.provider_id,
            provider_plugin_id=sealed_route.provider.provider_plugin_id,
            provider_plugin_version=sealed_route.provider.provider_plugin_version,
            activated_manifest_digest=sealed_route.provider.provider_manifest_digest,
            runtime_artifact_revision=(sealed_route.provider.provider_runtime_artifact_revision),
            provider_artifact_digest=(sealed_route.provider.provider_runtime_artifact_digest),
            route_support_digest=facts.planner.route_support_digest,
            settings_revision=facts.settings_revision,
            settings_digest=facts.settings_digest,
            validated_settings=facts.validated_settings,
            **phase_fields,
        )

    def _current_planner_facts(
        self,
        sealed_route: SealedRelevanceRoute,
    ) -> _CurrentPlannerFacts:
        runtime_snapshot = self._mounted_runtime.loading_result_for_host(
            app_home=self._app_home,
            source_roots=self._plugin_source_roots,
        )
        if (
            type(runtime_snapshot) is not PluginRuntimeLoadingResult
            or runtime_snapshot is not self._mounted_runtime.loading_result
        ):
            raise ValueError
        activated_provider = self._activated_provider(
            sealed_route,
            runtime_snapshot=runtime_snapshot,
        )
        planner = self._planner_facet(
            sealed_route,
            runtime_snapshot=runtime_snapshot,
        )
        artifact = resolve_activated_plugin_settings_schema(
            home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            plugin_id=activated_provider.plugin_id,
        )
        inspection = get_plugin_settings(
            home=self._app_home,
            plugin_id=activated_provider.plugin_id,
        )
        if (
            type(artifact) is not PluginSettingsSchemaArtifact
            or type(inspection) is not PluginSettingsInspectResult
            or type(inspection.snapshot) is not PluginSettingsSnapshotResult
        ):
            raise ValueError
        snapshot = inspection.snapshot
        if (
            artifact.plugin_id != activated_provider.plugin_id
            or artifact.plugin_version != activated_provider.version
            or artifact.manifest_digest != activated_provider.manifest_digest
            or snapshot.plugin_id != artifact.plugin_id
            or snapshot.plugin_version != artifact.plugin_version
            or snapshot.manifest_digest != artifact.manifest_digest
        ):
            raise ValueError
        document = validate_plugin_settings_document(snapshot.settings, artifact.schema)
        targets = self._eligible_embedding_targets(
            document,
            runtime_snapshot=runtime_snapshot,
        )
        return _CurrentPlannerFacts(
            runtime_snapshot=runtime_snapshot,
            activated_provider=activated_provider,
            planner=planner,
            settings_revision=snapshot.revision,
            settings_digest=_canonical_digest(document.settings),
            validated_settings=document.settings,
            eligible_targets=targets,
        )

    def _activated_provider(
        self,
        sealed_route: SealedRelevanceRoute,
        *,
        runtime_snapshot: PluginRuntimeLoadingResult,
    ) -> ActivatedPluginManifest:
        discovery = discover_source_plugins(self._plugin_source_roots)
        lifecycle_records, lifecycle_error = lifecycle_records_for_home(self._app_home)
        activation_statuses, activation_error = activation_statuses_for_home(self._app_home)
        if lifecycle_error is not None or activation_error is not None:
            raise ValueError
        provider = sealed_route.provider
        matches = tuple(
            activated
            for activated in currently_activated_plugin_manifests(
                lifecycle_records=lifecycle_records,
                activation_candidates=discover_activation_manifest_candidates(discovery),
                activation_statuses=activation_statuses,
            )
            if activated.plugin_id == provider.provider_plugin_id
            and activated.version == provider.provider_plugin_version
            and activated.manifest_digest == provider.provider_manifest_digest
            and activated.runtime_artifact_revision == provider.provider_runtime_artifact_revision
        )
        if len(matches) != 1:
            raise ValueError
        activated = matches[0]
        runtime_matches = tuple(
            identity
            for identity in runtime_snapshot.activated_manifest_digests
            if identity.plugin_id == activated.plugin_id
            and identity.manifest_digest == activated.manifest_digest
            and identity.runtime_artifact_revision == activated.runtime_artifact_revision
        )
        if len(runtime_matches) != 1:
            raise ValueError
        return activated

    @staticmethod
    def _planner_facet(
        sealed_route: SealedRelevanceRoute,
        *,
        runtime_snapshot: PluginRuntimeLoadingResult,
    ) -> RelevanceHostProjectionPlannerRuntimeFacet:
        provider = sealed_route.provider
        matches = tuple(
            facet
            for facet in runtime_snapshot.relevance_host_projection_planner_runtime_facets
            if type(facet) is RelevanceHostProjectionPlannerRuntimeFacet
            and facet.facet_id == RELEVANCE_HOST_PROJECTION_PLANNER_FACET_ID
            and facet.provider_id == provider.provider_id
            and facet.provider_plugin_id == provider.provider_plugin_id
            and facet.provider_plugin_version == provider.provider_plugin_version
            and facet.activated_manifest_digest == provider.provider_manifest_digest
            and facet.runtime_artifact_revision == provider.provider_runtime_artifact_revision
            and facet.provider_artifact_digest == provider.provider_runtime_artifact_digest
            and facet.route_support is sealed_route._runtime_custody.support
        )
        if len(matches) != 1:
            raise ValueError
        return matches[0]

    def _eligible_embedding_targets(
        self,
        document: ValidatedPluginSettingsDocument,
        *,
        runtime_snapshot: PluginRuntimeLoadingResult,
    ) -> tuple[RelevanceHostProjectionEmbeddingTarget, ...]:
        targets: dict[str, RelevanceHostProjectionEmbeddingTarget] = {}
        source_records = discover_source_plugins(self._plugin_source_roots).records
        selectors = tuple(
            selector
            for selector in document.model_selectors
            if type(selector) is PluginSettingsModelSelector
            and selector.capability_name == MODEL_EMBED_CAPABILITY_NAME
        )
        for selector in selectors:
            facets = tuple(
                facet
                for facet in runtime_snapshot.model_embedding_runtime_artifact_facets
                if type(facet) is ModelEmbeddingProviderRuntimeArtifactFacet
                and facet.provider_id == selector.provider_id
            )
            if len(facets) > 1:
                raise ValueError
            if not facets:
                continue
            facet = facets[0]
            target = RelevanceHostProjectionEmbeddingTarget(
                provider_id=facet.provider_id,
                provider_plugin_id=facet.provider_plugin_id,
                provider_plugin_version=self._embedding_provider_version(
                    runtime_snapshot,
                    source_records=source_records,
                    provider_plugin_id=facet.provider_plugin_id,
                    manifest_digest=facet.activated_manifest_digest,
                    runtime_artifact_revision=facet.runtime_artifact_revision,
                ),
                provider_manifest_digest=facet.activated_manifest_digest,
                provider_runtime_artifact_revision=facet.runtime_artifact_revision,
                provider_artifact_digest=facet.provider_artifact_digest,
                model_id=selector.model_id,
            )
            targets[target.digest] = target
        return tuple(targets[digest] for digest in sorted(targets))

    def _embedding_provider_version(
        self,
        runtime_snapshot: PluginRuntimeLoadingResult,
        *,
        source_records: tuple[SourcePluginRecord, ...],
        provider_plugin_id: str,
        manifest_digest: str,
        runtime_artifact_revision: str,
    ) -> str:
        activations = tuple(
            activation
            for activation in runtime_snapshot.activated_manifest_digests
            if activation.plugin_id == provider_plugin_id
            and activation.manifest_digest == manifest_digest
            and activation.runtime_artifact_revision == runtime_artifact_revision
        )
        records = tuple(
            record
            for record in source_records
            if record.manifest.id == provider_plugin_id
            and manifest_contract_digest(record.manifest) == manifest_digest
        )
        if len(activations) != 1 or len(records) != 1:
            raise ValueError
        return records[0].manifest.version

    @staticmethod
    def _require_binding_matches_target(
        resolution: ModelEmbeddingBindingResolution,
        *,
        target: RelevanceHostProjectionEmbeddingTarget,
        activated_provider: ActivatedPluginManifest,
    ) -> ModelEmbeddingOperationBindingContext:
        if type(resolution) is not ModelEmbeddingBindingResolution:
            raise ValueError
        binding = resolution.binding
        vector = binding.vector_space.payload
        if (
            type(binding) is not ModelEmbeddingOperationBindingContext
            or binding.caller_plugin_id != activated_provider.plugin_id
            or binding.caller_activated_manifest_digest != activated_provider.manifest_digest
            or binding.provider_id != target.provider_id
            or binding.provider_plugin_id != target.provider_plugin_id
            or binding.provider_activated_manifest_digest != target.provider_manifest_digest
            or binding.provider_runtime_artifact_revision
            != target.provider_runtime_artifact_revision
            or binding.model_id != target.model_id
            or vector["provider_artifact_digest"] != target.provider_artifact_digest
        ):
            raise ValueError
        return binding

    def _require_active_embedding_grant(
        self,
        *,
        caller_plugin_id: str,
        authority_scope: ModelEmbeddingAuthorityScope,
    ) -> None:
        grant = ScopedPermissionGrant(
            caller_plugin_id=caller_plugin_id,
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
            risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=authority_scope.schema_id,
            authority_scope_digest=authority_scope.digest,
        )
        try:
            records = read_scoped_permission_grant_snapshot(
                database_path(self._app_home),
                grants=(grant,),
            )
        except ScopedPermissionGrantReadError:
            raise ValueError from None
        if len(records) != 1:
            raise ValueError
        record = records[0]
        if (
            type(record) is not ScopedPermissionGrantRecord
            or record.status is not ScopedPermissionGrantStatus.ACTIVE
            or record.to_grant() != grant
            or record.authority_scope != authority_scope.payload
            or record.authority_scope_digest != authority_scope.digest
        ):
            raise ValueError

    def _invoke_planner(
        self,
        planner: RelevanceHostProjectionPlannerRuntimeFacet,
        request: RelevanceHostProjectionPlannerRequest,
    ) -> RelevanceHostProjectionPlannerResponse:
        scope = self._mounted_runtime.open_operation_scope()
        try:
            response = scope._run_while_active(lambda: planner.invoke(request))
        finally:
            scope.revoke()
        if type(response) is not RelevanceHostProjectionPlannerResponse:
            raise ValueError
        return response


def create_production_relevance_composition(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    vault: SecretVault | None = None,
    poll_interval_seconds: float = 5.0,
    max_attempts_per_cycle: int = 4,
) -> ProductionRelevanceComposition:
    """Compose one production relevance generation without starting its worker."""

    home = resolve_home(app_home)
    roots = tuple(Path(root).expanduser().resolve() for root in plugin_source_roots)
    database_sessions = SQLiteDatabaseSessionFactory(database_path(home))
    resolver = _ProductionRelevanceResolver(
        app_home=home,
        plugin_source_roots=roots,
        mounted_runtime=mounted_runtime,
        database_sessions=database_sessions,
        vault=vault,
    )
    query_service = ProductionRelevanceQueryService(
        app_home=home,
        plugin_source_roots=roots,
        mounted_runtime=mounted_runtime,
        database_sessions=database_sessions,
        resolve_host_local_execution_binding=resolver.resolve_query_binding,
        vault=vault,
    )
    ceremony = RelevanceAuthorizationCeremony(
        app_home=home,
        inspector=query_service,
        database_sessions=database_sessions,
    )
    maintenance_authorization_ceremony = RelevanceMaintenanceAuthorizationCeremony(
        app_home=home,
        database_sessions=database_sessions,
        planner=RelevanceHostProjectionPlanner(
            app_home=home,
            plugin_source_roots=roots,
            mounted_runtime=mounted_runtime,
            database_sessions=database_sessions,
            resolve_embedding_preplan=resolver.resolve_embedding_preplan,
            complete_provider_plan=resolver.complete_provider_plan,
        ),
    )
    maintenance = create_relevance_host_projection_maintenance_runtime(
        app_home=home,
        plugin_source_roots=roots,
        mounted_runtime=mounted_runtime,
        database_sessions=database_sessions,
        resolve_embedding_preplan=resolver.resolve_embedding_preplan,
        complete_provider_plan=resolver.complete_provider_plan,
        vault=vault,
        poll_interval_seconds=poll_interval_seconds,
        max_attempts_per_cycle=max_attempts_per_cycle,
    )
    return ProductionRelevanceComposition(
        query_service=query_service,
        authorization_ceremony=ceremony,
        maintenance_authorization_ceremony=maintenance_authorization_ceremony,
        maintenance_runtime=maintenance,
    )


__all__ = (
    "ProductionRelevanceComposition",
    "create_production_relevance_composition",
)
