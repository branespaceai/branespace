"""Operator ceremony for exact host-local relevance maintenance authority."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
from branespace.kernel.domain.governance.permissions import PermissionValidationError
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionValidationError,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_MAINTENANCE_AUTHORITY_SCOPE_SCHEMA_ID,
)
from branespace.kernel.domain.relevance.host_projection_maintenance_authority import (
    RELEVANCE_HOST_PROJECTION_MAINTENANCE_CALLER_PLUGIN_ID,
    RELEVANCE_HOST_PROJECTION_MAINTENANCE_PERMISSION_NAME,
    RELEVANCE_HOST_PROJECTION_MAINTENANCE_REQUIRED_RISK_CLASS,
    RelevanceHostProjectionMaintenanceAuthorityScope,
)
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError
from branespace.kernel.ports.substrate.transactions import TransactionError
from branespace.kernel.services.permissions.scoped_grants import (
    ScopedPermissionGrantService,
    ScopedPermissionRevokeResult,
)

from ..query.authorization import (
    RELEVANCE_AUTHORIZATION_ACTOR_ID,
    RelevanceAuthorizationCeremonyConflict,
    RelevanceAuthorizationCeremonyNotFound,
    RelevanceAuthorizationCeremonyRejected,
    RelevanceAuthorizationCeremonyUnavailable,
)
from .authorization import (
    active_relevance_host_projection_maintenance_grant,
)
from .contracts import (
    RelevanceEmbeddingPermission,
    RelevanceEmbeddingPermissionNeeded,
    RelevanceHostProjectionMaintenanceUnavailable,
    RelevanceSettingsReview,
    RelevanceSettingsReviewNeeded,
)
from .planning import RelevanceHostProjectionPlanner


class RelevanceMaintenanceAuthorizationState(StrEnum):
    UNAVAILABLE = "unavailable"
    PERMISSION_NEEDED = "permission_needed"
    AUTHORIZED = "authorized"


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceMaintenanceAuthorizationRouteInspection:
    source_plugin_id: str
    state: RelevanceMaintenanceAuthorizationState
    reason_code: str | None = None
    authority_id: str | None = None
    authority_mode_id: str | None = None
    authority_scope: RelevanceHostProjectionMaintenanceAuthorityScope | None = field(
        default=None,
        repr=False,
    )
    matching_active_grant: ScopedPermissionGrant | None = field(
        default=None,
        repr=False,
    )
    embedding_permission: RelevanceEmbeddingPermission | None = field(default=None, repr=False)
    settings_review: RelevanceSettingsReview | None = None

    def __post_init__(self) -> None:
        if (
            type(self.source_plugin_id) is not str
            or not self.source_plugin_id
            or type(self.state) is not RelevanceMaintenanceAuthorizationState
        ):
            raise ValueError("relevance maintenance authorization route is invalid")
        if self.state is RelevanceMaintenanceAuthorizationState.UNAVAILABLE:
            if (self.settings_review is not None) != (
                self.reason_code == "relevance.maintenance.settings_release_stale"
            ):
                raise ValueError("settings review prerequisite is inconsistent")
            if (self.embedding_permission is not None) != (
                self.reason_code == "relevance.maintenance.embedding_permission_needed"
            ):
                raise ValueError("embedding permission prerequisite is inconsistent")
            if self.reason_code is None or any(
                value is not None
                for value in (
                    self.authority_id,
                    self.authority_mode_id,
                    self.authority_scope,
                    self.matching_active_grant,
                )
            ):
                raise ValueError("unavailable maintenance authorization is invalid")
            return
        if self.embedding_permission is not None or self.settings_review is not None:
            raise ValueError("ready maintenance route cannot have a missing prerequisite")
        scope = self.authority_scope
        if (
            self.reason_code is not None
            or self.authority_id is None
            or self.authority_mode_id is None
            or self.authority_id != f"{self.source_plugin_id}/{self.authority_mode_id}"
            or type(scope) is not RelevanceHostProjectionMaintenanceAuthorityScope
        ):
            raise ValueError("relevance maintenance authorization scope is incomplete")
        expected = scope.grant
        if self.state is RelevanceMaintenanceAuthorizationState.AUTHORIZED:
            if self.matching_active_grant != expected:
                raise ValueError("authorized maintenance route has no exact grant")
        elif self.matching_active_grant is not None:
            raise ValueError("permission-needed maintenance route has an active grant")

    @property
    def authority_scope_digest(self) -> str | None:
        return None if self.authority_scope is None else self.authority_scope.digest

    @property
    def destination_id(self) -> str | None:
        scope = self.authority_scope
        return None if scope is None else scope.route_destination_id

    @property
    def data_egress_class(self) -> str | None:
        scope = self.authority_scope
        return None if scope is None else scope.route_data_egress_class

    @property
    def embedding_recipient_id(self) -> str | None:
        scope = self.authority_scope
        return None if scope is None else scope.embedding_provider_id

    @property
    def embedding_data_egress_class(self) -> str | None:
        scope = self.authority_scope
        return None if scope is None else scope.embedding_data_egress_class

    @property
    def embedding_target_digest(self) -> str | None:
        scope = self.authority_scope
        return None if scope is None else scope.embedding_target_digest

    @property
    def embedding_binding_digest(self) -> str | None:
        scope = self.authority_scope
        return None if scope is None else scope.embedding_binding_digest


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceMaintenanceAuthorizationInspection:
    routes: tuple[RelevanceMaintenanceAuthorizationRouteInspection, ...] = field(repr=False)

    def __post_init__(self) -> None:
        identities = tuple(route.source_plugin_id for route in self.routes)
        if (
            type(self.routes) is not tuple
            or not all(
                type(route) is RelevanceMaintenanceAuthorizationRouteInspection
                for route in self.routes
            )
            or identities != tuple(sorted(identities))
            or len(set(identities)) != len(identities)
        ):
            raise ValueError("relevance maintenance authorization routes are invalid")


class RelevanceMaintenanceAuthorizationCeremony:
    """Derive, grant, and revoke only the exact current maintenance scope."""

    def __init__(
        self,
        *,
        app_home: Path,
        planner: RelevanceHostProjectionPlanner,
    ) -> None:
        self._app_home = resolve_home(app_home)
        if type(planner) is not RelevanceHostProjectionPlanner:
            raise TypeError("relevance maintenance authorization planner is unavailable")
        self._planner = planner
        self._storage = planner._storage

    def inspect(
        self, *, source_plugin_ids: frozenset[str] | None = None
    ) -> RelevanceMaintenanceAuthorizationInspection:
        try:
            sources, records_by_plugin = self._planner.source_catalogs()
        except RelevanceHostProjectionMaintenanceUnavailable as exc:
            raise RelevanceAuthorizationCeremonyUnavailable(
                "Relevance maintenance authorization inspection is unavailable."
            ) from exc
        routes: list[RelevanceMaintenanceAuthorizationRouteInspection] = []
        for source in sources:
            if source_plugin_ids is not None and source.source_plugin_id not in source_plugin_ids:
                continue
            if not any(
                route.kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION
                for route in source.relevance_routes
            ):
                continue
            try:
                prepared = self._planner.prepare_authorization_route(
                    source=source,
                    records=records_by_plugin.get(source.source_plugin_id, ()),
                    generation=None,
                )
                with self._storage.open(readonly=True) as storage, storage.snapshot():
                    grant = active_relevance_host_projection_maintenance_grant(
                        authority_scope=prepared.maintenance_authority_scope,
                        storage=storage,
                    )
                routes.append(
                    RelevanceMaintenanceAuthorizationRouteInspection(
                        source_plugin_id=source.source_plugin_id,
                        state=(
                            RelevanceMaintenanceAuthorizationState.AUTHORIZED
                            if grant is not None
                            else RelevanceMaintenanceAuthorizationState.PERMISSION_NEEDED
                        ),
                        authority_id=prepared.target_authority_id,
                        authority_mode_id=prepared.selected_authority.mode.id,
                        authority_scope=prepared.maintenance_authority_scope,
                        matching_active_grant=grant,
                    )
                )
            except RelevanceEmbeddingPermissionNeeded as exc:
                routes.append(
                    RelevanceMaintenanceAuthorizationRouteInspection(
                        source_plugin_id=source.source_plugin_id,
                        state=RelevanceMaintenanceAuthorizationState.UNAVAILABLE,
                        reason_code="relevance.maintenance.embedding_permission_needed",
                        embedding_permission=exc.permission,
                    )
                )
            except RelevanceSettingsReviewNeeded as exc:
                routes.append(
                    RelevanceMaintenanceAuthorizationRouteInspection(
                        source_plugin_id=source.source_plugin_id,
                        state=RelevanceMaintenanceAuthorizationState.UNAVAILABLE,
                        reason_code="relevance.maintenance.settings_release_stale",
                        settings_review=exc.review,
                    )
                )
            except (
                RelevanceHostProjectionMaintenanceUnavailable,
                CoreStorageUnavailable,
                ConversationStorageError,
            ):
                routes.append(
                    RelevanceMaintenanceAuthorizationRouteInspection(
                        source_plugin_id=source.source_plugin_id,
                        state=RelevanceMaintenanceAuthorizationState.UNAVAILABLE,
                        reason_code="relevance.maintenance.route_unavailable",
                    )
                )
        return RelevanceMaintenanceAuthorizationInspection(
            routes=tuple(sorted(routes, key=lambda route: route.source_plugin_id))
        )

    def grant_embedding(
        self,
        *,
        source_plugin_id: str,
        authority_scope_digest: str,
        embedding_binding_digest: str,
        authorize_exact_scope: bool,
    ) -> RelevanceMaintenanceAuthorizationInspection:
        if authorize_exact_scope is not True:
            raise RelevanceAuthorizationCeremonyRejected("Exact model access was not authorized.")
        route = next(
            (
                route
                for route in self.inspect().routes
                if route.source_plugin_id == source_plugin_id
            ),
            None,
        )
        if route is None:
            raise RelevanceAuthorizationCeremonyNotFound("Relevance source was not found.")
        permission = route.embedding_permission
        if (
            permission is None
            or permission.authority_scope.digest != authority_scope_digest
            or permission.binding_digest != embedding_binding_digest
        ):
            raise RelevanceAuthorizationCeremonyConflict("Selected embedding permission changed.")
        scope = permission.authority_scope
        self._mutate(
            lambda service, transaction: service.grant_in_current_transaction(
                scope=transaction,
                caller_plugin_id=permission.caller_plugin_id,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
                authority_scope_schema_id=scope.schema_id,
                authority_scope=scope.payload,
                authority_scope_digest=scope.digest,
                actor_id=RELEVANCE_AUTHORIZATION_ACTOR_ID,
            ),
            failure="Embedding model permission could not be granted.",
        )
        after = self.inspect()
        current = next((r for r in after.routes if r.source_plugin_id == source_plugin_id), None)
        if current is None or current.embedding_binding_digest != embedding_binding_digest:
            raise RelevanceAuthorizationCeremonyUnavailable(
                "Embedding authorization could not be verified; refresh permissions."
            )
        return after

    def grant(
        self,
        *,
        source_plugin_id: str,
        authority_scope_digest: str,
        authorize_exact_scope: bool,
    ) -> RelevanceMaintenanceAuthorizationInspection:
        if authorize_exact_scope is not True:
            raise RelevanceAuthorizationCeremonyRejected(
                "Exact relevance maintenance authority was not authorized."
            )
        before = self.inspect()
        route = _require_route(
            before,
            source_plugin_id=source_plugin_id,
            authority_scope_digest=authority_scope_digest,
        )
        if route.state is RelevanceMaintenanceAuthorizationState.UNAVAILABLE:
            raise RelevanceAuthorizationCeremonyUnavailable(
                "The selected relevance maintenance route is unavailable."
            )
        scope = route.authority_scope
        if scope is None or scope.digest != authority_scope_digest:
            raise RelevanceAuthorizationCeremonyConflict(
                "The selected maintenance authority scope is no longer current."
            )
        if route.state is RelevanceMaintenanceAuthorizationState.PERMISSION_NEEDED:
            self._grant(scope)
        return self._require_postcondition(
            source_plugin_id=source_plugin_id,
            authority_scope_digest=authority_scope_digest,
            expected_state=RelevanceMaintenanceAuthorizationState.AUTHORIZED,
        )

    def revoke(
        self,
        *,
        source_plugin_id: str,
        authority_scope_digest: str,
        revoke_exact_scope: bool,
    ) -> RelevanceMaintenanceAuthorizationInspection:
        if revoke_exact_scope is not True:
            raise RelevanceAuthorizationCeremonyRejected(
                "Exact relevance maintenance revocation was not confirmed."
            )
        before = self.inspect()
        route = _require_route(
            before,
            source_plugin_id=source_plugin_id,
            authority_scope_digest=authority_scope_digest,
        )
        if route.state is RelevanceMaintenanceAuthorizationState.UNAVAILABLE:
            raise RelevanceAuthorizationCeremonyUnavailable(
                "The selected relevance maintenance route is unavailable."
            )
        if route.state is RelevanceMaintenanceAuthorizationState.AUTHORIZED:
            self._revoke(authority_scope_digest)
        return self._require_postcondition(
            source_plugin_id=source_plugin_id,
            authority_scope_digest=authority_scope_digest,
            expected_state=RelevanceMaintenanceAuthorizationState.PERMISSION_NEEDED,
        )

    def _grant(
        self,
        scope: RelevanceHostProjectionMaintenanceAuthorityScope,
    ) -> None:
        self._mutate(
            lambda service, transaction: service.grant_in_current_transaction(
                scope=transaction,
                caller_plugin_id=(RELEVANCE_HOST_PROJECTION_MAINTENANCE_CALLER_PLUGIN_ID),
                capability_name=RELEVANCE_HOST_PROJECTION_MAINTENANCE_PERMISSION_NAME,
                risk_class=RELEVANCE_HOST_PROJECTION_MAINTENANCE_REQUIRED_RISK_CLASS,
                authority_scope_schema_id=scope.schema_id,
                authority_scope=scope.payload,
                authority_scope_digest=scope.digest,
                actor_id=RELEVANCE_AUTHORIZATION_ACTOR_ID,
            ),
            failure="Relevance maintenance authority could not be granted.",
        )

    def _revoke(self, scope_digest: str) -> None:
        self._mutate(
            lambda service, transaction: service.revoke_in_current_transaction(
                scope=transaction,
                caller_plugin_id=(RELEVANCE_HOST_PROJECTION_MAINTENANCE_CALLER_PLUGIN_ID),
                capability_name=RELEVANCE_HOST_PROJECTION_MAINTENANCE_PERMISSION_NAME,
                risk_class=RELEVANCE_HOST_PROJECTION_MAINTENANCE_REQUIRED_RISK_CLASS,
                authority_scope_schema_id=(
                    RELEVANCE_HOST_PROJECTION_MAINTENANCE_AUTHORITY_SCOPE_SCHEMA_ID
                ),
                authority_scope_digest=scope_digest,
                actor_id=RELEVANCE_AUTHORIZATION_ACTOR_ID,
            ),
            failure="Relevance maintenance authority could not be revoked.",
        )

    def _mutate(self, operation, *, failure: str) -> None:
        try:
            with self._storage.open() as storage, storage.transaction() as transaction:
                result = operation(
                    ScopedPermissionGrantService(
                        grants=storage.grants,
                        events=storage.source.events,
                        transactions=storage.source.transactions,
                    ),
                    transaction,
                )
                record = result.record if type(result) is ScopedPermissionRevokeResult else result
                if record is not None:
                    current = storage.permission_record(
                        caller_plugin_id=record.caller_plugin_id,
                        capability_name=record.capability_name,
                        risk_class=record.risk_class,
                        authority_scope_schema_id=record.authority_scope_schema_id,
                        authority_scope_digest=record.authority_scope_digest,
                    )
                    if current != record:
                        raise ScopedPermissionValidationError("Permission readback changed.")
        except (
            EventValidationError,
            ValueError,
            PermissionValidationError,
            ScopedPermissionValidationError,
            TransactionError,
            CoreStorageUnavailable,
            ConversationStorageError,
            ScopedPermissionGrantReadError,
        ) as exc:
            raise RelevanceAuthorizationCeremonyUnavailable(failure) from exc

    def _require_postcondition(
        self,
        *,
        source_plugin_id: str,
        authority_scope_digest: str,
        expected_state: RelevanceMaintenanceAuthorizationState,
    ) -> RelevanceMaintenanceAuthorizationInspection:
        after = self.inspect()
        route = _require_route(
            after,
            source_plugin_id=source_plugin_id,
            authority_scope_digest=authority_scope_digest,
        )
        if route.state is not expected_state:
            raise RelevanceAuthorizationCeremonyConflict(
                "The maintenance route changed while the command was applied."
            )
        return after


def _require_route(
    inspection: RelevanceMaintenanceAuthorizationInspection,
    *,
    source_plugin_id: str,
    authority_scope_digest: str,
) -> RelevanceMaintenanceAuthorizationRouteInspection:
    matches = tuple(
        route for route in inspection.routes if route.source_plugin_id == source_plugin_id
    )
    if not matches:
        raise RelevanceAuthorizationCeremonyNotFound(
            "The selected relevance maintenance source was not found."
        )
    if len(matches) != 1:
        raise RelevanceAuthorizationCeremonyUnavailable(
            "Relevance maintenance source selection is ambiguous."
        )
    route = matches[0]
    if route.authority_scope_digest != authority_scope_digest:
        raise RelevanceAuthorizationCeremonyConflict(
            "The selected relevance maintenance scope is no longer current."
        )
    return route


__all__ = (
    "RelevanceMaintenanceAuthorizationCeremony",
    "RelevanceMaintenanceAuthorizationInspection",
    "RelevanceMaintenanceAuthorizationRouteInspection",
    "RelevanceMaintenanceAuthorizationState",
)
