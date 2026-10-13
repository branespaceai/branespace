from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.relevance.record_neighborhoods import (
    SpatialSemanticRecordNeighborhoodConflict,
    SpatialSemanticRecordNeighborhoodNotFound,
    SpatialSemanticRecordNeighborhoodQuery,
    SpatialSemanticRecordNeighborhoodService,
    SpatialSemanticRecordNeighborhoodUnavailable,
    SpatialSemanticRecordNeighborhoodV2CursorExpired,
    SpatialSemanticRecordNeighborhoodV2CursorStale,
    SpatialSemanticRecordNeighborhoodV2Query,
    SpatialSemanticRecordNeighborhoodV2Service,
)
from branespace.app.services.relevance.spatial_neighborhoods import (
    SpatialProviderInvocationLane,
)
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.spatial.semantic_record_neighborhood_rank import (
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
)
from branespace.kernel.domain.spatial.semantic_record_neighborhood_rank_v2 import (
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID,
)
from branespace.surfaces.http.features.relevance.spatial_semantic_record_neighborhoods.contracts import (
    SpatialSemanticRecordEdgeProjection,
    SpatialSemanticRecordNeighborhoodEndpointConflict,
    SpatialSemanticRecordNeighborhoodEndpointCursorExpired,
    SpatialSemanticRecordNeighborhoodEndpointCursorStale,
    SpatialSemanticRecordNeighborhoodEndpointDenied,
    SpatialSemanticRecordNeighborhoodEndpointNotFound,
    SpatialSemanticRecordNeighborhoodEndpointUnavailable,
    SpatialSemanticRecordNeighborhoodPageProjection,
    SpatialSemanticRecordNeighborhoodProjection,
    SpatialSemanticRecordProjection,
)


class AppSpatialSemanticRecordNeighborhoodEndpoint:
    def __init__(
        self,
        *,
        app_home: Path,
        storage_provider,
        plugin_source_roots: Iterable[str | Path],
        runtime_loading_result: PluginRuntimeLoadingResult | MountedPluginRuntime | None = None,
    ) -> None:
        self._app_home = app_home
        self._storage_provider = storage_provider
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_loading_result = runtime_loading_result
        self._provider_invocation_lane = SpatialProviderInvocationLane()
        self._service = self._new_service()
        self._v2_service = SpatialSemanticRecordNeighborhoodV2Service(
            storage_provider=self._storage_provider,
            app_home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            runtime_loading_result=self._runtime_loading_result,
            provider_invocation_lane=self._provider_invocation_lane,
            secret_vault=default_secret_vault_registry(),
        )

    def _new_service(self) -> SpatialSemanticRecordNeighborhoodService:
        return SpatialSemanticRecordNeighborhoodService(
            storage_provider=self._storage_provider,
            app_home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            runtime_loading_result=self._runtime_loading_result,
            provider_invocation_lane=self._provider_invocation_lane,
            secret_vault=default_secret_vault_registry(),
        )

    def query(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        max_neighbors: int,
    ) -> SpatialSemanticRecordNeighborhoodProjection:
        service = (
            self._new_service()
            if type(self._runtime_loading_result) is MountedPluginRuntime
            else self._service
        )
        try:
            result = service.query(
                SpatialSemanticRecordNeighborhoodQuery(
                    focus_session_id=focus_session_id,
                    focus_turn_id=focus_turn_id,
                    max_neighbors=max_neighbors,
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                )
            )
        except SpatialSemanticRecordNeighborhoodNotFound:
            raise SpatialSemanticRecordNeighborhoodEndpointNotFound from None
        except SpatialSemanticRecordNeighborhoodConflict:
            raise SpatialSemanticRecordNeighborhoodEndpointConflict from None
        except SpatialSemanticRecordNeighborhoodUnavailable:
            raise SpatialSemanticRecordNeighborhoodEndpointUnavailable from None
        if result.state == "denied":
            raise SpatialSemanticRecordNeighborhoodEndpointDenied
        if result.state == "unavailable":
            raise SpatialSemanticRecordNeighborhoodEndpointUnavailable
        provider_plugin_id = result.provider.provider_plugin_id
        if provider_plugin_id != SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID:
            raise SpatialSemanticRecordNeighborhoodEndpointUnavailable
        return SpatialSemanticRecordNeighborhoodProjection(
            schema_id=result.schema_id,
            state=result.state,
            focus_session_id=result.focus_session_id,
            focus_turn_id=result.focus_turn_id,
            conversation_watermark=result.conversation_watermark,
            domain_record_corpus_watermark=(result.domain_record_corpus_watermark),
            provider_id=result.provider.provider_id,
            provider_plugin_id=provider_plugin_id,
            provider_capability_name=result.provider.capability_name,
            truncated=result.truncated,
            records=tuple(
                SpatialSemanticRecordProjection(
                    record_type_id=record.record_type_id,
                    record_id=record.record_id,
                    revision=record.revision,
                    version_brane_id=record.version_brane_id,
                    label=record.label,
                    summary=record.summary,
                    updated_at=record.updated_at,
                    source_event_sequence=record.source_event_sequence,
                )
                for record in result.records
            ),
            edges=tuple(
                SpatialSemanticRecordEdgeProjection(
                    source_brane_id=edge.source_brane_id,
                    target_record_type_id=edge.target_record_type_id,
                    target_record_id=edge.target_record_id,
                    target_revision=edge.target_revision,
                    kind=edge.kind,
                    score=edge.score,
                    rank=edge.rank,
                )
                for edge in result.edges
            ),
        )

    def paged_query(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        page_size: int | None,
        cursor: str | None,
        caller_coordinate: str,
    ) -> SpatialSemanticRecordNeighborhoodPageProjection:
        try:
            result = self._v2_service.paged_query(
                SpatialSemanticRecordNeighborhoodV2Query(
                    focus_session_id=focus_session_id,
                    focus_turn_id=focus_turn_id,
                    page_size=page_size,
                    cursor=cursor,
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    caller_coordinate=caller_coordinate,
                )
            )
        except SpatialSemanticRecordNeighborhoodV2CursorExpired:
            raise SpatialSemanticRecordNeighborhoodEndpointCursorExpired from None
        except SpatialSemanticRecordNeighborhoodV2CursorStale:
            raise SpatialSemanticRecordNeighborhoodEndpointCursorStale from None
        except SpatialSemanticRecordNeighborhoodNotFound:
            raise SpatialSemanticRecordNeighborhoodEndpointNotFound from None
        except SpatialSemanticRecordNeighborhoodConflict:
            raise SpatialSemanticRecordNeighborhoodEndpointConflict from None
        except SpatialSemanticRecordNeighborhoodUnavailable:
            raise SpatialSemanticRecordNeighborhoodEndpointUnavailable from None
        if result.state == "denied":
            raise SpatialSemanticRecordNeighborhoodEndpointDenied
        if result.state == "unavailable":
            raise SpatialSemanticRecordNeighborhoodEndpointUnavailable
        provider_plugin_id = result.provider.provider_plugin_id
        if provider_plugin_id != SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID:
            raise SpatialSemanticRecordNeighborhoodEndpointUnavailable
        return SpatialSemanticRecordNeighborhoodPageProjection(
            schema_id=result.schema_id,
            state=result.state,
            focus_session_id=result.focus_session_id,
            focus_turn_id=result.focus_turn_id,
            conversation_watermark=result.conversation_watermark,
            domain_record_corpus_watermark=result.domain_record_corpus_watermark,
            provider_id=result.provider.provider_id,
            provider_plugin_id=provider_plugin_id,
            provider_capability_name=result.provider.capability_name,
            candidate_snapshot_truncated=result.candidate_snapshot_truncated,
            next_cursor=result.next_cursor,
            records=tuple(
                SpatialSemanticRecordProjection(
                    record_type_id=record.record_type_id,
                    record_id=record.record_id,
                    revision=record.revision,
                    version_brane_id=record.version_brane_id,
                    label=record.label,
                    summary=record.summary,
                    updated_at=record.updated_at,
                    source_event_sequence=record.source_event_sequence,
                )
                for record in result.records
            ),
            edges=tuple(
                SpatialSemanticRecordEdgeProjection(
                    source_brane_id=edge.source_brane_id,
                    target_record_type_id=edge.target_record_type_id,
                    target_record_id=edge.target_record_id,
                    target_revision=edge.target_revision,
                    kind=edge.kind,
                    score=edge.score,
                    rank=edge.rank,
                )
                for edge in result.edges
            ),
        )


__all__ = ("AppSpatialSemanticRecordNeighborhoodEndpoint",)
