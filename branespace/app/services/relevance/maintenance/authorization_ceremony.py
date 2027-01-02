"""Operator ceremony for exact host-local relevance maintenance authority."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path

from branespace.app.services.extensions.management.lifecycle.queries import (
    configuration_facts_for_session,
)
from branespace.app.services.governance.connections.lifecycle.dtos import ConnectionDefinitionReview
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
    effective_scoped_grant,
)

from ..query.authorization import (
    RELEVANCE_AUTHORIZATION_ACTOR_ID,
    RelevanceAuthorizationCeremonyConflict,
    RelevanceAuthorizationCeremonyNotFound,
    RelevanceAuthorizationCeremonyRejected,
    RelevanceAuthorizationCeremonyUnavailable,
    RelevanceGrantState,
    retained_grant_for_revoke,
)
from .authorization import (
    active_relevance_host_projection_maintenance_grant,
)
from .contracts import (
    RelevanceConnectionReviewNeeded,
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
    connection_review: ConnectionDefinitionReview | None = None

    def __post_init__(self) -> None:
        if (
            type(self.source_plugin_id) is not str
            or not self.source_plugin_id
            or type(self.state) is not RelevanceMaintenanceAuthorizationState
        ):
            raise ValueError("relevance maintenance authorization route is invalid")
        if self.state is RelevanceMaintenanceAuthorizationState.UNAVAILABLE:
            if (self.connection_review is not None) != (
                self.reason_code == "relevance.maintenance.connection_definition_changed"
            ):
                raise ValueError("connection review prerequisite is inconsistent")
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
        if any(
            value is not None
            for value in (self.embedding_permission, self.settings_review, self.connection_review)
        ):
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
        configure_embedding_space=None,
    ) -> None:
        self._app_home = resolve_home(app_home)
        if type(planner) is not RelevanceHostProjectionPlanner:
            raise TypeError("relevance maintenance authorization planner is unavailable")
        self._configure_embedding_space = configure_embedding_space
        self._planner = planner
        self._storage = planner._storage

    def read_grant_state(self, grant: ScopedPermissionGrant) -> RelevanceGrantState:
        """Read the exact canonical occurrence without granting or indexing content."""
        if type(grant) is not ScopedPermissionGrant:
            raise RelevanceAuthorizationCeremonyRejected("Grant review identity is invalid.")
        try:
            with self._storage.read() as storage:
                return storage.grants.get_current_with_event_revision(**asdict(grant))
        except Exception as exc:
            raise RelevanceAuthorizationCeremonyUnavailable("Grant review is unavailable.") from exc

    def configuration_state(self, route: RelevanceMaintenanceAuthorizationRouteInspection):
        """Detach the selected source/provider configuration for an exact review."""
        plugin_ids = _configuration_plugin_ids(route)
        return self._capture_configuration(plugin_ids)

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
                with self._storage.read() as storage:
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
            except RelevanceConnectionReviewNeeded as exc:
                routes.append(
                    RelevanceMaintenanceAuthorizationRouteInspection(
                        source_plugin_id=source.source_plugin_id,
                        state=RelevanceMaintenanceAuthorizationState.UNAVAILABLE,
                        reason_code="relevance.maintenance.connection_definition_changed",
                        connection_review=exc.review,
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
        expected_grant_state: RelevanceGrantState | None = None,
        expected_configuration_state=None,
        return_grant_state: bool = False,
        require_review_current: Callable[..., None] | None = None,
    ) -> (
        RelevanceMaintenanceAuthorizationInspection
        | tuple[RelevanceMaintenanceAuthorizationInspection, RelevanceGrantState]
    ):
        if authorize_exact_scope is not True:
            raise RelevanceAuthorizationCeremonyRejected("Exact model access was not authorized.")
        route = next(
            (
                route
                for route in self.inspect(source_plugin_ids=frozenset({source_plugin_id})).routes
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
        configuration = None
        if expected_grant_state is not None or expected_configuration_state is not None:
            configuration = self._review_configuration(route, expected_configuration_state)
            current = next(
                (
                    r
                    for r in self.inspect(source_plugin_ids=frozenset({source_plugin_id})).routes
                    if r.source_plugin_id == source_plugin_id
                ),
                None,
            )
            if current is None or current.embedding_permission != permission:
                raise RelevanceAuthorizationCeremonyConflict(
                    "Selected embedding permission changed."
                )
        applied_state = self._mutate(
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
            expected_grant=ScopedPermissionGrant(
                caller_plugin_id=permission.caller_plugin_id,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
                authority_scope_schema_id=scope.schema_id,
                authority_scope_digest=scope.digest,
            ),
            expected_grant_state=expected_grant_state,
            expected_configuration=configuration,
            require_review_current=require_review_current,
        )
        after = self.inspect()
        current = next((r for r in after.routes if r.source_plugin_id == source_plugin_id), None)
        if current is None or current.embedding_binding_digest != embedding_binding_digest:
            raise RelevanceAuthorizationCeremonyUnavailable(
                "Embedding authorization could not be verified; refresh permissions."
            )
        return (after, applied_state) if return_grant_state else after

    def grant(
        self,
        *,
        source_plugin_id: str,
        authority_scope_digest: str,
        authorize_exact_scope: bool,
        expected_grant_state: RelevanceGrantState | None = None,
        expected_configuration_state=None,
        return_grant_state: bool = False,
        require_review_current: Callable[..., None] | None = None,
    ) -> (
        RelevanceMaintenanceAuthorizationInspection
        | tuple[RelevanceMaintenanceAuthorizationInspection, RelevanceGrantState]
    ):
        if authorize_exact_scope is not True:
            raise RelevanceAuthorizationCeremonyRejected(
                "Exact relevance maintenance authority was not authorized."
            )
        before = self.inspect(source_plugin_ids=frozenset({source_plugin_id}))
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
        configuration = None
        if expected_grant_state is not None or expected_configuration_state is not None:
            configuration = self._review_configuration(route, expected_configuration_state)
            _require_route(
                self.inspect(source_plugin_ids=frozenset({source_plugin_id})),
                source_plugin_id=source_plugin_id,
                authority_scope_digest=authority_scope_digest,
            )
        applied_state = None
        if (
            route.state is RelevanceMaintenanceAuthorizationState.PERMISSION_NEEDED
            or expected_grant_state is not None
            or expected_configuration_state is not None
            or return_grant_state
            or require_review_current is not None
        ):
            applied_state = self._grant(
                scope,
                expected_grant_state=expected_grant_state,
                expected_configuration=configuration,
                require_review_current=require_review_current,
            )
        after = self._require_postcondition(
            source_plugin_id=source_plugin_id,
            authority_scope_digest=authority_scope_digest,
            expected_state=RelevanceMaintenanceAuthorizationState.AUTHORIZED,
        )
        if self._configure_embedding_space is not None:
            sources, records = self._planner.source_catalogs()
            source = next(
                (item for item in sources if item.source_plugin_id == source_plugin_id), None
            )
            if source is None:
                raise RelevanceAuthorizationCeremonyConflict("The selected source changed.")
            prepared = self._planner.prepare_authorization_route(
                source=source, records=records.get(source_plugin_id, ()), generation=None
            )
            if prepared.maintenance_authority_scope != scope:
                raise RelevanceAuthorizationCeremonyConflict(
                    "The selected embedding configuration changed."
                )
            self._configure_embedding_space(prepared)
        return (after, applied_state) if return_grant_state else after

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
        before = self.inspect(source_plugin_ids=frozenset({source_plugin_id}))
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
        else:
            scope = route.authority_scope
            retained = retained_grant_for_revoke(
                history=self._storage.history,
                read=self.read_grant_state,
                grant=scope.grant,
                scope=scope,
            )
            if retained is not None:
                self._revoke(
                    authority_scope_digest,
                    expected_grant=scope.grant,
                    expected_grant_state=retained,
                )
        return self._require_postcondition(
            source_plugin_id=source_plugin_id,
            authority_scope_digest=authority_scope_digest,
            expected_state=RelevanceMaintenanceAuthorizationState.PERMISSION_NEEDED,
        )

    def _grant(
        self,
        scope: RelevanceHostProjectionMaintenanceAuthorityScope,
        *,
        expected_grant_state: RelevanceGrantState | None = None,
        expected_configuration=None,
        require_review_current: Callable[..., None] | None = None,
    ) -> RelevanceGrantState:
        return self._mutate(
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
            expected_grant=scope.grant,
            expected_grant_state=expected_grant_state,
            expected_configuration=expected_configuration,
            require_review_current=require_review_current,
        )

    def _revoke(self, scope_digest: str, *, expected_grant=None, expected_grant_state=None) -> None:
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
            expected_grant=expected_grant,
            expected_grant_state=expected_grant_state,
        )

    def _capture_configuration(self, plugin_ids):
        # Derive the exact scope again after this read. The writer checks the same
        # source/provider settings and activation occurrences before applying it.
        with self._storage.read() as storage:
            return plugin_ids, _configuration_state(storage, plugin_ids)

    def _review_configuration(self, route, expected):
        if expected is None:
            return self.configuration_state(route)
        if (
            type(expected) is not tuple
            or len(expected) != 2
            or expected[0] != _configuration_plugin_ids(route)
        ):
            raise RelevanceAuthorizationCeremonyConflict("Reviewed configuration scope changed.")
        return expected

    def _mutate(
        self,
        operation,
        *,
        failure: str,
        expected_grant: ScopedPermissionGrant | None = None,
        expected_grant_state: RelevanceGrantState | None = None,
        expected_configuration=None,
        require_review_current: Callable[..., None] | None = None,
    ) -> RelevanceGrantState:
        try:
            with self._storage.open() as storage, storage.transaction() as transaction:
                if require_review_current is not None:
                    require_review_current(storage_session=storage.source.session)
                if expected_configuration is not None:
                    plugin_ids, configuration = expected_configuration
                    if _configuration_state(storage, plugin_ids) != configuration:
                        raise RelevanceAuthorizationCeremonyConflict(
                            "Reviewed relevance settings or activation changed."
                        )
                if expected_grant_state is not None and (
                    expected_grant is None
                    or storage.grants.get_current_with_event_revision(**asdict(expected_grant))
                    != expected_grant_state
                ):
                    raise RelevanceAuthorizationCeremonyConflict(
                        "Reviewed relevance permission changed."
                    )
                result = operation(
                    ScopedPermissionGrantService(
                        grants=storage.grants,
                        events=storage.source.events,
                        transactions=storage.source.transactions,
                    ),
                    transaction,
                )
                record = result.record if type(result) is ScopedPermissionRevokeResult else result
                applied_state = (None, None)
                if record is not None:
                    applied_state = storage.grants.get_current_with_event_revision(
                        caller_plugin_id=record.caller_plugin_id,
                        capability_name=record.capability_name,
                        risk_class=record.risk_class,
                        authority_scope_schema_id=record.authority_scope_schema_id,
                        authority_scope_digest=record.authority_scope_digest,
                    )
                    if applied_state[0] != record or type(applied_state[1]) is not int:
                        raise ScopedPermissionValidationError("Permission readback changed.")
                    if effective_scoped_grant(storage.source.history, *applied_state) is None:
                        raise RelevanceAuthorizationCeremonyConflict(
                            "This permission predates the restore. Review the saved permission."
                        )
                if require_review_current is not None:
                    require_review_current(storage_session=storage.source.session)
                # Return this writer's occurrence after commit, never a later read
                # that could adopt a concurrent revoke/regrant as this command's work.
                return applied_state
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


def _configuration_plugin_ids(route):
    if type(route) is not RelevanceMaintenanceAuthorizationRouteInspection:
        raise RelevanceAuthorizationCeremonyRejected("Configuration review route is invalid.")
    scope = route.authority_scope
    if scope is not None:
        return frozenset(
            (scope.source_plugin_id, scope.provider_plugin_id, scope.embedding_provider_plugin_id)
        )
    permission = route.embedding_permission
    if permission is not None:
        return frozenset(
            (
                route.source_plugin_id,
                permission.caller_plugin_id,
                permission.authority_scope.payload["provider"]["provider_plugin_id"],
            )
        )
    raise RelevanceAuthorizationCeremonyRejected("Configuration review route is unavailable.")


def _configuration_state(storage, plugin_ids):
    session = storage.source.session
    records, statuses = configuration_facts_for_session(session)
    return (
        tuple(record for record in records if record.plugin_id in plugin_ids),
        tuple((key, statuses.get(key)) for key in sorted(plugin_ids)),
        tuple((key, session.settings.get(plugin_id=key)) for key in sorted(plugin_ids)),
    )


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
