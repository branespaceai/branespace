"""Production composition for relevance query and host-local maintenance."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.domain_records.catalog import ActivatedDomainRecordType
from branespace.app.services.extensions.management.settings import PluginSettingsSnapshotResult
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
from branespace.app.services.models.embedding.bound_invocations import (
    _PresealedModelEmbeddingChild,
)
from branespace.app.services.models.embedding.bound_types import _scope_from_binding
from branespace.app.services.models.embedding.multimodal_binding import (
    MultimodalEmbeddingTargetBinding,
)
from branespace.app.services.relevance.persistence.authorization import (
    create_query_authorization_ceremony,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.domain_records.projections import DomainRecordCorpusAdvanced
from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsModelSelector,
    PluginSettingsSchemaArtifact,
    ValidatedPluginSettingsDocument,
    validate_plugin_settings_document,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_DOCUMENT_PURPOSE,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
    ModelMultimodalProjectionAuthorityScope,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionBaseGeneration,
    RelevanceHostProjectionRankingDescriptor,
)
from branespace.kernel.domain.relevance.message_source import (
    MESSAGE_SOURCE_AUTHORITY_ID,
    MESSAGE_SOURCE_CORPUS_ID,
    MESSAGE_SOURCE_PLUGIN_ID,
)
from branespace.kernel.ports.relevance.native_vector_layouts import (
    NativeVectorIndexCapability,
    NativeVectorLayoutProvisioner,
    supports_message_text_layout,
)
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginRecord

from ..maintenance.authorization import (
    MaintenanceAuthorizationRead,
    confirm_maintenance_authorization,
)
from ..maintenance.authorization_ceremony import (
    RelevanceMaintenanceAuthorizationCeremony,
)
from ..maintenance.contracts import (
    RelevanceHostProjectionEmbeddingPreplan,
    RelevanceHostProjectionMaintenanceUnavailable,
    RelevanceHostProjectionProviderPlan,
    RelevanceHostProjectionSourceAdvanced,
    RelevanceSettingsReview,
    RelevanceSettingsReviewNeeded,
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
from ..persistence.projections import ProjectionStorageSession, RelevanceProjectionStorage
from ..query.authorization import RelevanceAuthorizationCeremony
from ..query.local_execution import (
    RelevanceHostLocalExecutionUnavailable,
)
from ..query.preparation import ProductionRelevanceQueryService
from ..sources.canonical import is_message_source
from ..sources.coordinates import RelevanceHostLocalSourceCoordinate
from ..sources.routes import ActivatedRelevanceSource, SealedRelevanceRoute
from .context import RelevanceQueryLocalExecutionBinding
from .embedding_authority import require_embedding_grant
from .embedding_plans import ProjectionEmbeddingPlanBindings
from .planner_facts import (
    planner_configuration,
    prepare_provider_plan_request,
    provider_plan,
    read_planner_configuration,
    require_configuration_embedding_grant,
    revalidate_retained_provider_plan,
)
from .projection_compatibility import (
    compatible_projection_binding,
    compatible_promoted_selection,
    selection_reuses_record,
)
from .query_binding import resolve_query_binding

if TYPE_CHECKING:
    from ..sources.compatibility import RelevancePromotedSourceCompatibility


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

    def start(self) -> None:
        self.query_service._settlement_recovery.reconcile_once()
        self.query_service._settlement_recovery.start()
        try:
            self.maintenance_runtime.start()
        except BaseException:
            self.query_service._settlement_recovery.stop()
            raise

    def begin_shutdown(self) -> None:
        self.maintenance_runtime.begin_shutdown()

    def stop(self) -> None:
        try:
            # The next runtime may only mount after the current indexing owner
            # settles. Five seconds of joining is not a provider deadline.
            self.maintenance_runtime.stop(timeout_seconds=None)
        finally:
            self.query_service._settlement_recovery.stop()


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
    binding: ModelEmbeddingOperationBindingContext | MultimodalEmbeddingTargetBinding = field(
        repr=False
    )
    authority_scope: ModelEmbeddingAuthorityScope | ModelMultimodalProjectionAuthorityScope = field(
        repr=False
    )
    compatible_promoted_generation: RelevanceHostProjectionBaseGeneration | None = None
    promoted_source_compatibility: RelevancePromotedSourceCompatibility | None = field(
        default=None, repr=False
    )


class _ProductionRelevanceResolver:
    """Shared exact planner and embedding resolver for one mounted generation."""

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        vault: SecretVault | None,
        native_vector_layouts: NativeVectorLayoutProvisioner | None = None,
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
        self._storage = RelevanceProjectionStorage(self._app_home, mounted_runtime=mounted_runtime)
        self._vault = vault
        self._native_vector_layouts = native_vector_layouts
        self._embedding_bindings = ProjectionEmbeddingPlanBindings()

    @contextmanager
    def planning_scope(self):
        with self._embedding_bindings.scope(reuse_prepared=True):
            yield

    def resolve_embedding_preplan(
        self,
        *,
        source: ActivatedRelevanceSource,
        sealed_route: SealedRelevanceRoute,
        source_coordinate: RelevanceHostLocalSourceCoordinate,
        generation: int,
        reuse_record: RelevanceHostProjectionCoordinationRecord | None = None,
        reuse_source_proof: RelevancePromotedSourceCompatibility | None = None,
        configuration=None,
    ) -> RelevanceHostProjectionEmbeddingPreplan | None:
        """Select and preseal one embedding target without reading source rows."""

        try:
            if source.source_plugin_id != sealed_route.dataset.source_plugin_id:
                raise ValueError
            selected = self._select_embedding(
                sealed_route=sealed_route,
                source_coordinate=source_coordinate,
                generation=generation,
                reuse_record=reuse_record,
                reuse_source_proof=reuse_source_proof,
                configuration=configuration,
            )
            return None if selected is None else self._embedding_preplan(selected)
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
        require_maintenance_authorization: Callable[
            [ProjectionStorageSession | None], MaintenanceAuthorizationRead | None
        ],
    ) -> RelevanceHostProjectionProviderPlan:
        try:
            if source.source_plugin_id != sealed_route.dataset.source_plugin_id:
                raise ValueError
            selected, request, authorization_read = prepare_provider_plan_request(
                self,
                source=source,
                activated_records=activated_records,
                sealed_route=sealed_route,
                source_coordinate=source_coordinate,
                generation=generation,
                embedding_preplan=embedding_preplan,
                require_maintenance_authorization=require_maintenance_authorization,
            )
            confirm_maintenance_authorization(
                authorization_read, lambda: require_maintenance_authorization(None)
            )
            descriptor = self._embedding_bindings.describe_ranking(
                resolver=self, facts=selected.facts, request=request
            )
            return provider_plan(selected, embedding_preplan, descriptor)
        except RelevanceHostProjectionMaintenanceUnavailable:
            raise
        except DomainRecordCorpusAdvanced as error:
            raise RelevanceHostProjectionSourceAdvanced(
                "source corpus advanced during planning"
            ) from error
        except Exception:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "production relevance provider plan is unavailable"
            ) from None

    def revalidate_provider_plan(
        self,
        *,
        read_authorization,
        require_maintenance_authorization,
        current_request=None,
        consume_retained=None,
    ):
        return revalidate_retained_provider_plan(
            self,
            read_authorization=read_authorization,
            require_maintenance_authorization=require_maintenance_authorization,
            current_request=current_request,
            consume_retained=consume_retained,
        )

    def resolve_query_binding(
        self,
        *,
        sealed_route: SealedRelevanceRoute,
        source_coordinate: RelevanceHostLocalSourceCoordinate,
        promoted_record: RelevanceHostProjectionCoordinationRecord,
    ) -> RelevanceQueryLocalExecutionBinding:
        return resolve_query_binding(
            resolver=self,
            sealed_route=sealed_route,
            source_coordinate=source_coordinate,
            promoted_record=promoted_record,
        )

    def _revalidate_ranking(
        self,
        *,
        sealed_route: SealedRelevanceRoute,
        source_coordinate: RelevanceHostLocalSourceCoordinate,
        generation: int,
        expected_descriptor: RelevanceHostProjectionRankingDescriptor,
        expected_target_digest: str,
        expected_binding_digest: str,
        reuse_record: RelevanceHostProjectionCoordinationRecord | None = None,
    ) -> _SelectedEmbedding:
        selected = self._select_embedding(
            sealed_route=sealed_route,
            source_coordinate=source_coordinate,
            generation=generation,
            reuse_record=reuse_record,
        )
        reused_expected_generation = (
            selection_reuses_record(selected, reuse_record)
            and expected_descriptor == reuse_record.ranking_descriptor
            and expected_target_digest
            == reuse_record.authorization.payload["embedding_target_digest"]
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
            # Selection already revalidated this exact immutable recipe against
            # the current provider before attaching its retained-generation proof.
            return selected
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
        storage: ProjectionStorageSession,
    ) -> int:
        if is_message_source(source):
            return storage.source.messages.count() * len(source.semantic_facets)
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
        active_record_counts = storage.source.domain_records.count_active_records_for_declarations(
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
        reuse_record: RelevanceHostProjectionCoordinationRecord | None = None,
        reuse_source_proof: RelevancePromotedSourceCompatibility | None = None,
        configuration=None,
    ) -> _SelectedEmbedding | None:
        retained_only = configuration is not None
        with (
            planner_configuration(self) if configuration is None else nullcontext(configuration)
        ) as configuration:
            facts = self._current_planner_facts(sealed_route, configuration=configuration)
            request = self._base_request(
                phase=RelevanceHostProjectionPlannerPhase.SELECT_EMBEDDING_TARGET,
                sealed_route=sealed_route,
                source_coordinate=source_coordinate,
                generation=generation,
                facts=facts,
                eligible_embedding_targets=facts.eligible_targets,
            )
            if reuse_record is None and reuse_source_proof is None:
                retained = self._embedding_bindings.resolve_selection(
                    resolver=self, facts=facts, request=request, configuration=configuration
                )
                if retained is not None:
                    return retained
            if retained_only:
                return None
            self._embedding_bindings.prepare_resolution(configuration)
        selection = self._invoke_planner(facts.planner, request)
        target = selection.selected_embedding_target
        resolution = self._embedding_bindings.resolve(resolver=self, facts=facts, target=target)
        binding = self._require_binding_matches_target(
            resolution,
            target=target,
            activated_provider=facts.activated_provider,
        )
        selected = _SelectedEmbedding(
            facts=facts,
            planning_key_digest=request.planning_key_digest,
            selection_digest=selection.digest,
            target=target,
            binding=binding,
            authority_scope=_scope_from_binding(binding),
        )
        selected = compatible_promoted_selection(
            resolver=self,
            selected=selected,
            resolution=resolution,
            sealed_route=sealed_route,
            source_coordinate=source_coordinate,
            reuse_record=reuse_record,
            reuse_source_proof=reuse_source_proof,
        )
        with self._embedding_bindings.observe_binding(
            resolver=self, facts=facts, target=target, resolution=resolution
        ) as storage:
            require_embedding_grant(
                binding_digest=selected.binding.digest,
                caller_plugin_id=facts.activated_provider.plugin_id,
                authority_scope=selected.authority_scope,
                compatible_promoted_generation=selected.compatible_promoted_generation,
                storage=self._storage,
                selected=storage,
            )
        if reuse_record is None and reuse_source_proof is None:
            self._embedding_bindings.retain_selection(request, selected)
        return selected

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
            compatible_promoted_generation=selected.compatible_promoted_generation,
            promoted_source_compatibility=selected.promoted_source_compatibility,
        )

    def _revalidate_embedding_preplan(
        self,
        *,
        sealed_route: SealedRelevanceRoute,
        source_coordinate: RelevanceHostLocalSourceCoordinate,
        generation: int,
        embedding_preplan: RelevanceHostProjectionEmbeddingPreplan,
        configuration=None,
    ) -> _SelectedEmbedding | None:
        """Revalidate without substitution; supplied observations cannot call providers."""

        if type(embedding_preplan) is not RelevanceHostProjectionEmbeddingPreplan:
            raise ValueError
        target = embedding_preplan.selected_embedding_target
        child = embedding_preplan.document_embedding_child
        retained_only = configuration is not None
        with (
            planner_configuration(self) if configuration is None else nullcontext(configuration)
        ) as configuration:
            facts = self._current_planner_facts(sealed_route, configuration=configuration)
            request = self._base_request(
                phase=RelevanceHostProjectionPlannerPhase.SELECT_EMBEDDING_TARGET,
                sealed_route=sealed_route,
                source_coordinate=source_coordinate,
                generation=generation,
                facts=facts,
                eligible_embedding_targets=facts.eligible_targets,
            )
            if (
                request.planning_key_digest != embedding_preplan.planning_key_digest
                or facts.activated_provider != embedding_preplan.activated_provider
                or target not in facts.eligible_targets
            ):
                raise ValueError
            resolution = self._embedding_bindings.resolve_retained(
                resolver=self, facts=facts, target=target, configuration=configuration
            )
            if retained_only and (
                resolution is None or embedding_preplan.compatible_promoted_generation is not None
            ):
                return None
            grant_checked = (
                resolution is not None and embedding_preplan.compatible_promoted_generation is None
            )
            if grant_checked:
                require_configuration_embedding_grant(
                    binding_digest=child.binding.digest,
                    caller_plugin_id=facts.activated_provider.plugin_id,
                    authority_scope=child.authority_scope,
                    storage=self._storage,
                    configuration=configuration,
                )
            if resolution is None:
                self._embedding_bindings.prepare_resolution(configuration)
        if resolution is None:
            # Model metadata may invoke a provider; it must run after the
            # selected snapshot closes. This path performs its own fresh checks.
            resolution = self._embedding_bindings.resolve(resolver=self, facts=facts, target=target)
        binding = self._require_binding_matches_target(
            resolution,
            target=target,
            activated_provider=facts.activated_provider,
        )
        if embedding_preplan.compatible_promoted_generation is not None:
            binding = compatible_projection_binding(
                resolver=self,
                runtime_snapshot=facts.runtime_snapshot,
                resolution=resolution,
                expected_vector_space_digest=(
                    embedding_preplan.document_embedding_child.binding.vector_space_digest
                ),
            ).binding
        authority_scope = _scope_from_binding(binding)
        if (
            binding != child.binding
            or binding.payload != child.binding.payload
            or binding.digest != child.binding.digest
            or authority_scope != child.authority_scope
        ):
            raise ValueError
        if not grant_checked:
            with self._embedding_bindings.observe_binding(
                resolver=self, facts=facts, target=target, resolution=resolution
            ) as storage:
                require_embedding_grant(
                    binding_digest=binding.digest,
                    caller_plugin_id=facts.activated_provider.plugin_id,
                    authority_scope=authority_scope,
                    compatible_promoted_generation=embedding_preplan.compatible_promoted_generation,
                    storage=self._storage,
                    selected=storage,
                )
        return _SelectedEmbedding(
            facts=facts,
            planning_key_digest=request.planning_key_digest,
            selection_digest=embedding_preplan.selection_digest,
            target=target,
            binding=child.binding,
            authority_scope=child.authority_scope,
            compatible_promoted_generation=embedding_preplan.compatible_promoted_generation,
            promoted_source_compatibility=embedding_preplan.promoted_source_compatibility,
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
        storage: ProjectionStorageSession | None = None,
    ) -> RelevanceHostProjectionPlannerRequest:
        # Read inert capabilities from the exact mounted storage publication.
        # No second database selection, DDL credential or native session enters
        # the pure provider planner. The request digest binds these observations.
        capabilities = ()
        if (
            self._native_vector_layouts is not None
            and source_coordinate.source_authority_id == MESSAGE_SOURCE_AUTHORITY_ID
            and source_coordinate.source_corpus_id == MESSAGE_SOURCE_CORPUS_ID
            and source_coordinate.facet_set.source_plugin_id == MESSAGE_SOURCE_PLUGIN_ID
            and supports_message_text_layout(source_coordinate.facet_set)
        ):
            if storage is None:
                with self._storage.read() as selected_storage:
                    capabilities = (
                        selected_storage.source.session.message_vectors.native_index_capabilities()
                    )
            else:
                capabilities = storage.source.session.message_vectors.native_index_capabilities()
        if (
            type(capabilities) is not tuple
            or len(capabilities) > 8
            or any(type(value) is not NativeVectorIndexCapability for value in capabilities)
        ):
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "Storage index facts are unavailable."
            )
        supported = tuple(
            value for value in capabilities if value.supports(selected.binding.vector_space)
        )
        if capabilities and not supported:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "The selected embedding space is incompatible with this database's native index profile."
            )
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
            storage_index_capabilities=supported,
            source_item_upper_bound=source_item_upper_bound,
            expected_ranking_descriptor=expected_descriptor,
            retained_vector_space_digest=(
                selected.binding.vector_space_digest
                if selected.compatible_promoted_generation is not None
                else None
            ),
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
        *,
        configuration=None,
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
        activated_provider, artifact, snapshot = read_planner_configuration(
            self, sealed_route, runtime_snapshot, configuration=configuration
        )
        planner = self._planner_facet(
            sealed_route,
            runtime_snapshot=runtime_snapshot,
        )
        if (
            type(artifact) is not PluginSettingsSchemaArtifact
            or type(snapshot) is not PluginSettingsSnapshotResult
        ):
            raise ValueError
        if (
            artifact.plugin_id != activated_provider.plugin_id
            or artifact.plugin_version != activated_provider.version
            or artifact.manifest_digest != activated_provider.manifest_digest
            or snapshot.plugin_id != artifact.plugin_id
        ):
            raise ValueError
        if (
            snapshot.plugin_version != artifact.plugin_version
            or snapshot.manifest_digest != artifact.manifest_digest
        ):
            raise RelevanceSettingsReviewNeeded(
                RelevanceSettingsReview(
                    plugin_id=artifact.plugin_id,
                    saved_version=snapshot.plugin_version,
                    current_version=artifact.plugin_version,
                )
            )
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
            type(binding)
            not in (ModelEmbeddingOperationBindingContext, MultimodalEmbeddingTargetBinding)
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
    native_vector_layouts: NativeVectorLayoutProvisioner | None = None,
    poll_interval_seconds: float = 5.0,
    max_attempts_per_cycle: int = 4,
) -> ProductionRelevanceComposition:
    """Compose one production relevance generation without starting its worker."""

    home = resolve_home(app_home)
    roots = tuple(Path(root).expanduser().resolve() for root in plugin_source_roots)
    resolver = _ProductionRelevanceResolver(
        app_home=home,
        plugin_source_roots=roots,
        mounted_runtime=mounted_runtime,
        vault=vault,
        native_vector_layouts=native_vector_layouts,
    )
    maintenance = create_relevance_host_projection_maintenance_runtime(
        app_home=home,
        plugin_source_roots=roots,
        mounted_runtime=mounted_runtime,
        resolve_embedding_preplan=resolver.resolve_embedding_preplan,
        complete_provider_plan=resolver.complete_provider_plan,
        revalidate_provider_plan=resolver.revalidate_provider_plan,
        vault=vault,
        native_vector_layouts=native_vector_layouts,
        poll_interval_seconds=poll_interval_seconds,
        max_attempts_per_cycle=max_attempts_per_cycle,
        provider_planning_scope=resolver.planning_scope,
        projection_storage=resolver._storage,
    )
    query_service = ProductionRelevanceQueryService(
        app_home=home,
        plugin_source_roots=roots,
        mounted_runtime=mounted_runtime,
        resolve_host_local_execution_binding=resolver.resolve_query_binding,
        host_local_maintenance_pending=maintenance.incremental_maintenance_pending,
        vault=vault,
    )
    ceremony = create_query_authorization_ceremony(query_service)
    maintenance_authorization_ceremony = RelevanceMaintenanceAuthorizationCeremony(
        app_home=home,
        planner=RelevanceHostProjectionPlanner(
            app_home=home,
            plugin_source_roots=roots,
            mounted_runtime=mounted_runtime,
            resolve_embedding_preplan=resolver.resolve_embedding_preplan,
            complete_provider_plan=resolver.complete_provider_plan,
            revalidate_provider_plan=resolver.revalidate_provider_plan,
            projection_storage=resolver._storage,
        ),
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
