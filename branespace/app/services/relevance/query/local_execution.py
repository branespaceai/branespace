"""Exact provider-private execution bindings for promoted host-local relevance."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol

from branespace.app.services.extensions.runtime.facets.relevance_provider_facets import (
    RelevanceProviderRuntimeFacetValidationError,
)
from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
from branespace.app.services.models.embedding.bound_invocations import (
    _invoke_presealed_model_embedding,
    _PresealedModelEmbeddingChild,
)
from branespace.app.services.models.embedding.bound_storage import _EmbeddingParentRead
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.relevance_declarations import (
    RelevanceQueryMode,
    RelevanceRouteKind,
)
from branespace.kernel.domain.governance.commands import (
    INTERNAL_RELEVANCE_QUERY_COMMAND_ORIGIN,
)
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_QUERY_PURPOSE
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionReadinessState,
    RelevanceHostProjectionSpaceKind,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)

from ..persistence.projections import projection_storage_snapshot
from ..persistence.provider_query import SelectedProjectionQueryController
from ..runtime.context import (
    RelevanceQueryLocalExecutionBinding,
    RelevanceQueryOperationBindingContext,
)
from ..sources.catalog import _DiscoveredRoute
from ..sources.coordinates import RelevanceHostLocalSourceCoordinate
from ..sources.routes import SealedRelevanceRoute
from .coordinator import RelevanceLanePreparationState
from .preparation_values import _LaneUnavailable
from .response_validation import RelevanceQueryOperationAuthority


class RelevanceHostLocalExecutionUnavailable(RuntimeError):
    """Raised when exact provider-private query execution cannot be proven."""


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostLocalQueryProjection:
    """Exact promoted generation plus process-local query execution factories."""

    source_coordinate: RelevanceHostLocalSourceCoordinate
    maintenance_route_digest: str
    generation_digest: str
    ranking: Mapping[str, Any] = field(repr=False)
    local_execution_binding: RelevanceQueryLocalExecutionBinding = field(repr=False)
    promoted_record: RelevanceHostProjectionCoordinationRecord = field(repr=False)

    def __post_init__(self) -> None:
        if type(self.source_coordinate) is not RelevanceHostLocalSourceCoordinate:
            raise ValueError("host relevance source coordinate is invalid")
        _digest("maintenance_route_digest", self.maintenance_route_digest)
        _digest("generation_digest", self.generation_digest)
        if (
            not isinstance(self.ranking, Mapping)
            or type(self.local_execution_binding) is not RelevanceQueryLocalExecutionBinding
        ):
            raise ValueError("host relevance execution projection is invalid")
        object.__setattr__(self, "ranking", _frozen_mapping("ranking", self.ranking))
        if type(self.promoted_record) is not RelevanceHostProjectionCoordinationRecord:
            raise ValueError("host relevance promotion is invalid")


class RelevanceHostLocalExecutionBindingResolver(Protocol):
    def __call__(
        self,
        *,
        sealed_route: SealedRelevanceRoute,
        source_coordinate: RelevanceHostLocalSourceCoordinate,
        promoted_record: RelevanceHostProjectionCoordinationRecord,
    ) -> RelevanceQueryLocalExecutionBinding: ...


class RelevanceHostLocalMaintenancePendingResolver(Protocol):
    def __call__(
        self,
        *,
        sealed_route: SealedRelevanceRoute,
        source_coordinate: RelevanceHostLocalSourceCoordinate,
        promoted_record: RelevanceHostProjectionCoordinationRecord,
    ) -> bool: ...


def resolve_host_local_query_projection(
    *,
    discovered: _DiscoveredRoute,
    sealed_route: SealedRelevanceRoute,
    resolver: RelevanceHostLocalExecutionBindingResolver | None,
    maintenance_pending: RelevanceHostLocalMaintenancePendingResolver | None = None,
    storage,
    selected_resolver=None,
    selected_storage=None,
) -> RelevanceHostLocalQueryProjection | None:
    """Resolve one coherent host-local readiness view before binding execution."""
    facts = discovered.scope_facts
    coordinate = None if facts is None else facts.host_source_coordinate
    if coordinate is None or resolver is None:
        raise _LaneUnavailable(RelevanceLanePreparationState.RANKING_UNAVAILABLE)
    maintenance_route = coordinate.maintenance_route_digest(sealed_route)
    # Promotion can retire the build between these reads. Observe quarantine,
    # promoted generation and build from one snapshot; later binding checks
    # still fence current authority and generation before releasing results.
    binding = None
    with (
        projection_storage_snapshot(storage=storage)
        if selected_storage is None
        else nullcontext(selected_storage)
    ) as current:
        store = current.projections
        if (
            store.get_outcome_unknown_for_source(
                source_authority_id=coordinate.source_authority_id,
                source_corpus_id=coordinate.source_corpus_id,
                source_plugin_id=sealed_route.dataset.source_plugin_id,
            )
            is not None
        ):
            raise _LaneUnavailable(RelevanceLanePreparationState.INDEXING_NEEDS_ATTENTION)
        promoted = store.get_promoted_for_route(maintenance_route)
        building = store.get_build_for_route(maintenance_route)
        if (
            selected_resolver is not None
            and promoted is not None
            and promoted.checkpoint.indexed_through_revision == coordinate.corpus_revision
        ):
            candidate = coordinate.with_maintenance_authority_scope_digest(
                promoted.authorization.payload["maintenance_authority_scope_digest"]
            )
            if promoted_record_matches_route(
                promoted, sealed_route=sealed_route, coordinate=candidate
            ):
                binding = selected_resolver(
                    sealed_route=sealed_route,
                    source_coordinate=candidate,
                    promoted_record=promoted,
                    selected_storage=current,
                )
    if selected_storage is not None and binding is None:
        return None
    lagging = promoted is not None and (
        promoted.checkpoint.indexed_through_revision < coordinate.corpus_revision
    )
    if promoted is None or lagging:
        pending = building is not None and building.lifecycle_state.value in (
            "active",
            "promotion_reserved",
        )
        if pending:
            raise _LaneUnavailable(RelevanceLanePreparationState.INDEXING_PENDING)
        if promoted is None or maintenance_pending is None:
            raise _LaneUnavailable(RelevanceLanePreparationState.RANKING_UNAVAILABLE)
    try:
        coordinate = coordinate.with_maintenance_authority_scope_digest(
            promoted.authorization.payload["maintenance_authority_scope_digest"]
        )
    except KeyError, TypeError, ValueError:
        raise _LaneUnavailable(RelevanceLanePreparationState.RANKING_UNAVAILABLE) from None
    if not promoted_record_matches_route(
        promoted,
        sealed_route=sealed_route,
        coordinate=(
            replace(coordinate, corpus_revision=promoted.checkpoint.indexed_through_revision)
            if lagging
            else coordinate
        ),
    ):
        raise _LaneUnavailable(RelevanceLanePreparationState.RANKING_UNAVAILABLE)
    if binding is None:
        binding = resolver(
            sealed_route=sealed_route,
            source_coordinate=coordinate,
            promoted_record=promoted,
        )
    if type(binding) is not RelevanceQueryLocalExecutionBinding:
        raise _LaneUnavailable(RelevanceLanePreparationState.RANKING_UNAVAILABLE)
    if lagging:
        # Binding validation proves current target, recipe and model/maintenance
        # authority. The owner independently proves that incremental admission
        # is still scheduled. Neither check opens a query or a maintenance Job.
        pending = maintenance_pending(
            sealed_route=sealed_route,
            source_coordinate=coordinate,
            promoted_record=promoted,
        )
        raise _LaneUnavailable(
            RelevanceLanePreparationState.INDEXING_PENDING
            if pending is True
            else RelevanceLanePreparationState.RANKING_UNAVAILABLE
        )
    return RelevanceHostLocalQueryProjection(
        source_coordinate=coordinate,
        maintenance_route_digest=maintenance_route,
        generation_digest=promoted.target_generation_digest,
        ranking=query_ranking_descriptor(promoted.ranking_descriptor),
        local_execution_binding=binding,
        promoted_record=promoted,
    )


def query_ranking_descriptor(descriptor: Any) -> Mapping[str, Any]:
    return {
        "algorithm_id": descriptor.algorithm_id,
        "algorithm_digest": descriptor.algorithm_digest,
        "index_generation": descriptor.index_generation,
        "ranking_space_id": descriptor.ranking_space_id,
        "ranking_space_digest": descriptor.ranking_space_digest,
        "rerank_rule_digest": descriptor.rerank_rule_digest,
    }


def promoted_record_matches_route(
    record: RelevanceHostProjectionCoordinationRecord,
    *,
    sealed_route: SealedRelevanceRoute,
    coordinate: RelevanceHostLocalSourceCoordinate,
) -> bool:
    payload = record.authorization.payload
    provider = sealed_route.provider
    return (
        record.lifecycle_state is RelevanceHostProjectionLifecycleState.PROMOTED
        and record.readiness_state is RelevanceHostProjectionReadinessState.READY
        and record.checkpoint.coverage is RelevanceHostProjectionCoverageState.COMPLETE
        and record.maintenance_route_digest == coordinate.maintenance_route_digest(sealed_route)
        and payload["source_authority_id"] == coordinate.source_authority_id
        and payload["source_corpus_id"] == coordinate.source_corpus_id
        and payload["privacy_scope_digest"] == coordinate.privacy_scope_digest
        and payload["tenant_scope_digest"] == coordinate.tenant_scope_digest
        and payload["source_plugin_id"] == sealed_route.dataset.source_plugin_id
        and record.facet_set == coordinate.facet_set
        and payload["provider_id"] == provider.provider_id
        and payload["provider_plugin_id"] == provider.provider_plugin_id
        and payload["provider_runtime_artifact_digest"] == provider.provider_runtime_artifact_digest
        and payload["maintenance_authority_scope_digest"]
        == coordinate.maintenance_authority_scope_digest
        and record.checkpoint.target_corpus_revision == coordinate.corpus_revision
        and record.checkpoint.indexed_through_revision == coordinate.corpus_revision
    )


def prepare_relevance_host_local_query_execution_binding(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    activated_provider: ActivatedPluginManifest,
    sealed_route: SealedRelevanceRoute,
    source_coordinate: RelevanceHostLocalSourceCoordinate,
    promoted_projection: RelevanceHostProjectionCoordinationRecord,
    embedding_child: _PresealedModelEmbeddingChild,
    revalidate_operation_authority: Callable[[], None],
    selected_storage_history,
    selected_storage_snapshot,
    revalidate_selected_storage_authority,
    open_authority_snapshot,
    revalidate_release_currentness: Callable[[], None],
    revalidate_selected_currentness=None,
    semantic_facets: tuple = (),
    revalidate_recovery_currentness: Callable[[], None] | None = None,
    invocation_read_scope: Callable[[], AbstractContextManager] = nullcontext,
    vault: SecretVault | None = None,
    _mounted_runtime: MountedPluginRuntime | None = None,
) -> RelevanceQueryLocalExecutionBinding:
    """Prepare one query binding without exposing paths, DB handles, or model routes."""

    try:
        home = resolve_home(Path(app_home))
        if not home.is_dir():
            raise ValueError("The relevance instance home is unavailable.")
        roots = tuple(Path(root).expanduser().resolve(strict=True) for root in plugin_source_roots)
        _require_query_execution_coordinates(
            activated_provider=activated_provider,
            sealed_route=sealed_route,
            source_coordinate=source_coordinate,
            promoted_projection=promoted_projection,
            embedding_child=embedding_child,
        )
        if not callable(revalidate_operation_authority) or not callable(
            revalidate_release_currentness
        ):
            raise ValueError
        vector_space = embedding_child.binding.vector_space

        @contextmanager
        def current_authority_read(guard):
            _require_operation_authority(guard.local)
            with open_authority_snapshot() as storage:
                require_selected_authority(storage, guard)
                yield storage.source.session, None
            _require_operation_authority(guard.local)

        def require_current(
            operation: RelevanceQueryOperationBindingContext,
            operation_authority_guard: Callable[[], bool],
        ) -> None:
            _require_query_operation(
                operation,
                sealed_route=sealed_route,
                source_coordinate=source_coordinate,
                promoted_projection=promoted_projection,
            )
            # The host guard can check the query and maintenance grants in the
            # same snapshot. Custom guards perform their own validation.
            if type(operation_authority_guard) is RelevanceQueryOperationAuthority:
                with current_authority_read(operation_authority_guard):
                    pass
            else:
                revalidate_operation_authority()
                _require_operation_authority(operation_authority_guard)

        def open_database(
            operation: RelevanceQueryOperationBindingContext,
            operation_authority_guard: Callable[[], bool],
        ):
            _require_query_operation(
                operation,
                sealed_route=sealed_route,
                source_coordinate=source_coordinate,
                promoted_projection=promoted_projection,
            )
            return SelectedProjectionQueryController(
                operation=operation,
                record=promoted_projection,
                vector_space=vector_space,
                semantic_facets=semantic_facets,
                history=selected_storage_history,
                open_snapshot=selected_storage_snapshot,
                require_authority=lambda: require_current(operation, operation_authority_guard),
                # The selected snapshot checks maintenance authority before
                # lending any view. Do not open a second maintenance snapshot
                # immediately before it; retain the fresh post-cleanup fence.
                require_entry_authority=lambda: require_query_authority(
                    operation, operation_authority_guard
                ),
                require_selected_authority=lambda storage: require_selected_authority(
                    storage, operation_authority_guard
                ),
            )

        def require_selected_authority(storage, guard):
            revalidate_selected_storage_authority(storage)
            if type(guard) is RelevanceQueryOperationAuthority:
                _require_operation_authority(lambda: guard.in_snapshot(storage))

        def require_query_authority(operation, operation_authority_guard):
            _require_query_operation(
                operation,
                sealed_route=sealed_route,
                source_coordinate=source_coordinate,
                promoted_projection=promoted_projection,
            )
            _require_operation_authority(
                operation_authority_guard.local
                if type(operation_authority_guard) is RelevanceQueryOperationAuthority
                else operation_authority_guard
            )

        def embed_query(
            operation: RelevanceQueryOperationBindingContext,
            text_inputs: tuple[str, ...],
            operation_authority_guard: Callable[[], bool],
        ):
            require_current(operation, operation_authority_guard)
            if type(operation_authority_guard) is RelevanceQueryOperationAuthority:
                # Check the query, maintenance and model grants in one fresh
                # snapshot at each boundary. Close it before provider code runs.
                parent = _EmbeddingParentRead(
                    lambda: current_authority_read(operation_authority_guard)
                )
            else:

                def parent():
                    try:
                        require_current(operation, operation_authority_guard)
                    except Exception:
                        return "unavailable"
                    return None

            result = _invoke_presealed_model_embedding(
                app_home=home,
                plugin_source_roots=roots,
                child=embedding_child,
                text_inputs=text_inputs,
                command_origin=INTERNAL_RELEVANCE_QUERY_COMMAND_ORIGIN,
                vault=vault,
                _mounted_runtime=_mounted_runtime,
                pre_provider_revalidation=parent,
            )
            if result.invocation_state != "succeeded" or result.response is None:
                raise RelevanceHostLocalExecutionUnavailable(
                    "host-local relevance query embedding unavailable."
                )
            if result.response.vector_space != vector_space or len(
                result.response.float_vectors
            ) != len(text_inputs):
                raise RelevanceHostLocalExecutionUnavailable("query embedding shape changed")
            return result.response

        return RelevanceQueryLocalExecutionBinding(
            vector_space=vector_space,
            open_projection_storage=open_database,
            embed_query=embed_query,
            revalidate_currentness=revalidate_release_currentness,
            revalidate_selected_currentness=revalidate_selected_currentness,
            revalidate_recovery_currentness=revalidate_recovery_currentness,
            invocation_read_scope=invocation_read_scope,
        )
    except RelevanceHostLocalExecutionUnavailable:
        raise
    except Exception:
        raise RelevanceHostLocalExecutionUnavailable(
            "host-local relevance query execution unavailable."
        ) from None


def _require_query_execution_coordinates(
    *,
    activated_provider: ActivatedPluginManifest,
    sealed_route: SealedRelevanceRoute,
    source_coordinate: RelevanceHostLocalSourceCoordinate,
    promoted_projection: RelevanceHostProjectionCoordinationRecord,
    embedding_child: _PresealedModelEmbeddingChild,
) -> None:
    if (
        type(activated_provider) is not ActivatedPluginManifest
        or type(sealed_route) is not SealedRelevanceRoute
        or type(source_coordinate) is not RelevanceHostLocalSourceCoordinate
        or type(promoted_projection) is not RelevanceHostProjectionCoordinationRecord
        or type(embedding_child) is not _PresealedModelEmbeddingChild
    ):
        raise ValueError
    route = sealed_route.provider
    authorization = promoted_projection.authorization
    ranking = promoted_projection.ranking_descriptor
    if (
        route.route_kind is not RelevanceRouteKind.HOST_LOCAL_PROJECTION
        or route.query_mode is not RelevanceQueryMode.AUTHORITY_QUERY
        or route.vector_space_digest is not None
        or promoted_projection.lifecycle_state is not RelevanceHostProjectionLifecycleState.PROMOTED
        or promoted_projection.readiness_state is not RelevanceHostProjectionReadinessState.READY
        or promoted_projection.checkpoint.coverage
        is not RelevanceHostProjectionCoverageState.COMPLETE
        or ranking.projection_space_kind is not RelevanceHostProjectionSpaceKind.VECTOR
        or ranking.vector_space_digest != embedding_child.binding.vector_space_digest
        or ranking.dimensions != embedding_child.binding.vector_space.dimensions
        or embedding_child.purpose != MODEL_EMBED_QUERY_PURPOSE
        or promoted_projection.operation_route_digest != sealed_route.operation_route_digest
        or promoted_projection.maintenance_route_digest
        != source_coordinate.maintenance_route_digest(sealed_route)
        or authorization.payload["source_authority_id"] != source_coordinate.source_authority_id
        or authorization.payload["source_corpus_id"] != source_coordinate.source_corpus_id
        or authorization.payload["privacy_scope_digest"] != source_coordinate.privacy_scope_digest
        or authorization.payload["tenant_scope_digest"] != source_coordinate.tenant_scope_digest
        or authorization.payload["maintenance_authority_scope_digest"]
        != source_coordinate.maintenance_authority_scope_digest
        or promoted_projection.facet_set != source_coordinate.facet_set
        or authorization.payload["source_plugin_id"] != sealed_route.dataset.source_plugin_id
        or authorization.payload["provider_id"] != route.provider_id
        or authorization.payload["provider_plugin_id"] != route.provider_plugin_id
        or authorization.payload["provider_runtime_artifact_digest"]
        != route.provider_runtime_artifact_digest
        or activated_provider.plugin_id != route.provider_plugin_id
        or activated_provider.version != route.provider_plugin_version
        or activated_provider.manifest_digest != route.provider_manifest_digest
        or activated_provider.runtime_artifact_revision != route.provider_runtime_artifact_revision
        or source_coordinate.corpus_revision
        < promoted_projection.checkpoint.indexed_through_revision
    ):
        raise RelevanceProviderRuntimeFacetValidationError(
            "host-local query execution coordinates do not match."
        )


def _require_query_operation(
    operation: RelevanceQueryOperationBindingContext,
    *,
    sealed_route: SealedRelevanceRoute,
    source_coordinate: RelevanceHostLocalSourceCoordinate,
    promoted_projection: RelevanceHostProjectionCoordinationRecord,
) -> None:
    provider = sealed_route.provider
    dataset = sealed_route.dataset
    if (
        type(operation) is not RelevanceQueryOperationBindingContext
        or operation.source_plugin_id != dataset.source_plugin_id
        or operation.authority_kind != dataset.authority_mode.kind.value
        or operation.authority_mode_id != dataset.authority_mode.id
        or operation.authority_id != f"{dataset.source_plugin_id}/{dataset.authority_mode.id}"
        or operation.authority_binding_digest != source_coordinate.authority_binding_digest
        or operation.privacy_scope_digest != source_coordinate.privacy_scope_digest
        or operation.tenant_scope_digest != source_coordinate.tenant_scope_digest
        or operation.route_kind != provider.route_kind.value
        or operation.query_mode != provider.query_mode.value
        or operation.provider_id != provider.provider_id
        or operation.provider_plugin_id != provider.provider_plugin_id
        or operation.provider_runtime_artifact_digest != provider.provider_runtime_artifact_digest
        or operation.contract_id != sealed_route.contract_id
        or operation.contract_digest != sealed_route.contract_digest
        or operation.destination_id != provider.destination_id
        or operation.data_egress_class != provider.data_egress_class
        or operation.connection_type_id is not None
        or operation.connection_binding_digest is not None
        or operation.vector_space_digest is not None
        or operation.corpus_id != source_coordinate.source_corpus_id
        or operation.corpus_revision != source_coordinate.corpus_revision
        or promoted_projection.maintenance_route_digest
        != source_coordinate.maintenance_route_digest(sealed_route)
    ):
        raise RelevanceHostLocalExecutionUnavailable(
            "host-local relevance query operation is no longer current."
        )


def _require_operation_authority(callback: Callable[[], bool]) -> None:
    if not callable(callback):
        raise RelevanceHostLocalExecutionUnavailable(
            "host-local relevance query authority unavailable."
        )
    try:
        authorized = callback()
    except BaseException:
        authorized = False
    if authorized is not True:
        raise RelevanceHostLocalExecutionUnavailable(
            "host-local relevance query authority unavailable."
        )


_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")


def _digest(field_name: str, value: object) -> str:
    if type(value) is not str or _DIGEST_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field_name} is invalid")
    return value


def _frozen_mapping(field_name: str, value: Mapping[str, Any]) -> Mapping[str, Any]:
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise ValueError(f"{field_name} is invalid") from exc
    if type(compatible) is not dict:
        raise ValueError(f"{field_name} is invalid")
    return freeze_json_like(compatible)


__all__ = (
    "RelevanceHostLocalExecutionBindingResolver",
    "RelevanceHostLocalExecutionUnavailable",
    "RelevanceHostLocalQueryProjection",
    "prepare_relevance_host_local_query_execution_binding",
)
