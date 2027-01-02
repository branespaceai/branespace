"""Explicit operator ceremony for exact relevance-query authority scopes."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    RelevanceQueryMode,
    RelevanceRouteKind,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
)
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_REQUEST_SCHEMA_ID,
    RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
    RELEVANCE_QUERY_SCHEMA_VERSION,
    RelevanceQueryAuthorityScope,
    RelevanceQueryOperationSeal,
    RelevanceQueryRequest,
    relevance_query_request_digest,
    relevance_query_route_digest,
    validate_relevance_query_request_for_grant,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.services.permissions.scoped_grants import effective_scoped_grant

from ..sources.routes import SealedRelevanceRoute

RELEVANCE_AUTHORIZATION_ACTOR_ID = "local.node.operator"
SPATIAL_RELEVANCE_CALLER_PLUGIN_ID = "ai.branespace.shell.spatial"
SPATIAL_RELEVANCE_PURPOSE_ID = "spatial.conversation.relevance.v1"
RelevanceGrantState = tuple[ScopedPermissionGrantRecord | None, int | None]

_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")


def query_grant_remains_current(
    request: RelevanceQueryRequest,
    sealed_route: SealedRelevanceRoute,
    *,
    is_current: Callable[[ScopedPermissionGrant], bool],
    grant: ScopedPermissionGrant,
    expected_route: SealedRelevanceRoute,
) -> bool:
    if sealed_route is not expected_route:
        return False
    try:
        validate_relevance_query_request_for_grant(request, grant)
        return is_current(grant) is True
    except BaseException:
        return False


class RelevanceAuthorizationRouteState(StrEnum):
    NOT_DECLARED = "not_declared"
    NOT_PARTICIPATING = "not_participating"
    UNAVAILABLE = "unavailable"
    PERMISSION_NEEDED = "permission_needed"
    AUTHORIZED = "authorized"


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceAuthorizationRouteInspection:
    source_plugin_id: str
    authority_id: str | None
    authority_mode_id: str | None
    route_kind: RelevanceRouteKind | None
    state: RelevanceAuthorizationRouteState
    reason_code: str | None = None
    authority_scope: RelevanceQueryAuthorityScope | None = field(default=None, repr=False)
    authority_scope_digest: str | None = None
    disclosure_class: str | None = None
    destination_id: str | None = None
    data_egress_class: str | None = None
    matching_active_grant: ScopedPermissionGrant | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        _identifier("source_plugin_id", self.source_plugin_id)
        if type(self.state) is not RelevanceAuthorizationRouteState:
            raise ValueError("relevance authorization route state is invalid")
        authority_values = (self.authority_id, self.authority_mode_id, self.route_kind)
        authority_present = all(value is not None for value in authority_values)
        if any(value is not None for value in authority_values) and not authority_present:
            raise ValueError("relevance authorization route identity is incomplete")
        if authority_present and (
            _identifier("authority_mode_id", self.authority_mode_id) != self.authority_mode_id
            or self.authority_id != f"{self.source_plugin_id}/{self.authority_mode_id}"
            or type(self.route_kind) is not RelevanceRouteKind
        ):
            raise ValueError("relevance authorization route identity is invalid")
        scope = self.authority_scope
        if scope is not None:
            if type(scope) is not RelevanceQueryAuthorityScope or (
                self.authority_scope_digest != scope.digest
                or self.disclosure_class != scope.disclosure_class
                or self.destination_id != scope.payload["destination"]["destination_id"]
                or self.data_egress_class != scope.payload["destination"]["egress_class"]
            ):
                raise ValueError("relevance authorization scope projection is inconsistent")
        elif any(
            value is not None
            for value in (
                self.authority_scope_digest,
                self.disclosure_class,
                self.destination_id,
                self.data_egress_class,
                self.matching_active_grant,
            )
        ):
            raise ValueError("scope-free relevance route exposes authorization facts")
        if scope is not None and not authority_present:
            raise ValueError("relevance authorization scope requires its exact route")
        if self.state is RelevanceAuthorizationRouteState.AUTHORIZED and (
            not authority_present or scope is None or self.matching_active_grant is None
        ):
            raise ValueError("authorized relevance route requires its exact active grant")
        if self.state is RelevanceAuthorizationRouteState.PERMISSION_NEEDED and (
            not authority_present or scope is None or self.matching_active_grant is not None
        ):
            raise ValueError("permission-needed relevance route requires an ungranted scope")
        if self.matching_active_grant is not None and (
            self.matching_active_grant.authority_scope_digest != self.authority_scope_digest
            or self.state is not RelevanceAuthorizationRouteState.AUTHORIZED
        ):
            raise ValueError("matching relevance grant is inconsistent")
        if self.state is RelevanceAuthorizationRouteState.NOT_DECLARED and (
            authority_present or scope is not None or self.reason_code is not None
        ):
            raise ValueError("inactive relevance route cannot expose scope or failure facts")
        if self.state is RelevanceAuthorizationRouteState.NOT_PARTICIPATING and (
            not authority_present
            or self.route_kind is not RelevanceRouteKind.NOT_PARTICIPATING
            or scope is not None
            or self.reason_code is not None
        ):
            raise ValueError("nonparticipating relevance route is inconsistent")
        if self.state is RelevanceAuthorizationRouteState.UNAVAILABLE:
            _identifier("reason_code", self.reason_code)
            if authority_present and self.route_kind is RelevanceRouteKind.NOT_PARTICIPATING:
                raise ValueError("unavailable relevance route kind is inconsistent")
        elif self.reason_code is not None:
            raise ValueError("only an unavailable route may carry a reason")


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceAuthorizationInspection:
    routes: tuple[RelevanceAuthorizationRouteInspection, ...] = field(repr=False)

    def __post_init__(self) -> None:
        if type(self.routes) is not tuple or not all(
            type(route) is RelevanceAuthorizationRouteInspection for route in self.routes
        ):
            raise ValueError("relevance authorization routes are malformed")
        identities = tuple(route.source_plugin_id for route in self.routes)
        if identities != tuple(sorted(identities)) or len(set(identities)) != len(identities):
            raise ValueError("relevance authorization routes must be uniquely sorted")


class RelevanceAuthorizationCeremonyError(RuntimeError):
    pass


class RelevanceAuthorizationCeremonyNotFound(RelevanceAuthorizationCeremonyError):
    pass


class RelevanceAuthorizationCeremonyRejected(RelevanceAuthorizationCeremonyError):
    pass


class RelevanceAuthorizationCeremonyConflict(RelevanceAuthorizationCeremonyError):
    pass


class RelevanceAuthorizationCeremonyUnavailable(RelevanceAuthorizationCeremonyError):
    pass


class RelevanceAuthorizationInspector(Protocol):
    def inspect_authorization(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        caller_coordinate: str,
    ) -> RelevanceAuthorizationInspection: ...


def retained_grant_for_revoke(*, history, read, grant, scope):
    """Select only the exact inactive historical grant for explicit owner revocation."""
    if history is None or history.transition_sequence is None:
        return None
    state = read(grant)
    record, revision = state
    if record is None or effective_scoped_grant(history, record, revision) is not None:
        return None
    if record.to_grant() != grant or record.authority_scope != scope.payload:
        raise RelevanceAuthorizationCeremonyConflict("Reviewed relevance permission changed.")
    return state


class RelevanceAuthorizationCeremony:
    """Derive scopes server-side and mutate only the selected exact current route."""

    def __init__(
        self,
        *,
        inspector: RelevanceAuthorizationInspector,
        change_authority: Callable[..., RelevanceGrantState | None],
        read_grant_state: Callable[[ScopedPermissionGrant], RelevanceGrantState] | None = None,
        history: CoreHistoryAdmission | None = None,
    ) -> None:
        if not callable(getattr(inspector, "inspect_authorization", None)):
            raise TypeError("relevance authorization inspector is unavailable")
        self._inspector = inspector
        if not callable(change_authority):
            raise TypeError("relevance authorization mutation is unavailable")
        self._apply_change = change_authority
        self._read_grant_state = read_grant_state
        self._history = history

    def read_grant_state(self, grant: ScopedPermissionGrant) -> RelevanceGrantState:
        """Read the exact canonical occurrence without granting or querying content."""
        if self._read_grant_state is None or type(grant) is not ScopedPermissionGrant:
            raise RelevanceAuthorizationCeremonyUnavailable("Grant review is unavailable.")
        try:
            return self._read_grant_state(grant)
        except Exception as exc:
            raise RelevanceAuthorizationCeremonyUnavailable("Grant review is unavailable.") from exc

    def inspect(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        caller_coordinate: str,
    ) -> RelevanceAuthorizationInspection:
        try:
            inspection = self._inspector.inspect_authorization(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                caller_coordinate=caller_coordinate,
            )
        except Exception as exc:
            raise RelevanceAuthorizationCeremonyUnavailable(
                "Relevance authorization inspection is unavailable."
            ) from exc
        if type(inspection) is not RelevanceAuthorizationInspection:
            raise RelevanceAuthorizationCeremonyUnavailable(
                "Relevance authorization inspection is unavailable."
            )
        return inspection

    def grant(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        source_plugin_id: str,
        authority_scope_digest: str,
        authorize_exact_scope: bool,
        caller_coordinate: str,
        expected_grant_state: RelevanceGrantState | None = None,
        return_grant_state: bool = False,
        require_review_current: Callable[..., None] | None = None,
    ) -> (
        RelevanceAuthorizationInspection
        | tuple[RelevanceAuthorizationInspection, RelevanceGrantState]
    ):
        if authorize_exact_scope is not True:
            raise RelevanceAuthorizationCeremonyRejected(
                "Exact relevance-query authority was not authorized."
            )
        before = self.inspect(
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            caller_coordinate=caller_coordinate,
        )
        route = _require_route(
            before,
            source_plugin_id=source_plugin_id,
            authority_scope_digest=authority_scope_digest,
        )
        if route.state is RelevanceAuthorizationRouteState.UNAVAILABLE:
            raise RelevanceAuthorizationCeremonyUnavailable(
                "The selected relevance route is unavailable."
            )
        if route.state not in {
            RelevanceAuthorizationRouteState.PERMISSION_NEEDED,
            RelevanceAuthorizationRouteState.AUTHORIZED,
        }:
            raise RelevanceAuthorizationCeremonyRejected(
                "The selected relevance route cannot be authorized."
            )
        scope = route.authority_scope
        if scope is None or scope.digest != authority_scope_digest:
            raise RelevanceAuthorizationCeremonyConflict(
                "The selected relevance authority scope is no longer current."
            )
        applied_state = None
        if (
            route.state is RelevanceAuthorizationRouteState.PERMISSION_NEEDED
            or expected_grant_state is not None
            or return_grant_state
            or require_review_current is not None
        ):
            applied_state = self._change(
                scope,
                active=True,
                expected_grant_state=expected_grant_state,
                require_review_current=require_review_current,
            )
        after = self._require_postcondition(
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            source_plugin_id=source_plugin_id,
            authority_scope_digest=authority_scope_digest,
            expected_state=RelevanceAuthorizationRouteState.AUTHORIZED,
            caller_coordinate=caller_coordinate,
        )
        if return_grant_state:
            if applied_state is None:
                raise RelevanceAuthorizationCeremonyUnavailable(
                    "Relevance grant occurrence could not be verified."
                )
            return after, applied_state
        return after

    def revoke(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        source_plugin_id: str,
        authority_scope_digest: str,
        revoke_exact_scope: bool,
        caller_coordinate: str,
    ) -> RelevanceAuthorizationInspection:
        if revoke_exact_scope is not True:
            raise RelevanceAuthorizationCeremonyRejected(
                "Exact relevance-query authority revocation was not confirmed."
            )
        before = self.inspect(
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            caller_coordinate=caller_coordinate,
        )
        route = _require_route(
            before,
            source_plugin_id=source_plugin_id,
            authority_scope_digest=authority_scope_digest,
        )
        if route.state is RelevanceAuthorizationRouteState.UNAVAILABLE:
            raise RelevanceAuthorizationCeremonyUnavailable(
                "The selected relevance route is unavailable."
            )
        if route.state not in {
            RelevanceAuthorizationRouteState.PERMISSION_NEEDED,
            RelevanceAuthorizationRouteState.AUTHORIZED,
        }:
            raise RelevanceAuthorizationCeremonyRejected(
                "The selected relevance route has no revocable authority."
            )
        scope = route.authority_scope
        if scope is None:
            raise RelevanceAuthorizationCeremonyConflict("Relevance authority scope changed.")
        if route.state is RelevanceAuthorizationRouteState.AUTHORIZED:
            self._change(scope, active=False)
        else:
            retained = retained_grant_for_revoke(
                history=self._history,
                read=self.read_grant_state,
                grant=ScopedPermissionGrant(
                    SPATIAL_RELEVANCE_CALLER_PLUGIN_ID,
                    RELEVANCE_QUERY_CAPABILITY_NAME,
                    RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
                    RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
                    scope.digest,
                ),
                scope=scope,
            )
            if retained is not None:
                self._change(scope, active=False, expected_grant_state=retained)
        return self._require_postcondition(
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            source_plugin_id=source_plugin_id,
            authority_scope_digest=authority_scope_digest,
            expected_state=RelevanceAuthorizationRouteState.PERMISSION_NEEDED,
            caller_coordinate=caller_coordinate,
        )

    def _change(
        self,
        scope: RelevanceQueryAuthorityScope,
        *,
        active: bool,
        expected_grant_state: RelevanceGrantState | None = None,
        require_review_current: Callable[..., None] | None = None,
    ) -> RelevanceGrantState | None:
        try:
            guards = {}
            if expected_grant_state is not None:
                guards["expected_grant_state"] = expected_grant_state
            if require_review_current is not None:
                guards["require_review_current"] = require_review_current
            return self._apply_change(scope, active, **guards)
        except RelevanceAuthorizationCeremonyError:
            raise
        except Exception as exc:
            raise RelevanceAuthorizationCeremonyUnavailable(
                "Relevance-query authority could not be changed."
            ) from exc

    def _require_postcondition(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        source_plugin_id: str,
        authority_scope_digest: str,
        expected_state: RelevanceAuthorizationRouteState,
        caller_coordinate: str,
    ) -> RelevanceAuthorizationInspection:
        after = self.inspect(
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            caller_coordinate=caller_coordinate,
        )
        route = _require_route(
            after,
            source_plugin_id=source_plugin_id,
            authority_scope_digest=authority_scope_digest,
        )
        if route.state is not expected_state:
            raise RelevanceAuthorizationCeremonyConflict(
                "The relevance authority route changed while the command was applied."
            )
        return after


def build_relevance_query_request(
    *,
    caller_plugin_id: str,
    purpose_id: str,
    focus: Mapping[str, Any],
    sealed_route: SealedRelevanceRoute,
    query: Mapping[str, Any],
    target_classes: tuple[Mapping[str, Any], ...],
    authority_binding_digest: str,
    privacy_scope_digest: str,
    tenant_scope_digest: str,
    connection_binding_digest: str | None,
    corpus_id: str,
    corpus_revision: int,
    ranking: Mapping[str, Any],
    operation_id: str,
    operation_nonce: str,
    deadline_unix_ms: int,
    max_results: int,
) -> RelevanceQueryRequest:
    """Build one exact request from already prepared authoritative facts."""

    dataset = sealed_route.dataset
    provider = sealed_route.provider
    authority_kind = dataset.authority_mode.kind
    source_runtime = (
        {"kind": "none"}
        if sealed_route.source_runtime_artifact_revision is None
        else {
            "kind": "artifact",
            "artifact_digest": sealed_route.source_runtime_artifact_revision,
        }
    )
    settings = (
        {"kind": "none"}
        if sealed_route.settings_revision is None
        else {"kind": "revision", "revision": sealed_route.settings_revision}
    )
    if authority_kind is DomainRecordAuthorityKind.EXTERNAL_PROVIDER:
        if connection_binding_digest is None:
            raise ValueError("external relevance requires an exact connection binding.")
        connection = {"kind": "bound", "binding_digest": connection_binding_digest}
    else:
        if connection_binding_digest is not None:
            raise ValueError("local relevance cannot carry a connection binding.")
        connection = {"kind": "none"}
    query_space = (
        {
            "kind": "vector_space",
            "vector_space_digest": provider.vector_space_digest,
        }
        if provider.query_mode is RelevanceQueryMode.HOST_VECTOR
        else {"kind": "provider_private"}
    )
    caller = {"plugin_id": caller_plugin_id, "purpose_id": purpose_id}
    authority_id = f"{dataset.source_plugin_id}/{dataset.authority_mode.id}"
    route: dict[str, Any] = {
        "route_kind": provider.route_kind.value,
        "source_plugin_id": dataset.source_plugin_id,
        "source_plugin_version": sealed_route.source_plugin_version,
        "source_manifest_digest": sealed_route.source_manifest_digest,
        "source_runtime": source_runtime,
        "authority_kind": authority_kind.value,
        "authority_mode_id": dataset.authority_mode.id,
        "authority_id": authority_id,
        "authority_binding_digest": authority_binding_digest,
        "settings": settings,
        "connection": connection,
        "query_mode": provider.query_mode.value,
        "query_space": query_space,
        "provider_id": provider.provider_id,
        "provider_plugin_id": provider.provider_plugin_id,
        "provider_class": provider.provider_class,
        "provider_plugin_version": provider.provider_plugin_version,
        "provider_manifest_digest": provider.provider_manifest_digest,
        "provider_runtime_artifact_digest": provider.provider_runtime_artifact_digest,
        "contract_id": sealed_route.contract_id,
        "contract_digest": sealed_route.contract_digest,
        "privacy_scope_digest": privacy_scope_digest,
        "tenant_scope_digest": tenant_scope_digest,
        "authority_scope_schema_id": RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
        "authority_scope_digest": "",
        "corpus_id": corpus_id,
        "corpus_revision": corpus_revision,
        "destination": {
            "destination_id": provider.destination_id,
            "egress_class": provider.data_egress_class,
        },
        "ranking": to_json_compatible(ranking),
    }
    query_value = to_json_compatible(query)
    if not isinstance(query_value, dict):
        raise ValueError("query must be a JSON object.")
    authority_scope = build_relevance_query_authority_scope_for_caller(
        caller_plugin_id=caller_plugin_id,
        purpose_id=purpose_id,
        sealed_route=sealed_route,
        query=query_value,
        authority_binding_digest=authority_binding_digest,
        privacy_scope_digest=privacy_scope_digest,
        tenant_scope_digest=tenant_scope_digest,
        connection_binding_digest=connection_binding_digest,
        corpus_id=corpus_id,
    )
    route["authority_scope_digest"] = authority_scope.digest
    route["route_digest"] = relevance_query_route_digest(route)
    request_body: dict[str, Any] = {
        "schema_id": RELEVANCE_QUERY_REQUEST_SCHEMA_ID,
        "schema_version": RELEVANCE_QUERY_SCHEMA_VERSION,
        "operation_id": operation_id,
        "caller": caller,
        "authority_scope": to_json_compatible(authority_scope.payload),
        "focus": to_json_compatible(focus),
        "query": query_value,
        "target_classes": [to_json_compatible(item) for item in target_classes],
        "max_results": max_results,
        "route": route,
        "deadline_unix_ms": deadline_unix_ms,
    }
    request_digest = relevance_query_request_digest(request_body)
    operation_seal = RelevanceQueryOperationSeal.from_payload(
        {
            "schema_version": RELEVANCE_QUERY_SCHEMA_VERSION,
            "operation_nonce": operation_nonce,
            "operation_id": operation_id,
            "caller_plugin_id": caller_plugin_id,
            "capability_name": RELEVANCE_QUERY_CAPABILITY_NAME,
            "risk_class": RELEVANCE_QUERY_REQUIRED_RISK_CLASS.value,
            "deadline_unix_ms": deadline_unix_ms,
            "request_digest": request_digest,
            "authority_scope_schema_id": RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
            "authority_scope_digest": authority_scope.digest,
            "route_digest": route["route_digest"],
        }
    )
    return RelevanceQueryRequest.from_payload(
        {**request_body, "operation_seal": to_json_compatible(operation_seal.payload)}
    )


def build_relevance_query_authority_scope_for_caller(
    *,
    caller_plugin_id: str,
    purpose_id: str,
    sealed_route: SealedRelevanceRoute,
    query: Mapping[str, Any],
    authority_binding_digest: str,
    privacy_scope_digest: str,
    tenant_scope_digest: str,
    connection_binding_digest: str | None,
    corpus_id: str,
) -> RelevanceQueryAuthorityScope:
    """Build one content-free stable scope without fabricating query focus facts."""

    _identifier("caller_plugin_id", caller_plugin_id)
    _identifier("purpose_id", purpose_id)
    if type(sealed_route) is not SealedRelevanceRoute:
        raise ValueError("relevance authority scope inputs are unavailable")
    dataset = sealed_route.dataset
    provider = sealed_route.provider
    source_runtime = (
        {"kind": "none"}
        if sealed_route.source_runtime_artifact_revision is None
        else {
            "kind": "artifact",
            "artifact_digest": sealed_route.source_runtime_artifact_revision,
        }
    )
    settings = (
        {"kind": "none"}
        if sealed_route.settings_revision is None
        else {"kind": "revision", "revision": sealed_route.settings_revision}
    )
    if dataset.authority_mode.kind is DomainRecordAuthorityKind.EXTERNAL_PROVIDER:
        if connection_binding_digest is None:
            raise ValueError("external relevance requires an exact connection binding")
        connection = {"kind": "bound", "binding_digest": connection_binding_digest}
    else:
        if connection_binding_digest is not None:
            raise ValueError("local relevance cannot carry a connection binding")
        connection = {"kind": "none"}
    query_value = to_json_compatible(query)
    if type(query_value) is not dict or query_value.get("mode") != provider.query_mode.value:
        raise ValueError("relevance query descriptor does not match the sealed route")
    disclosure = (
        {
            "class": "query_vector",
            "vector_space_digest": provider.vector_space_digest,
        }
        if provider.query_mode is RelevanceQueryMode.HOST_VECTOR
        else {
            "class": "query_content",
            "modality": query_value.get("modality"),
            "material_class": query_value.get("material_class"),
        }
    )
    return RelevanceQueryAuthorityScope.from_payload(
        {
            "schema_version": RELEVANCE_QUERY_SCHEMA_VERSION,
            "caller": {"plugin_id": caller_plugin_id, "purpose_id": purpose_id},
            "authority": {
                "kind": dataset.authority_mode.kind.value,
                "mode_id": dataset.authority_mode.id,
                "authority_id": f"{dataset.source_plugin_id}/{dataset.authority_mode.id}",
                "binding_digest": authority_binding_digest,
            },
            "source": {
                "plugin_id": dataset.source_plugin_id,
                "plugin_version": sealed_route.source_plugin_version,
                "manifest_digest": sealed_route.source_manifest_digest,
                "runtime": source_runtime,
            },
            "settings": settings,
            "connection": connection,
            "provider": {
                "provider_id": provider.provider_id,
                "plugin_id": provider.provider_plugin_id,
                "provider_class": provider.provider_class,
                "plugin_version": provider.provider_plugin_version,
                "manifest_digest": provider.provider_manifest_digest,
                "runtime_artifact_digest": provider.provider_runtime_artifact_digest,
            },
            "contract": {
                "contract_id": sealed_route.contract_id,
                "contract_digest": sealed_route.contract_digest,
            },
            "corpus_id": corpus_id,
            "privacy_scope_digest": privacy_scope_digest,
            "tenant_scope_digest": tenant_scope_digest,
            "route_kind": provider.route_kind.value,
            "query_mode": provider.query_mode.value,
            "disclosure": disclosure,
            "destination": {
                "destination_id": provider.destination_id,
                "egress_class": provider.data_egress_class,
            },
        }
    )


def _require_route(
    inspection: RelevanceAuthorizationInspection,
    *,
    source_plugin_id: str,
    authority_scope_digest: str,
) -> RelevanceAuthorizationRouteInspection:
    by_source = tuple(
        route for route in inspection.routes if route.source_plugin_id == source_plugin_id
    )
    if not by_source:
        raise RelevanceAuthorizationCeremonyNotFound("The relevance source was not found.")
    if len(by_source) != 1:
        raise RelevanceAuthorizationCeremonyUnavailable("The relevance source route is ambiguous.")
    route = by_source[0]
    if route.authority_scope_digest != authority_scope_digest:
        raise RelevanceAuthorizationCeremonyConflict(
            "The selected relevance authority scope is no longer current."
        )
    return route


def _identifier(field_name: str, value: object) -> str:
    if type(value) is not str or _IDENTIFIER_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field_name} is invalid")
    return value


__all__ = tuple(name for name in globals() if name.startswith("RelevanceAuthorization"))
