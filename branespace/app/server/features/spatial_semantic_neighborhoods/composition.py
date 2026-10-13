from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.relevance.spatial_neighborhoods import (
    SpatialProviderInvocationLane,
    SpatialSemanticNeighborhoodConflict,
    SpatialSemanticNeighborhoodNotFound,
    SpatialSemanticNeighborhoodQuery,
    SpatialSemanticNeighborhoodService,
    SpatialSemanticNeighborhoodUnavailable,
)
from branespace.app.services.relevance.spatial_neighborhoods.dtos_v2 import (
    SpatialSemanticNeighborhoodV2Query,
)
from branespace.app.services.relevance.spatial_neighborhoods.queries_v2 import (
    SpatialSemanticNeighborhoodV2CursorExpired,
    SpatialSemanticNeighborhoodV2CursorStale,
    SpatialSemanticNeighborhoodV2Service,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.spatial.semantic_neighborhood_rank import (
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
)
from branespace.kernel.domain.spatial.semantic_neighborhood_rank_v2 import (
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID,
)
from branespace.surfaces.http.features.relevance.spatial_semantic_neighborhoods.contracts import (
    SpatialSemanticNeighborhoodEdgeProjection,
    SpatialSemanticNeighborhoodEndpointConflict,
    SpatialSemanticNeighborhoodEndpointCursorExpired,
    SpatialSemanticNeighborhoodEndpointCursorStale,
    SpatialSemanticNeighborhoodEndpointDenied,
    SpatialSemanticNeighborhoodEndpointNotFound,
    SpatialSemanticNeighborhoodEndpointUnavailable,
    SpatialSemanticNeighborhoodNodeProjection,
    SpatialSemanticNeighborhoodPageProjection,
    SpatialSemanticNeighborhoodProjection,
)


class AppSpatialSemanticNeighborhoodEndpoint:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        storage_provider,
        runtime_loading_result: (PluginRuntimeLoadingResult | MountedPluginRuntime | None) = None,
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_loading_result = runtime_loading_result
        self._storage_provider = storage_provider
        self._provider_invocation_lane = SpatialProviderInvocationLane()
        self._service = SpatialSemanticNeighborhoodService(
            storage_provider=storage_provider,
            app_home=app_home,
            plugin_source_roots=self._plugin_source_roots,
            runtime_loading_result=runtime_loading_result,
            provider_invocation_lane=self._provider_invocation_lane,
        )
        self._v2_service = SpatialSemanticNeighborhoodV2Service(
            storage_provider=storage_provider,
            app_home=app_home,
            plugin_source_roots=self._plugin_source_roots,
            runtime_loading_result=runtime_loading_result,
            provider_invocation_lane=self._provider_invocation_lane,
        )

    def query(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        max_neighbors: int,
    ) -> SpatialSemanticNeighborhoodProjection:
        service = self._service
        if type(self._runtime_loading_result) is MountedPluginRuntime:
            service = SpatialSemanticNeighborhoodService(
                storage_provider=self._storage_provider,
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                runtime_loading_result=self._runtime_loading_result,
                provider_invocation_lane=self._provider_invocation_lane,
            )
        try:
            result = service.query(
                SpatialSemanticNeighborhoodQuery(
                    focus_session_id=focus_session_id,
                    focus_turn_id=focus_turn_id,
                    max_neighbors=max_neighbors,
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                )
            )
        except SpatialSemanticNeighborhoodNotFound:
            raise SpatialSemanticNeighborhoodEndpointNotFound from None
        except SpatialSemanticNeighborhoodConflict:
            raise SpatialSemanticNeighborhoodEndpointConflict from None
        except SpatialSemanticNeighborhoodUnavailable:
            raise SpatialSemanticNeighborhoodEndpointUnavailable from None
        if result.state == "denied":
            raise SpatialSemanticNeighborhoodEndpointDenied
        if result.state == "unavailable":
            raise SpatialSemanticNeighborhoodEndpointUnavailable
        provider_plugin_id = result.provider.provider_plugin_id
        if provider_plugin_id != SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID:
            raise SpatialSemanticNeighborhoodEndpointUnavailable
        return SpatialSemanticNeighborhoodProjection(
            schema_id=result.schema_id,
            state=result.state,
            focus_session_id=result.focus_session_id,
            focus_turn_id=result.focus_turn_id,
            source_watermark=result.source_watermark,
            provider_id=result.provider.provider_id,
            provider_plugin_id=provider_plugin_id,
            provider_capability_name=result.provider.capability_name,
            truncated=result.truncated,
            nodes=tuple(
                SpatialSemanticNeighborhoodNodeProjection(
                    brane_id=node.brane_id,
                    session_id=node.session_id,
                    turn_id=node.turn_id,
                    role=node.role,
                    title=node.title,
                    summary=node.summary,
                    created_at=node.created_at,
                    source_event_sequence=node.source_event_sequence,
                    is_focus=node.is_focus,
                )
                for node in result.nodes
            ),
            edges=tuple(
                SpatialSemanticNeighborhoodEdgeProjection(
                    source_brane_id=edge.source_brane_id,
                    target_brane_id=edge.target_brane_id,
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
    ) -> SpatialSemanticNeighborhoodPageProjection:
        try:
            result = self._v2_service.paged_query(
                SpatialSemanticNeighborhoodV2Query(
                    focus_session_id=focus_session_id,
                    focus_turn_id=focus_turn_id,
                    page_size=page_size,
                    cursor=cursor,
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    caller_coordinate=caller_coordinate,
                )
            )
        except SpatialSemanticNeighborhoodV2CursorExpired:
            raise SpatialSemanticNeighborhoodEndpointCursorExpired from None
        except SpatialSemanticNeighborhoodV2CursorStale:
            raise SpatialSemanticNeighborhoodEndpointCursorStale from None
        except SpatialSemanticNeighborhoodNotFound:
            raise SpatialSemanticNeighborhoodEndpointNotFound from None
        except SpatialSemanticNeighborhoodConflict:
            raise SpatialSemanticNeighborhoodEndpointConflict from None
        except SpatialSemanticNeighborhoodUnavailable:
            raise SpatialSemanticNeighborhoodEndpointUnavailable from None
        if result.state == "denied":
            raise SpatialSemanticNeighborhoodEndpointDenied
        if result.state == "unavailable":
            raise SpatialSemanticNeighborhoodEndpointUnavailable
        provider_plugin_id = result.provider.provider_plugin_id
        if provider_plugin_id != SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID:
            raise SpatialSemanticNeighborhoodEndpointUnavailable
        return SpatialSemanticNeighborhoodPageProjection(
            schema_id=result.schema_id,
            state=result.state,
            focus_session_id=result.focus_session_id,
            focus_turn_id=result.focus_turn_id,
            conversation_watermark=result.conversation_watermark,
            provider_id=result.provider.provider_id,
            provider_plugin_id=provider_plugin_id,
            provider_capability_name=result.provider.capability_name,
            candidate_snapshot_truncated=result.candidate_snapshot_truncated,
            next_cursor=result.next_cursor,
            nodes=tuple(
                SpatialSemanticNeighborhoodNodeProjection(
                    brane_id=node.brane_id,
                    session_id=node.session_id,
                    turn_id=node.turn_id,
                    role=node.role,
                    title=node.title,
                    summary=node.summary,
                    created_at=node.created_at,
                    source_event_sequence=node.source_event_sequence,
                    is_focus=node.is_focus,
                )
                for node in result.nodes
            ),
            edges=tuple(
                SpatialSemanticNeighborhoodEdgeProjection(
                    source_brane_id=edge.source_brane_id,
                    target_brane_id=edge.target_brane_id,
                    kind=edge.kind,
                    score=edge.score,
                    rank=edge.rank,
                )
                for edge in result.edges
            ),
        )


__all__ = ("AppSpatialSemanticNeighborhoodEndpoint",)
