"""Closed host-owned diagnosis for the final relevance response release fence."""

from __future__ import annotations

from enum import StrEnum
from threading import get_ident
from typing import Protocol

from branespace.kernel.domain.extensions.domain_record_authorities import DomainRecordAuthorityKind
from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
from branespace.kernel.domain.relevance.query_v1 import (
    RelevanceQueryRequest,
    RelevanceQueryResponse,
)

from ..runtime.authority_local_readiness import RelevanceAuthorityLocalReadinessResponse
from ..sources.routes import SealedRelevanceRoute


class RelevanceQueryResponseValidation(StrEnum):
    CURRENT = "current"
    LANE_UNAVAILABLE = "lane_unavailable"
    EXECUTION_BINDING_UNAVAILABLE = "execution_binding_unavailable"
    CLAIMS_UNAVAILABLE = "claims_unavailable"
    AUTHORITY_READINESS_UNAVAILABLE = "authority_readiness_unavailable"
    GRANT_UNAVAILABLE = "grant_unavailable"
    UNAVAILABLE = "unavailable"


class RelevanceQueryResponseRevalidator(Protocol):
    def __call__(
        self,
        request: RelevanceQueryRequest,
        response: RelevanceQueryResponse,
        sealed_route: SealedRelevanceRoute,
    ) -> bool | RelevanceQueryResponseValidation: ...


def _response_validation(
    callback: RelevanceQueryResponseRevalidator,
    request: RelevanceQueryRequest,
    response: RelevanceQueryResponse,
    sealed_route: SealedRelevanceRoute,
) -> RelevanceQueryResponseValidation:
    try:
        result = callback(request, response, sealed_route)
        if type(result) is RelevanceQueryResponseValidation:
            return result
        if result is True:
            return RelevanceQueryResponseValidation.CURRENT
    except BaseException:
        pass
    return RelevanceQueryResponseValidation.UNAVAILABLE


def validate_query_response(
    self,
    discovered,
    *,
    request: RelevanceQueryRequest,
    response: RelevanceQueryResponse,
    route: SealedRelevanceRoute,
    focus,
    host_projection,
    authority_readiness: RelevanceAuthorityLocalReadinessResponse | None,
    validation=None,
) -> RelevanceQueryResponseValidation:
    from .preparation_values import _authority_local_readiness_snapshot

    if validation is not None:
        return validation.check(request, route, response)
    if not self._lane_is_current(
        discovered,
        route=route,
        focus=focus,
        host_projection=host_projection,
    ):
        return RelevanceQueryResponseValidation.LANE_UNAVAILABLE
    if route.provider.route_kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION:
        if route.dataset.authority_mode.kind is not DomainRecordAuthorityKind.CORE_LOCAL:
            return RelevanceQueryResponseValidation.UNAVAILABLE
        if host_projection is None:
            return RelevanceQueryResponseValidation.EXECUTION_BINDING_UNAVAILABLE
        try:
            host_projection.local_execution_binding._require_current()
        except BaseException:
            return RelevanceQueryResponseValidation.EXECUTION_BINDING_UNAVAILABLE
        current = self._core_local_claims_are_current(
            discovered,
            request=request,
            response=response,
        )
        return (
            RelevanceQueryResponseValidation.CURRENT
            if current
            else RelevanceQueryResponseValidation.CLAIMS_UNAVAILABLE
        )
    if route.provider.route_kind is not RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER:
        return RelevanceQueryResponseValidation.UNAVAILABLE
    if type(authority_readiness) is not RelevanceAuthorityLocalReadinessResponse:
        return RelevanceQueryResponseValidation.AUTHORITY_READINESS_UNAVAILABLE
    try:
        current = self._observe_authority_local_readiness(
            discovered,
            sealed_route=route,
            focus_digest=focus.focus_digest,
            deadline_ceiling_unix_ms=request.payload["deadline_unix_ms"],
        )
        ready = (
            current.query_ready
            and response.payload["corpus_revision"] == current.payload["corpus_revision"]
            and _authority_local_readiness_snapshot(current)
            == _authority_local_readiness_snapshot(authority_readiness)
        )
        return (
            RelevanceQueryResponseValidation.CURRENT
            if ready
            else RelevanceQueryResponseValidation.AUTHORITY_READINESS_UNAVAILABLE
        )
    except Exception:
        return RelevanceQueryResponseValidation.AUTHORITY_READINESS_UNAVAILABLE


class RelevanceQueryValidation:
    """Pure host checks share one fresh phase, never a provider callback."""

    def __init__(self, service, discovered, focus, projection):
        self.service, self.discovered = service, discovered
        self.focus, self.projection = focus, projection

    def grant(self, request, route, storage):
        from ..persistence.operations import query_grant_revision
        from .authorization import query_grant_remains_current

        owner, discovered = self.service, self.discovered
        source = getattr(storage, "source", storage)
        if (
            source.history != owner._storage_history
            or source.principal != owner._storage_principal
            or type(discovered.grant_revision) is not int
        ):
            return False
        return query_grant_remains_current(
            request,
            route,
            grant=discovered.active_grant,
            expected_route=discovered.resolution.sealed_route,
            is_current=lambda grant: (
                query_grant_revision(owner, grant, storage=source) == discovered.grant_revision
            ),
        )

    def check(self, request, route, response=None):
        from ..persistence.operations import query_storage_read
        from ..persistence.projections import ProjectionStorageSession

        with query_storage_read(self.service) as storage:
            if not self.grant(request, route, storage):
                return RelevanceQueryResponseValidation.GRANT_UNAVAILABLE
            if not self.service._lane_is_current(
                self.discovered,
                route=route,
                focus=self.focus,
                host_projection=self.projection,
                storage=storage,
            ):
                return RelevanceQueryResponseValidation.LANE_UNAVAILABLE
            if response is not None:
                selected = self.projection.local_execution_binding.revalidate_selected_currentness
                if selected is None:
                    return RelevanceQueryResponseValidation.EXECUTION_BINDING_UNAVAILABLE
                selected(ProjectionStorageSession(storage.source))
                if not self.service._core_local_claims_are_current(
                    self.discovered,
                    request=request,
                    response=response,
                    storage=storage,
                ):
                    return RelevanceQueryResponseValidation.CLAIMS_UNAVAILABLE
        return RelevanceQueryResponseValidation.CURRENT


class RelevanceQueryOperationAuthority:
    """Host-only guard with an explicit already-owned observation path."""

    def __init__(self, current, local):
        self._current, self._local = current, local
        self._thread, self._failed = get_ident(), False

    def _check(self, callback):
        if self._failed or self._thread != get_ident():
            self._failed = True
            return False
        try:
            result = callback() is True
        except BaseException:
            self._failed = True
            raise
        self._failed = not result
        return result

    def __call__(self):
        return self._check(self._current)

    def in_snapshot(self, storage):
        return self._check(lambda: self._current(storage))

    def local(self):
        return self._check(self._local)


def validate_invocation_release(
    request,
    response,
    route,
    *,
    deadline_expired,
    handler_is_current,
    revalidate_currentness,
    revalidate_grant,
    revalidate_response,
    validation=None,
):
    """Release after a closed host phase; retain legacy custom callback fences."""

    def succeeds(callback):
        try:
            return callback(request, route) is True
        except BaseException:
            return False

    if deadline_expired():
        return "deadline_exceeded"
    if not handler_is_current():
        return "route_no_longer_current"
    if validation is None:
        if not succeeds(revalidate_currentness):
            return "source_no_longer_current"
        if not succeeds(revalidate_grant):
            return "grant_no_longer_current"
        checked = _response_validation(revalidate_response, request, response, route)
    else:
        checked = _response_validation(revalidate_response, request, response, route)
    if deadline_expired():
        return "deadline_exceeded"
    if checked is RelevanceQueryResponseValidation.GRANT_UNAVAILABLE:
        return "grant_no_longer_current"
    if checked is not RelevanceQueryResponseValidation.CURRENT:
        return (
            "response_revalidation_unavailable"
            if checked is RelevanceQueryResponseValidation.UNAVAILABLE
            else f"response_{checked.value}"
        )
    if not handler_is_current():
        return "route_no_longer_current"
    if validation is None and not succeeds(revalidate_grant):
        return "grant_no_longer_current"
    return "deadline_exceeded" if deadline_expired() else None
