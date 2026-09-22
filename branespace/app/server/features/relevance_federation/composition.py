from __future__ import annotations

from typing import Protocol

from branespace.app.services.relevance.maintenance.authorization_ceremony import (
    RelevanceMaintenanceAuthorizationCeremony,
)
from branespace.app.services.relevance.query.authorization import (
    RelevanceAuthorizationCeremony,
    RelevanceAuthorizationCeremonyConflict,
    RelevanceAuthorizationCeremonyNotFound,
    RelevanceAuthorizationCeremonyRejected,
    RelevanceAuthorizationCeremonyUnavailable,
)
from branespace.app.services.relevance.query.coordinator import (
    RelevanceCoordinationLaneState,
    RelevanceCoordinationResult,
    RelevanceLanePreparationState,
)
from branespace.app.services.relevance.query.federation import RelevanceFederationState
from branespace.surfaces.http.features.relevance.relevance_federation.contracts import (
    RelevanceAuthorizationEndpointConflict,
    RelevanceAuthorizationEndpointNotFound,
    RelevanceAuthorizationEndpointRejected,
    RelevanceAuthorizationEndpointUnavailable,
    RelevanceAuthorizationListProjection,
    RelevanceAuthorizationRouteProjection,
    RelevanceFederationEndpointNeedsAttention,
    RelevanceFederationEndpointNoEnabledRoutes,
    RelevanceFederationEndpointPermissionNeeded,
    RelevanceFederationEndpointProjection,
    RelevanceFederationEndpointUnavailable,
    RelevanceMaintenanceAuthorizationListProjection,
    RelevanceMaintenanceAuthorizationRouteProjection,
)

_SCOPED_GRANT_UNAVAILABLE = "relevance.scoped_grant_unavailable"


class RelevanceFederationQueryService(Protocol):
    """Application-owned join from HTTP focus to exact coordinated relevance facts."""

    def query(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        max_results: int,
        caller_coordinate: str,
    ) -> RelevanceCoordinationResult: ...


class AppRelevanceFederationEndpoint:
    """Sanitized HTTP adapter over an explicitly supplied application query service."""

    def __init__(
        self,
        *,
        query_service: RelevanceFederationQueryService | None,
        authorization_ceremony: RelevanceAuthorizationCeremony | None = None,
        maintenance_authorization_ceremony: (
            RelevanceMaintenanceAuthorizationCeremony | None
        ) = None,
    ) -> None:
        self._query_service = query_service
        self._authorization_ceremony = authorization_ceremony
        self._maintenance_authorization_ceremony = maintenance_authorization_ceremony

    def query(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        max_results: int,
        caller_coordinate: str,
    ) -> RelevanceFederationEndpointProjection:
        service = self._query_service
        if service is None:
            raise RelevanceFederationEndpointUnavailable
        try:
            result = service.query(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                max_results=max_results,
                caller_coordinate=caller_coordinate,
            )
        except Exception:
            raise RelevanceFederationEndpointUnavailable from None
        if type(result) is not RelevanceCoordinationResult:
            raise RelevanceFederationEndpointUnavailable

        enabled_lanes = tuple(
            lane
            for lane in result.lanes
            if lane.state
            not in {
                RelevanceCoordinationLaneState.NOT_DECLARED,
                RelevanceCoordinationLaneState.NOT_PARTICIPATING,
            }
        )
        if not enabled_lanes:
            raise RelevanceFederationEndpointNoEnabledRoutes

        accepted_lanes = tuple(
            lane
            for lane in enabled_lanes
            if lane.state is RelevanceCoordinationLaneState.RESPONSE_ACCEPTED
        )
        if not accepted_lanes:
            if any(
                lane.reason_code == RelevanceLanePreparationState.INDEXING_NEEDS_ATTENTION.value
                for lane in enabled_lanes
            ):
                raise RelevanceFederationEndpointNeedsAttention
            if all(lane.reason_code == _SCOPED_GRANT_UNAVAILABLE for lane in enabled_lanes):
                raise RelevanceFederationEndpointPermissionNeeded
            raise RelevanceFederationEndpointUnavailable
        if result.federation.state is RelevanceFederationState.UNAVAILABLE:
            raise RelevanceFederationEndpointUnavailable
        return RelevanceFederationEndpointProjection(
            payload=result.federation.payload,
            focus_version_id=accepted_lanes[0].request.payload["focus"][
                "conversation_version_brane_id"
            ],
        )

    def inspect_authorizations(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        caller_coordinate: str,
    ) -> RelevanceAuthorizationListProjection:
        return self._authorization_call(
            lambda ceremony: ceremony.inspect(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                caller_coordinate=caller_coordinate,
            )
        )

    def grant_authorization(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        source_plugin_id: str,
        authority_scope_digest: str,
        authorize_exact_scope: bool,
        caller_coordinate: str,
    ) -> RelevanceAuthorizationListProjection:
        return self._authorization_call(
            lambda ceremony: ceremony.grant(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                source_plugin_id=source_plugin_id,
                authority_scope_digest=authority_scope_digest,
                authorize_exact_scope=authorize_exact_scope,
                caller_coordinate=caller_coordinate,
            )
        )

    def revoke_authorization(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        source_plugin_id: str,
        authority_scope_digest: str,
        revoke_exact_scope: bool,
        caller_coordinate: str,
    ) -> RelevanceAuthorizationListProjection:
        return self._authorization_call(
            lambda ceremony: ceremony.revoke(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                source_plugin_id=source_plugin_id,
                authority_scope_digest=authority_scope_digest,
                revoke_exact_scope=revoke_exact_scope,
                caller_coordinate=caller_coordinate,
            )
        )

    def _authorization_call(self, operation) -> RelevanceAuthorizationListProjection:
        ceremony = self._authorization_ceremony
        if ceremony is None:
            raise RelevanceAuthorizationEndpointUnavailable
        try:
            inspection = operation(ceremony)
        except RelevanceAuthorizationCeremonyNotFound as exc:
            raise RelevanceAuthorizationEndpointNotFound(str(exc)) from None
        except RelevanceAuthorizationCeremonyRejected as exc:
            raise RelevanceAuthorizationEndpointRejected(str(exc)) from None
        except RelevanceAuthorizationCeremonyConflict as exc:
            raise RelevanceAuthorizationEndpointConflict(str(exc)) from None
        except RelevanceAuthorizationCeremonyUnavailable as exc:
            raise RelevanceAuthorizationEndpointUnavailable(str(exc)) from None
        except Exception:
            raise RelevanceAuthorizationEndpointUnavailable from None
        return RelevanceAuthorizationListProjection(
            routes=tuple(
                RelevanceAuthorizationRouteProjection(
                    source_plugin_id=route.source_plugin_id,
                    authority_id=route.authority_id,
                    authority_mode_id=route.authority_mode_id,
                    route_kind=None if route.route_kind is None else route.route_kind.value,
                    state=route.state.value,
                    reason_code=route.reason_code,
                    authority_scope_digest=route.authority_scope_digest,
                    disclosure_class=route.disclosure_class,
                    destination_id=route.destination_id,
                    data_egress_class=route.data_egress_class,
                )
                for route in inspection.routes
            )
        )

    def inspect_maintenance_authorizations(
        self,
        *,
        caller_coordinate: str,
    ) -> RelevanceMaintenanceAuthorizationListProjection:
        del caller_coordinate
        return self._maintenance_authorization_call(lambda ceremony: ceremony.inspect())

    def grant_maintenance_authorization(
        self,
        *,
        source_plugin_id: str,
        authority_scope_digest: str,
        authorize_exact_scope: bool,
        caller_coordinate: str,
    ) -> RelevanceMaintenanceAuthorizationListProjection:
        del caller_coordinate
        return self._maintenance_authorization_call(
            lambda ceremony: ceremony.grant(
                source_plugin_id=source_plugin_id,
                authority_scope_digest=authority_scope_digest,
                authorize_exact_scope=authorize_exact_scope,
            )
        )

    def grant_embedding_authorization(
        self,
        *,
        source_plugin_id: str,
        authority_scope_digest: str,
        embedding_binding_digest: str,
        authorize_exact_scope: bool,
        caller_coordinate: str,
    ) -> RelevanceMaintenanceAuthorizationListProjection:
        del caller_coordinate
        return self._maintenance_authorization_call(
            lambda ceremony: ceremony.grant_embedding(
                source_plugin_id=source_plugin_id,
                authority_scope_digest=authority_scope_digest,
                embedding_binding_digest=embedding_binding_digest,
                authorize_exact_scope=authorize_exact_scope,
            )
        )

    def revoke_maintenance_authorization(
        self,
        *,
        source_plugin_id: str,
        authority_scope_digest: str,
        revoke_exact_scope: bool,
        caller_coordinate: str,
    ) -> RelevanceMaintenanceAuthorizationListProjection:
        del caller_coordinate
        return self._maintenance_authorization_call(
            lambda ceremony: ceremony.revoke(
                source_plugin_id=source_plugin_id,
                authority_scope_digest=authority_scope_digest,
                revoke_exact_scope=revoke_exact_scope,
            )
        )

    def _maintenance_authorization_call(
        self,
        operation,
    ) -> RelevanceMaintenanceAuthorizationListProjection:
        ceremony = self._maintenance_authorization_ceremony
        if ceremony is None:
            raise RelevanceAuthorizationEndpointUnavailable
        try:
            inspection = operation(ceremony)
        except RelevanceAuthorizationCeremonyNotFound as exc:
            raise RelevanceAuthorizationEndpointNotFound(str(exc)) from None
        except RelevanceAuthorizationCeremonyRejected as exc:
            raise RelevanceAuthorizationEndpointRejected(str(exc)) from None
        except RelevanceAuthorizationCeremonyConflict as exc:
            raise RelevanceAuthorizationEndpointConflict(str(exc)) from None
        except RelevanceAuthorizationCeremonyUnavailable as exc:
            raise RelevanceAuthorizationEndpointUnavailable(str(exc)) from None
        except Exception:
            raise RelevanceAuthorizationEndpointUnavailable from None
        return RelevanceMaintenanceAuthorizationListProjection(
            routes=tuple(
                RelevanceMaintenanceAuthorizationRouteProjection(
                    source_plugin_id=route.source_plugin_id,
                    state=route.state.value,
                    reason_code=route.reason_code,
                    authority_id=route.authority_id,
                    authority_mode_id=route.authority_mode_id,
                    authority_scope_digest=route.authority_scope_digest,
                    destination_id=route.destination_id,
                    data_egress_class=route.data_egress_class,
                    embedding_recipient_id=route.embedding_recipient_id,
                    embedding_data_egress_class=(route.embedding_data_egress_class),
                    embedding_target_digest=route.embedding_target_digest,
                    embedding_binding_digest=route.embedding_binding_digest,
                    embedding_permission=None if route.embedding_permission is None else {
                        "caller_plugin_id": route.embedding_permission.caller_plugin_id,
                        "provider_id": route.embedding_permission.authority_scope.payload["provider"]["provider_id"],
                        "model_id": route.embedding_permission.authority_scope.payload["model"]["model_id"],
                        "data_egress_class": route.embedding_permission.authority_scope.payload["data_egress"]["class"],
                        "authority_scope_digest": route.embedding_permission.authority_scope.digest,
                        "binding_digest": route.embedding_permission.binding_digest,
                    },
                )
                for route in inspection.routes
            )
        )


__all__ = ("AppRelevanceFederationEndpoint", "RelevanceFederationQueryService")
