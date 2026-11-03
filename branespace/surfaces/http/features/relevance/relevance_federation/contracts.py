from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol


class RelevanceFederationEndpointError(RuntimeError):
    """Base error for sanitized relevance-federation endpoint outcomes."""


class RelevanceFederationEndpointNoEnabledRoutes(RelevanceFederationEndpointError):
    """Raised when no selected source has an enabled relevance route."""


class RelevanceFederationEndpointPermissionNeeded(RelevanceFederationEndpointError):
    """Raised when every enabled route lacks its exact query grant."""


class RelevanceFederationEndpointNeedsAttention(RelevanceFederationEndpointError):
    """Raised when unresolved indexing prevents a usable federation."""


class RelevanceFederationEndpointUnavailable(RelevanceFederationEndpointError):
    """Raised when no enabled route can produce a usable federation."""


class RelevanceFederationEndpointBusy(RelevanceFederationEndpointError):
    """Every enabled query was refused before dispatch because its route is occupied."""


class RelevanceFederationEndpointPending(RelevanceFederationEndpointError):
    """No query dispatched; at least one route is waiting for its active index build."""


class RelevanceFederationEndpointSourceRefreshPending(RelevanceFederationEndpointError):
    """Every query is proved undispatched after its source snapshot changed."""


class RelevanceAuthorizationEndpointNotFound(RelevanceFederationEndpointError):
    """Raised when an explicitly selected relevance source does not exist."""


class RelevanceAuthorizationEndpointRejected(RelevanceFederationEndpointError):
    """Raised when a relevance route cannot accept the requested authority command."""


class RelevanceAuthorizationEndpointConflict(RelevanceFederationEndpointError):
    """Raised when the client-selected relevance scope is no longer current."""


class RelevanceAuthorizationEndpointUnavailable(RelevanceFederationEndpointError):
    """Raised when relevance authority inspection or persistence is unavailable."""


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceFederationEndpointProjection:
    """Public-safe, already federated ``relevance.federation.v1`` payload."""

    payload: Mapping[str, Any] = field(repr=False)
    focus_version_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.payload, Mapping):
            raise TypeError("relevance federation projection payload must be a mapping.")


@dataclass(frozen=True, slots=True)
class RelevanceAuthorizationRouteProjection:
    source_plugin_id: str
    authority_id: str | None
    authority_mode_id: str | None
    route_kind: str | None
    state: str
    reason_code: str | None
    authority_scope_digest: str | None
    disclosure_class: str | None
    destination_id: str | None
    data_egress_class: str | None


@dataclass(frozen=True, slots=True)
class RelevanceAuthorizationListProjection:
    routes: tuple[RelevanceAuthorizationRouteProjection, ...]


@dataclass(frozen=True, slots=True)
class RelevanceMaintenanceAuthorizationRouteProjection:
    source_plugin_id: str
    state: str
    reason_code: str | None
    authority_id: str | None
    authority_mode_id: str | None
    authority_scope_digest: str | None
    destination_id: str | None
    data_egress_class: str | None
    embedding_recipient_id: str | None
    embedding_data_egress_class: str | None
    embedding_target_digest: str | None
    embedding_binding_digest: str | None
    embedding_permission: Mapping[str, str | bool] | None = field(default=None, repr=False)
    settings_review: Mapping[str, str] | None = None


@dataclass(frozen=True, slots=True)
class RelevanceMaintenanceAuthorizationListProjection:
    routes: tuple[RelevanceMaintenanceAuthorizationRouteProjection, ...]


class RelevanceFederationEndpoint(Protocol):
    def inspect_indexes(self, *, caller_coordinate: str) -> Mapping[str, Any]: ...

    def start_reindex(
        self,
        *,
        source_plugin_id: str,
        confirmation_digest: str,
        confirmed: bool,
        caller_coordinate: str,
    ) -> Mapping[str, Any]: ...

    def query(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        max_results: int,
        caller_coordinate: str,
        source_plugin_ids: tuple[str, ...] | None = None,
    ) -> RelevanceFederationEndpointProjection: ...

    def inspect_authorizations(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        caller_coordinate: str,
    ) -> RelevanceAuthorizationListProjection: ...

    def grant_authorization(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        source_plugin_id: str,
        authority_scope_digest: str,
        authorize_exact_scope: bool,
        caller_coordinate: str,
    ) -> RelevanceAuthorizationListProjection: ...

    def revoke_authorization(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        source_plugin_id: str,
        authority_scope_digest: str,
        revoke_exact_scope: bool,
        caller_coordinate: str,
    ) -> RelevanceAuthorizationListProjection: ...

    def inspect_maintenance_authorizations(
        self,
        *,
        caller_coordinate: str,
        source_plugin_id: str | None = None,
    ) -> RelevanceMaintenanceAuthorizationListProjection: ...

    def grant_maintenance_authorization(
        self,
        *,
        source_plugin_id: str,
        authority_scope_digest: str,
        authorize_exact_scope: bool,
        caller_coordinate: str,
    ) -> RelevanceMaintenanceAuthorizationListProjection: ...

    def revoke_maintenance_authorization(
        self,
        *,
        source_plugin_id: str,
        authority_scope_digest: str,
        revoke_exact_scope: bool,
        caller_coordinate: str,
    ) -> RelevanceMaintenanceAuthorizationListProjection: ...

    def grant_embedding_authorization(
        self,
        *,
        source_plugin_id: str,
        authority_scope_digest: str,
        embedding_binding_digest: str,
        authorize_exact_scope: bool,
        caller_coordinate: str,
    ) -> RelevanceMaintenanceAuthorizationListProjection: ...


__all__ = (
    "RelevanceAuthorizationEndpointConflict",
    "RelevanceAuthorizationEndpointNotFound",
    "RelevanceAuthorizationEndpointRejected",
    "RelevanceAuthorizationEndpointUnavailable",
    "RelevanceAuthorizationListProjection",
    "RelevanceAuthorizationRouteProjection",
    "RelevanceFederationEndpoint",
    "RelevanceFederationEndpointBusy",
    "RelevanceFederationEndpointError",
    "RelevanceFederationEndpointNeedsAttention",
    "RelevanceFederationEndpointNoEnabledRoutes",
    "RelevanceFederationEndpointPending",
    "RelevanceFederationEndpointPermissionNeeded",
    "RelevanceFederationEndpointProjection",
    "RelevanceFederationEndpointSourceRefreshPending",
    "RelevanceFederationEndpointUnavailable",
    "RelevanceMaintenanceAuthorizationListProjection",
    "RelevanceMaintenanceAuthorizationRouteProjection",
)
