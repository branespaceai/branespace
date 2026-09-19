"""Production discovery, authorization inspection, and relevance-query preparation."""

from __future__ import annotations

import hashlib
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from threading import Lock
from typing import Any

from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    DatabaseSessionError,
    DatabaseSessionFactory,
    database_path,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    read_scoped_permission_grants,
)
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.sqlite.relevance.queries.store import (
    RelevanceQueryOperationConflict,
    SQLiteRelevanceQueryOperationStore,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    RelevanceQueryMode,
    RelevanceRouteKind,
    semantic_facet_declaration_digest,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationKind,
    RelevanceQueryOperationRecord,
    RelevanceQueryOperationState,
)
from branespace.kernel.domain.relevance.query_v1 import (
    MAX_RELEVANCE_QUERY_RESULTS,
    RelevanceQueryAuthorityScope,
    RelevanceQueryRequest,
    RelevanceQueryResponse,
)
from branespace.kernel.ports.substrate.secrets import SecretVault

from ..runtime.authority_local_readiness import (
    RelevanceAuthorityLocalReadinessInvocationState,
    RelevanceAuthorityLocalReadinessLane,
    RelevanceAuthorityLocalReadinessResponse,
    invoke_relevance_authority_local_readiness,
)
from ..runtime.context import RelevanceQueryLocalExecutionBinding
from ..sources.canonical import canonical_claims_are_current, is_message_source
from ..sources.catalog import (
    RelevancePreparationUnavailable,
    _authorization_projection,
    _DiscoveredRoute,
    _ProductionRelevanceRouteDiscoveryMixin,
    list_activated_relevance_sources,
)
from ..sources.domain_records import revalidate_domain_record_relevance_route
from ..sources.routes import (
    RelevanceRouteResolutionState,
    SealedRelevanceRoute,
)
from .authorization import (
    SPATIAL_RELEVANCE_CALLER_PLUGIN_ID,
    SPATIAL_RELEVANCE_PURPOSE_ID,
    RelevanceAuthorizationInspection,
    RelevanceAuthorizationRouteInspection,
    RelevanceAuthorizationRouteState,
)
from .coordinator import (
    PreparedRelevanceLaneFacts,
    RelevanceCoordinatedLane,
    RelevanceCoordinationContext,
    RelevanceCoordinationLaneState,
    RelevanceCoordinationResult,
    RelevanceCoordinationRouteInput,
    RelevanceLanePreparation,
    RelevanceLanePreparationState,
    coordinate_relevance_query,
)
from .federation import (
    RelevanceFederationDiscoveryFailure,
    include_relevance_discovery_failures,
)
from .focus import (
    RelevanceCompletedFocus,
    RelevanceCompletedFocusUnavailable,
    read_completed_relevance_focus,
    validate_relevance_focus_inputs,
)
from .invocations import RelevanceProviderInvocationLane
from .local_execution import (
    RelevanceHostLocalExecutionBindingResolver,
    RelevanceHostLocalQueryProjection,
    promoted_record_matches_route,
    query_ranking_descriptor,
)

RELEVANCE_QUERY_ROUTE_KEY_DIGEST_PROTOCOL = "branespace.relevance_query.route_key_digest.v1"
DEFAULT_RELEVANCE_QUERY_DEADLINE_SECONDS = 15
DEFAULT_RELEVANCE_READINESS_DEADLINE_SECONDS = 5


class ProductionRelevanceQueryService(_ProductionRelevanceRouteDiscoveryMixin):
    """Application-owned production join; transport cannot choose caller authority."""

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[Path],
        mounted_runtime: MountedPluginRuntime,
        database_sessions: DatabaseSessionFactory,
        resolve_host_local_execution_binding: (
            RelevanceHostLocalExecutionBindingResolver | None
        ) = None,
        vault: SecretVault | None = None,
        runtime_generation: str | None = None,
        now_unix_ms: Callable[[], int] | None = None,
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
            raise ValueError("mounted relevance runtime does not match the application host")
        if resolve_host_local_execution_binding is not None and not callable(
            resolve_host_local_execution_binding
        ):
            raise ValueError("host-local relevance execution resolver is invalid")
        self._mounted_runtime = mounted_runtime
        self._database_sessions = database_sessions
        self._resolve_host_local_execution_binding = resolve_host_local_execution_binding
        self._vault = vault
        self._runtime_generation = runtime_generation or str(uuid.uuid4())
        _uuid("runtime_generation", self._runtime_generation)
        self._clock = now_unix_ms or _wall_clock_unix_ms
        self._recovery_lock = Lock()
        self._recovered = False
        self._lane_lock = Lock()
        self._query_lanes: dict[str, RelevanceProviderInvocationLane] = {}
        self._readiness_lanes: dict[str, RelevanceAuthorityLocalReadinessLane] = {}

    def inspect_authorization(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        caller_coordinate: str,
    ) -> RelevanceAuthorizationInspection:
        """Read stable scopes and exact active grant tuples without writing state."""

        validate_relevance_focus_inputs(
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            caller_coordinate=caller_coordinate,
        )
        return RelevanceAuthorizationInspection(
            routes=tuple(
                _authorization_projection(route)
                for route in self._discover_routes(resolve_grants=True)
            )
        )

    def inspect_source(self, source_plugin_id: str):
        return next(
            (
                route
                for route in self._discover_routes(resolve_grants=True)
                if route.source.source_plugin_id == source_plugin_id
            ),
            None,
        )

    def presentation_coordinate(self, source_plugin_id: str) -> str:
        """Revalidate cached presentation against the live index and permissions."""
        discovered = self.inspect_source(source_plugin_id)
        if (
            discovered is None
            or discovered.active_grant is None
            or discovered.resolution is None
            or discovered.resolution.sealed_route is None
        ):
            raise RelevancePreparationUnavailable("relevance presentation is unavailable")
        try:
            projection = self._resolve_host_local_projection(
                discovered,
                sealed_route=discovered.resolution.sealed_route,
            )
            projection.local_execution_binding._require_current()
        except _LaneUnavailable as exc:
            if exc.state is RelevanceLanePreparationState.INDEXING_PENDING:
                raise RelevanceIndexingPending from None
            if exc.state is RelevanceLanePreparationState.INDEXING_NEEDS_ATTENTION:
                raise RelevanceIndexingNeedsAttention from None
            raise RelevancePreparationUnavailable("relevance presentation is unavailable") from None
        except Exception:
            raise RelevancePreparationUnavailable("relevance presentation is unavailable") from None
        return (
            "sha256:"
            + hashlib.sha256(
                canonical_json_bytes(
                    {
                        "generation": projection.generation_digest,
                        "ranking": projection.ranking,
                        "route": projection.maintenance_route_digest,
                        "query_scope": discovered.authority_scope.digest,
                        "maintenance_scope": projection.source_coordinate.maintenance_authority_scope_digest,
                    }
                )
            ).hexdigest()
        )

    def query(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        max_results: int,
        caller_coordinate: str,
        source_plugin_ids: tuple[str, ...] | None = None,
    ) -> RelevanceCoordinationResult:
        """Prepare, invoke, and federate exact current relevance routes."""

        validate_relevance_focus_inputs(
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            caller_coordinate=caller_coordinate,
        )
        if type(max_results) is not int or not 1 <= max_results <= MAX_RELEVANCE_QUERY_RESULTS:
            raise ValueError("max_results is outside the relevance result bound")
        self._recover_prior_runtime_once()
        focus = self._read_completed_focus(
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
        )
        discovered = self._discover_routes(resolve_grants=True)
        if source_plugin_ids is not None:
            discovered = tuple(
                route for route in discovered if route.source.source_plugin_id in source_plugin_ids
            )
        inputs: list[RelevanceCoordinationRouteInput] = []
        discovery_lanes: list[RelevanceCoordinatedLane] = []
        discovery_failures: list[RelevanceFederationDiscoveryFailure] = []
        operations: dict[str, RelevanceQueryOperationRecord] = {}
        for route in discovered:
            resolution = route.resolution
            if resolution is None:
                failure_code = route.failure_code or "relevance.route_unavailable"
                discovery_lanes.append(
                    RelevanceCoordinatedLane(
                        source_plugin_id=route.source.source_plugin_id,
                        authority_id=None,
                        authority_mode_id=None,
                        route_kind=None,
                        state=RelevanceCoordinationLaneState.DISCOVERY_UNAVAILABLE,
                        reason_code=failure_code,
                    )
                )
                discovery_failures.append(
                    RelevanceFederationDiscoveryFailure(
                        source_plugin_id=route.source.source_plugin_id,
                        failure_code=failure_code,
                    )
                )
                continue
            if resolution.state is not RelevanceRouteResolutionState.RESOLVED:
                inputs.append(
                    RelevanceCoordinationRouteInput(
                        source_plugin_id=route.source.source_plugin_id,
                        resolution=resolution,
                    )
                )
                continue
            preparation, operation = self._prepare_query_lane(route, focus=focus)
            if operation is not None:
                operations[operation.operation_id] = operation
            inputs.append(
                RelevanceCoordinationRouteInput(
                    source_plugin_id=route.source.source_plugin_id,
                    resolution=resolution,
                    resolve_facts=lambda _sealed, value=preparation: value,
                )
            )
        try:
            result = coordinate_relevance_query(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                mounted_runtime=self._mounted_runtime,
                context=RelevanceCoordinationContext(
                    caller_plugin_id=SPATIAL_RELEVANCE_CALLER_PLUGIN_ID,
                    purpose_id=SPATIAL_RELEVANCE_PURPOSE_ID,
                    focus=focus.context_focus,
                ),
                routes=tuple(inputs),
                max_results=max_results,
                resolve_invocation_lane=self._query_invocation_lane,
                vault=self._vault,
                now_unix_ms=self._clock,
            )
        except BaseException:
            for operation in operations.values():
                self._settle_query_operation(
                    operation,
                    succeeded=False,
                    failure_code="relevance.coordination_failed",
                )
            raise
        lanes = {
            lane.request.operation_id: lane for lane in result.lanes if lane.request is not None
        }
        for operation_id, operation in operations.items():
            lane = lanes.get(operation_id)
            self._settle_query_operation(
                operation,
                succeeded=bool(lane is not None and lane.response is not None),
                failure_code=(
                    lane.reason_code
                    if lane is not None and lane.reason_code is not None
                    else "relevance.query_failed"
                ),
            )
        if not discovery_lanes:
            return result
        return RelevanceCoordinationResult(
            lanes=tuple(
                sorted(
                    (*result.lanes, *discovery_lanes),
                    key=lambda lane: (
                        lane.source_plugin_id,
                        "" if lane.authority_mode_id is None else lane.authority_mode_id,
                    ),
                )
            ),
            federation=include_relevance_discovery_failures(
                result.federation,
                discovery_failures,
            ),
        )

    # The execution methods below deliberately remain on this concrete service:
    # they own the durable nonce, route currentness, and provider lane together.
    def _prepare_query_lane(
        self,
        discovered: _DiscoveredRoute,
        *,
        focus: RelevanceCompletedFocus,
    ) -> tuple[RelevanceLanePreparation, RelevanceQueryOperationRecord | None]:
        sealed = None if discovered.resolution is None else discovered.resolution.sealed_route
        scope = discovered.authority_scope
        scope_facts = discovered.scope_facts
        if sealed is None or scope is None or scope_facts is None:
            return (
                RelevanceLanePreparation.unavailable(
                    RelevanceLanePreparationState.PREPARATION_UNAVAILABLE
                ),
                None,
            )
        if discovered.grant_read_failed or discovered.active_grant is None:
            return (
                RelevanceLanePreparation.unavailable(
                    RelevanceLanePreparationState.SCOPED_GRANT_UNAVAILABLE
                ),
                None,
            )
        host_projection: RelevanceHostLocalQueryProjection | None = None
        authority_readiness: RelevanceAuthorityLocalReadinessResponse | None = None
        operation: RelevanceQueryOperationRecord | None = None
        try:
            if sealed.provider.query_mode is not RelevanceQueryMode.AUTHORITY_QUERY:
                raise _LaneUnavailable(RelevanceLanePreparationState.QUERY_MATERIAL_UNAVAILABLE)
            if sealed.provider.route_kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION:
                host_projection = self._resolve_host_local_projection(
                    discovered,
                    sealed_route=sealed,
                )
                corpus_revision = host_projection.source_coordinate.corpus_revision
                ranking = host_projection.ranking
                local_binding = host_projection.local_execution_binding
            else:
                authority_readiness = self._observe_authority_local_readiness(
                    discovered,
                    sealed_route=sealed,
                    focus_digest=focus.focus_digest,
                )
                if not authority_readiness.query_ready:
                    raise _LaneUnavailable(RelevanceLanePreparationState.RANKING_UNAVAILABLE)
                corpus_revision = authority_readiness.payload["corpus_revision"]
                ranking = authority_readiness.query_ranking
                local_binding = None

            operation = self._create_operation(
                kind=RelevanceQueryOperationKind.QUERY,
                sealed_route=sealed,
                focus_digest=focus.focus_digest,
            )
            self._bind_operation_scope(operation, authority_scope=scope)
            target_classes = tuple(
                {
                    "source_plugin_id": discovered.source.source_plugin_id,
                    "brane_type_id": facet.stable_brane_type,
                    "version_brane_type_id": facet.version_brane_type,
                    "facet_id": facet.facet_id,
                    "facet_declaration_digest": semantic_facet_declaration_digest(
                        discovered.source.source_plugin_id,
                        facet,
                    ),
                }
                for facet in discovered.source.semantic_facets
            )
            facts = PreparedRelevanceLaneFacts(
                query=focus.authority_query,
                target_classes=target_classes,
                authority_binding_digest=scope_facts.source.authority_binding_digest,
                privacy_scope_digest=scope_facts.source.privacy_scope_digest,
                tenant_scope_digest=scope_facts.source.tenant_scope_digest,
                connection_binding_digest=scope_facts.source.connection_binding_digest,
                corpus_id=scope_facts.corpus_id,
                corpus_revision=corpus_revision,
                ranking=ranking,
                operation_id=operation.operation_id,
                operation_nonce=operation.operation_nonce,
                deadline_unix_ms=(self._clock() + DEFAULT_RELEVANCE_QUERY_DEADLINE_SECONDS * 1000),
                resolve_scoped_grant=self._matching_active_grant,
                grant_is_current=lambda grant: self._grant_is_current(
                    grant,
                    expected=discovered.active_grant,
                ),
                route_is_current=lambda _request, route: self._lane_is_current(
                    discovered,
                    route=route,
                    focus=focus,
                    host_projection=host_projection,
                ),
                response_is_current=lambda request, response, route: self._response_is_current(
                    discovered,
                    request=request,
                    response=response,
                    route=route,
                    focus=focus,
                    host_projection=host_projection,
                    authority_readiness=authority_readiness,
                ),
                consume_operation_nonce=lambda nonce: self._consume_operation_nonce(
                    operation,
                    nonce=nonce,
                    authority_scope=scope,
                ),
                local_execution_binding=local_binding,
            )
            return RelevanceLanePreparation.ready(facts), operation
        except _LaneUnavailable as exc:
            if operation is not None:
                self._settle_query_operation(
                    operation,
                    succeeded=False,
                    failure_code=exc.state.value,
                )
            return RelevanceLanePreparation.unavailable(exc.state), None
        except Exception:
            if operation is not None:
                self._settle_query_operation(
                    operation,
                    succeeded=False,
                    failure_code="relevance.preparation_unavailable",
                )
            return (
                RelevanceLanePreparation.unavailable(
                    RelevanceLanePreparationState.PREPARATION_UNAVAILABLE
                ),
                None,
            )

    def _read_completed_focus(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
    ) -> RelevanceCompletedFocus:
        try:
            return read_completed_relevance_focus(
                app_home=self._app_home,
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
            )
        except RelevanceCompletedFocusUnavailable as exc:
            raise RelevancePreparationUnavailable(
                "completed conversation focus is unavailable"
            ) from exc

    def _settle_query_operation(
        self,
        operation: RelevanceQueryOperationRecord,
        *,
        succeeded: bool,
        failure_code: str,
    ) -> None:
        try:
            with self._database_sessions.existing() as connection:
                store = SQLiteRelevanceQueryOperationStore(connection)
                current = store.get(operation.operation_id)
                if current is None or current.is_terminal:
                    return
                if current.state is RelevanceQueryOperationState.PREPARED:
                    store.terminalize(
                        operation_id=current.operation_id,
                        expected_state=RelevanceQueryOperationState.PREPARED,
                        terminal_state=RelevanceQueryOperationState.FAILED,
                        failure_code=failure_code,
                        now=_timestamp(self._clock()),
                    )
                elif current.state is RelevanceQueryOperationState.IN_FLIGHT:
                    store.terminalize(
                        operation_id=current.operation_id,
                        expected_state=RelevanceQueryOperationState.IN_FLIGHT,
                        terminal_state=(
                            RelevanceQueryOperationState.SUCCEEDED
                            if succeeded
                            else RelevanceQueryOperationState.OUTCOME_UNKNOWN
                        ),
                        failure_code=None if succeeded else failure_code,
                        now=_timestamp(self._clock()),
                    )
        except Exception:
            # Leaving an unproved durable in-flight operation intact is safer than
            # inventing a terminal result; restart recovery records outcome_unknown.
            return

    def _resolve_host_local_projection(
        self,
        discovered: _DiscoveredRoute,
        *,
        sealed_route: SealedRelevanceRoute,
    ) -> RelevanceHostLocalQueryProjection:
        facts = discovered.scope_facts
        coordinate = None if facts is None else facts.host_source_coordinate
        resolver = self._resolve_host_local_execution_binding
        if coordinate is None or resolver is None:
            raise _LaneUnavailable(RelevanceLanePreparationState.RANKING_UNAVAILABLE)
        maintenance_route = coordinate.maintenance_route_digest(sealed_route)
        with self._database_sessions.readonly() as connection:
            store = SQLiteRelevanceHostProjectionCoordinationStore(connection)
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
            promoted is None
            or promoted.checkpoint.indexed_through_revision < coordinate.corpus_revision
        ):
            pending = building is not None and building.lifecycle_state.value in (
                "active",
                "promotion_reserved",
            )
            raise _LaneUnavailable(
                RelevanceLanePreparationState.INDEXING_PENDING
                if pending
                else RelevanceLanePreparationState.RANKING_UNAVAILABLE
            )
        try:
            coordinate = coordinate.with_maintenance_authority_scope_digest(
                promoted.authorization.payload["maintenance_authority_scope_digest"]
            )
        except KeyError, TypeError, ValueError:
            raise _LaneUnavailable(RelevanceLanePreparationState.RANKING_UNAVAILABLE) from None
        if not promoted_record_matches_route(
            promoted,
            sealed_route=sealed_route,
            coordinate=coordinate,
        ):
            raise _LaneUnavailable(RelevanceLanePreparationState.RANKING_UNAVAILABLE)
        binding = resolver(
            sealed_route=sealed_route,
            source_coordinate=coordinate,
            promoted_record=promoted,
        )
        if type(binding) is not RelevanceQueryLocalExecutionBinding:
            raise _LaneUnavailable(RelevanceLanePreparationState.RANKING_UNAVAILABLE)
        return RelevanceHostLocalQueryProjection(
            source_coordinate=coordinate,
            maintenance_route_digest=maintenance_route,
            generation_digest=promoted.target_generation_digest,
            ranking=query_ranking_descriptor(promoted.ranking_descriptor),
            local_execution_binding=binding,
            promoted_record=promoted,
        )

    def _observe_authority_local_readiness(
        self,
        discovered: _DiscoveredRoute,
        *,
        sealed_route: SealedRelevanceRoute,
        focus_digest: str,
        deadline_ceiling_unix_ms: int | None = None,
    ) -> RelevanceAuthorityLocalReadinessResponse:
        scope = discovered.authority_scope
        facts = discovered.scope_facts
        if scope is None or facts is None or discovered.selected_authority is None:
            raise _LaneUnavailable(RelevanceLanePreparationState.PREPARATION_UNAVAILABLE)
        connection_digest = facts.source.connection_binding_digest
        if connection_digest is None:
            raise _LaneUnavailable(RelevanceLanePreparationState.CONNECTION_BINDING_UNAVAILABLE)
        operation = self._create_operation(
            kind=RelevanceQueryOperationKind.READINESS,
            sealed_route=sealed_route,
            focus_digest=focus_digest,
        )
        try:
            now_unix_ms = self._clock()
            if deadline_ceiling_unix_ms is not None and type(deadline_ceiling_unix_ms) is not int:
                raise ValueError
            deadline_unix_ms = now_unix_ms + (DEFAULT_RELEVANCE_READINESS_DEADLINE_SECONDS * 1000)
            if deadline_ceiling_unix_ms is not None:
                deadline_unix_ms = min(deadline_unix_ms, deadline_ceiling_unix_ms)
            self._bind_operation_scope(operation, authority_scope=scope)
            result = invoke_relevance_authority_local_readiness(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                mounted_runtime=self._mounted_runtime,
                sealed_route=sealed_route,
                authority_scope=scope,
                operation_id=operation.operation_id,
                operation_nonce=operation.operation_nonce,
                deadline_unix_ms=deadline_unix_ms,
                connection_binding_digest=connection_digest,
                consume_operation_nonce=lambda nonce: self._consume_operation_nonce(
                    operation,
                    nonce=nonce,
                    authority_scope=scope,
                ),
                revalidate_grant=lambda current_scope, route: (
                    current_scope == scope
                    and route == sealed_route
                    and self._grant_is_current(
                        discovered.active_grant,
                        expected=discovered.active_grant,
                    )
                ),
                revalidate_currentness=lambda current_scope, route: (
                    current_scope == scope and self._route_scope_is_current(discovered, route=route)
                ),
                invocation_lane=self._readiness_invocation_lane(sealed_route),
                vault=self._vault,
                now_unix_ms=self._clock,
            )
        except Exception:
            self._settle_query_operation(
                operation,
                succeeded=False,
                failure_code="relevance.readiness_unavailable",
            )
            raise
        self._settle_query_operation(
            operation,
            succeeded=(result.state is RelevanceAuthorityLocalReadinessInvocationState.OBSERVED),
            failure_code=f"relevance.readiness.{result.reason.value}",
        )
        authority_id = (
            f"{discovered.source.source_plugin_id}/{discovered.selected_authority.mode.id}"
        )
        if (
            result.state is not RelevanceAuthorityLocalReadinessInvocationState.OBSERVED
            or result.response is None
            or result.response.payload["corpus_id"] != facts.corpus_id
            or result.response.payload["authority_id"] != authority_id
        ):
            raise _LaneUnavailable(RelevanceLanePreparationState.RANKING_UNAVAILABLE)
        return result.response

    def _create_operation(
        self,
        *,
        kind: RelevanceQueryOperationKind,
        sealed_route: SealedRelevanceRoute,
        focus_digest: str,
    ) -> RelevanceQueryOperationRecord:
        authority_id = (
            f"{sealed_route.dataset.source_plugin_id}/{sealed_route.dataset.authority_mode.id}"
        )
        route_key = _canonical_digest(
            {
                "protocol": RELEVANCE_QUERY_ROUTE_KEY_DIGEST_PROTOCOL,
                "operation_kind": kind.value,
                "operation_route_digest": sealed_route.operation_route_digest,
                "authority_id": authority_id,
                "caller_plugin_id": SPATIAL_RELEVANCE_CALLER_PLUGIN_ID,
                "purpose_id": SPATIAL_RELEVANCE_PURPOSE_ID,
            }
        )
        with self._database_sessions.existing() as connection:
            return SQLiteRelevanceQueryOperationStore(connection).create(
                operation_id=str(uuid.uuid4()),
                operation_nonce=str(uuid.uuid4()),
                operation_kind=kind,
                runtime_generation=self._runtime_generation,
                route_key_digest=route_key,
                operation_route_digest=sealed_route.operation_route_digest,
                source_plugin_id=sealed_route.dataset.source_plugin_id,
                authority_id=authority_id,
                caller_plugin_id=SPATIAL_RELEVANCE_CALLER_PLUGIN_ID,
                purpose_id=SPATIAL_RELEVANCE_PURPOSE_ID,
                focus_digest=focus_digest,
                now=_timestamp(self._clock()),
            )

    def _bind_operation_scope(
        self,
        operation: RelevanceQueryOperationRecord,
        *,
        authority_scope: RelevanceQueryAuthorityScope,
    ) -> None:
        with self._database_sessions.existing() as connection:
            SQLiteRelevanceQueryOperationStore(connection).bind_authority_scope(
                operation_id=operation.operation_id,
                operation_nonce=operation.operation_nonce,
                authority_scope_digest=authority_scope.digest,
                now=_timestamp(self._clock()),
            )

    def _consume_operation_nonce(
        self,
        operation: RelevanceQueryOperationRecord,
        *,
        nonce: str,
        authority_scope: RelevanceQueryAuthorityScope,
    ) -> bool:
        if nonce != operation.operation_nonce:
            return False
        try:
            with self._database_sessions.existing() as connection:
                SQLiteRelevanceQueryOperationStore(connection).consume_nonce(
                    operation_id=operation.operation_id,
                    operation_nonce=nonce,
                    operation_kind=operation.operation_kind,
                    authority_scope_digest=authority_scope.digest,
                    now=_timestamp(self._clock()),
                )
            return True
        except DatabaseSessionError, RelevanceQueryOperationConflict:
            return False

    def _grant_is_current(
        self,
        grant: ScopedPermissionGrant | None,
        *,
        expected: ScopedPermissionGrant | None,
    ) -> bool:
        if (
            type(grant) is not ScopedPermissionGrant
            or type(expected) is not ScopedPermissionGrant
            or grant != expected
        ):
            return False
        try:
            records = read_scoped_permission_grants(
                database_path(self._app_home),
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                authority_scope_schema_id=grant.authority_scope_schema_id,
                authority_scope_digest=grant.authority_scope_digest,
                status=ScopedPermissionGrantStatus.ACTIVE,
                limit=2,
            )
            return len(records) == 1 and records[0].to_grant() == grant
        except Exception:
            return False

    def _route_scope_is_current(
        self,
        discovered: _DiscoveredRoute,
        *,
        route: SealedRelevanceRoute,
    ) -> bool:
        if is_message_source(discovered.source):
            try:
                sources = list_activated_relevance_sources(
                    app_home=self._app_home, plugin_source_roots=self._plugin_source_roots
                )
                if discovered.source not in sources:
                    return False
                current = self._discover_source_route(
                    discovered.source, records=(), resolve_grants=False
                )
                return (
                    current.resolution is not None
                    and current.resolution.sealed_route == route
                    and current.scope_facts == discovered.scope_facts
                )
            except Exception:
                return False
        activated = discovered.activated_record
        selected = discovered.selected_authority
        if (
            activated is None
            or selected is None
            or discovered.resolution is None
            or route != discovered.resolution.sealed_route
        ):
            return False
        try:
            revalidate_domain_record_relevance_route(
                route,
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                activated=activated,
                mounted_runtime=self._mounted_runtime,
            )
            return (
                self._scope_facts(
                    source=discovered.source,
                    selected=selected,
                    sealed_route=route,
                )
                == discovered.scope_facts
            )
        except Exception:
            return False

    def _lane_is_current(
        self,
        discovered: _DiscoveredRoute,
        *,
        route: SealedRelevanceRoute,
        focus: RelevanceCompletedFocus,
        host_projection: RelevanceHostLocalQueryProjection | None,
    ) -> bool:
        if not self._route_scope_is_current(discovered, route=route):
            return False
        try:
            if (
                self._read_completed_focus(
                    focus_session_id=focus.focus_session_id,
                    focus_turn_id=focus.focus_turn_id,
                )
                != focus
            ):
                return False
            if host_projection is None:
                return True
            with self._database_sessions.readonly() as connection:
                current = SQLiteRelevanceHostProjectionCoordinationStore(
                    connection
                ).get_promoted_for_route(host_projection.maintenance_route_digest)
            return (
                current == host_projection.promoted_record
                and current is not None
                and promoted_record_matches_route(
                    current,
                    sealed_route=route,
                    coordinate=host_projection.source_coordinate,
                )
            )
        except Exception:
            return False

    def _response_is_current(
        self,
        discovered: _DiscoveredRoute,
        *,
        request: RelevanceQueryRequest,
        response: RelevanceQueryResponse,
        route: SealedRelevanceRoute,
        focus: RelevanceCompletedFocus,
        host_projection: RelevanceHostLocalQueryProjection | None,
        authority_readiness: RelevanceAuthorityLocalReadinessResponse | None,
    ) -> bool:
        if not self._lane_is_current(
            discovered,
            route=route,
            focus=focus,
            host_projection=host_projection,
        ):
            return False
        if route.provider.route_kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION:
            if route.dataset.authority_mode.kind is not DomainRecordAuthorityKind.CORE_LOCAL:
                return False
            if host_projection is None:
                return False
            try:
                host_projection.local_execution_binding._require_current()
            except BaseException:
                return False
            return self._core_local_claims_are_current(
                discovered,
                request=request,
                response=response,
            )
        if route.provider.route_kind is not RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER:
            return False
        if type(authority_readiness) is not RelevanceAuthorityLocalReadinessResponse:
            return False
        try:
            current = self._observe_authority_local_readiness(
                discovered,
                sealed_route=route,
                focus_digest=focus.focus_digest,
                deadline_ceiling_unix_ms=request.payload["deadline_unix_ms"],
            )
            return (
                current.query_ready
                and response.payload["corpus_revision"] == current.payload["corpus_revision"]
                and _authority_local_readiness_snapshot(current)
                == _authority_local_readiness_snapshot(authority_readiness)
            )
        except Exception:
            return False

    def _core_local_claims_are_current(
        self,
        discovered: _DiscoveredRoute,
        *,
        request: RelevanceQueryRequest,
        response: RelevanceQueryResponse,
    ) -> bool:
        return canonical_claims_are_current(
            app_home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            database_sessions=self._database_sessions,
            source=discovered.source,
            request=request,
            response=response,
        )

    def _readiness_invocation_lane(
        self,
        sealed_route: SealedRelevanceRoute,
    ) -> RelevanceAuthorityLocalReadinessLane:
        with self._lane_lock:
            return self._readiness_lanes.setdefault(
                sealed_route.operation_route_digest,
                RelevanceAuthorityLocalReadinessLane(),
            )

    def _recover_prior_runtime_once(self) -> None:
        with self._recovery_lock:
            if self._recovered:
                return
            with self._database_sessions.existing() as connection:
                SQLiteRelevanceQueryOperationStore(connection).recover_prior_runtime(
                    runtime_generation=self._runtime_generation,
                    now=_timestamp(self._clock()),
                )
            self._recovered = True

    def _query_invocation_lane(
        self,
        sealed_route: SealedRelevanceRoute,
    ) -> RelevanceProviderInvocationLane:
        with self._lane_lock:
            return self._query_lanes.setdefault(
                sealed_route.operation_route_digest,
                RelevanceProviderInvocationLane(),
            )


class RelevanceIndexingPending(RelevancePreparationUnavailable):
    """A current source projection has an active maintenance job."""


class RelevanceIndexingNeedsAttention(RelevancePreparationUnavailable):
    """An unconfirmed indexing operation fences the current source projection."""


class _LaneUnavailable(RuntimeError):
    def __init__(self, state: RelevanceLanePreparationState) -> None:
        self.state = state
        super().__init__(state.value)


def _canonical_digest(payload: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def _authority_local_readiness_snapshot(
    response: RelevanceAuthorityLocalReadinessResponse,
) -> Mapping[str, Any]:
    return {
        field_name: value
        for field_name, value in response.payload.items()
        if field_name != "operation_id"
    }


def _uuid(field_name: str, value: object) -> str:
    try:
        parsed = uuid.UUID(value) if type(value) is str else None
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} is invalid") from exc
    if parsed is None or parsed.version != 4 or str(parsed) != value:
        raise ValueError(f"{field_name} is invalid")
    return value


def _wall_clock_unix_ms() -> int:
    return time.time_ns() // 1_000_000


def _timestamp(unix_ms: int) -> str:
    seconds, millis = divmod(unix_ms, 1000)
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(seconds)) + f".{millis:03d}Z"


__all__ = (
    "DEFAULT_RELEVANCE_QUERY_DEADLINE_SECONDS",
    "DEFAULT_RELEVANCE_READINESS_DEADLINE_SECONDS",
    "RELEVANCE_QUERY_ROUTE_KEY_DIGEST_PROTOCOL",
    "SPATIAL_RELEVANCE_CALLER_PLUGIN_ID",
    "SPATIAL_RELEVANCE_PURPOSE_ID",
    "ProductionRelevanceQueryService",
    "RelevanceAuthorizationInspection",
    "RelevanceAuthorizationRouteInspection",
    "RelevanceAuthorizationRouteState",
    "RelevanceCompletedFocus",
    "RelevanceHostLocalExecutionBindingResolver",
    "RelevanceHostLocalQueryProjection",
    "RelevanceIndexingNeedsAttention",
    "RelevancePreparationUnavailable",
)
