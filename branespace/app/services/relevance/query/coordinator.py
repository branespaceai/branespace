from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from enum import StrEnum
from functools import partial
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.relevance.query_v1 import (
    MAX_RELEVANCE_QUERY_RESULTS,
    RelevanceQueryAuthorityScope,
    RelevanceQueryContractValidationError,
    RelevanceQueryRequest,
    RelevanceQueryResponse,
    validate_relevance_query_request_for_grant,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.ports.substrate.secrets import SecretVault

from ..runtime.context import RelevanceQueryLocalExecutionBinding
from ..sources.routes import (
    RelevanceRouteResolution,
    RelevanceRouteResolutionState,
    SealedRelevanceRoute,
)
from .authorization import (
    build_relevance_query_authority_scope_for_caller as _build_authority_scope_for_caller,
)
from .authorization import (
    build_relevance_query_request as _build_authorized_relevance_request,
)
from .authorization import query_grant_remains_current
from .federation import (
    MAX_RELEVANCE_FEDERATION_LANES,
    RelevanceFederationLaneOutcome,
    RelevanceFederationProjection,
    RelevanceFederationRoute,
    federate_relevance_lanes,
)
from .invocations import (
    RelevanceProviderInvocationLane,
    RelevanceQueryInvocationReason,
    RelevanceQueryInvocationResult,
    RelevanceQueryInvocationState,
    RelevanceQueryResponseValidation,
    invoke_relevance_query,
)
from .response_validation import RelevanceQueryValidation

_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")


class RelevanceCoordinationError(ValueError):
    """Raised when coordinator inputs cannot identify one bounded route set."""


class RelevanceLanePreparationState(StrEnum):
    """Closed reasons why an otherwise selected route was not prepared."""

    READY = "ready"
    FOCUS_UNAVAILABLE = "relevance.focus_unavailable"
    QUERY_MATERIAL_UNAVAILABLE = "relevance.query_material_unavailable"
    TARGET_CLASSES_UNAVAILABLE = "relevance.target_classes_unavailable"
    AUTHORITY_BINDING_UNAVAILABLE = "relevance.authority_binding_unavailable"
    PRIVACY_SCOPE_UNAVAILABLE = "relevance.privacy_scope_unavailable"
    TENANT_SCOPE_UNAVAILABLE = "relevance.tenant_scope_unavailable"
    CONNECTION_BINDING_UNAVAILABLE = "relevance.connection_binding_unavailable"
    CORPUS_UNAVAILABLE = "relevance.corpus_unavailable"
    RANKING_UNAVAILABLE = "relevance.ranking_unavailable"
    INDEXING_PENDING = "relevance.indexing_pending"
    INDEXING_NEEDS_ATTENTION = "relevance.indexing_needs_attention"
    QUERY_BUSY = "relevance.query_busy"
    SCOPED_GRANT_UNAVAILABLE = "relevance.scoped_grant_unavailable"
    CURRENTNESS_UNAVAILABLE = "relevance.currentness_unavailable"
    RESPONSE_REVALIDATION_UNAVAILABLE = "relevance.response_revalidation_unavailable"
    OPERATION_NONCE_UNAVAILABLE = "relevance.operation_nonce_unavailable"
    OPERATION_COORDINATES_UNAVAILABLE = "relevance.operation_coordinates_unavailable"
    DEADLINE_UNAVAILABLE = "relevance.deadline_unavailable"
    PREPARATION_UNAVAILABLE = "relevance.preparation_unavailable"


class RelevanceCoordinationLaneState(StrEnum):
    NOT_DECLARED = "not_declared"
    NOT_PARTICIPATING = "not_participating"
    DISCOVERY_UNAVAILABLE = "discovery_unavailable"
    PREPARATION_UNAVAILABLE = "preparation_unavailable"
    REQUEST_INVALID = "request_invalid"
    INVOCATION_FAILED = "invocation_failed"
    RESPONSE_ACCEPTED = "response_accepted"


RelevanceGrantCurrentness = Callable[[ScopedPermissionGrant], bool]
RelevanceScopedGrantResolver = Callable[
    [RelevanceQueryAuthorityScope], ScopedPermissionGrant | None
]
RelevanceRouteCurrentness = Callable[[RelevanceQueryRequest, SealedRelevanceRoute], bool]
RelevanceResponseCurrentness = Callable[
    [RelevanceQueryRequest, RelevanceQueryResponse, SealedRelevanceRoute],
    bool | RelevanceQueryResponseValidation,
]
RelevanceOperationNonceConsumer = Callable[[str], bool]
RelevanceInvocationLaneResolver = Callable[
    [SealedRelevanceRoute],
    RelevanceProviderInvocationLane,
]


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceCoordinationContext:
    """One exact caller and completed-conversation focus shared by every lane."""

    caller_plugin_id: str
    purpose_id: str
    focus: Mapping[str, Any] = field(repr=False)

    def __post_init__(self) -> None:
        _identifier("caller_plugin_id", self.caller_plugin_id)
        _identifier("purpose_id", self.purpose_id)
        object.__setattr__(self, "focus", _frozen_mapping("focus", self.focus))


@dataclass(frozen=True, slots=True, repr=False)
class PreparedRelevanceLaneFacts:
    """Authoritative operation facts; no authority or ranking value is inferred here."""

    query: Mapping[str, Any] = field(repr=False)
    target_classes: tuple[Mapping[str, Any], ...] = field(repr=False)
    authority_binding_digest: str
    privacy_scope_digest: str
    tenant_scope_digest: str
    connection_binding_digest: str | None
    corpus_id: str
    corpus_revision: int
    ranking: Mapping[str, Any] = field(repr=False)
    operation_id: str
    operation_nonce: str = field(repr=False)
    deadline_unix_ms: int
    resolve_scoped_grant: RelevanceScopedGrantResolver = field(repr=False, compare=False)
    grant_is_current: RelevanceGrantCurrentness = field(repr=False, compare=False)
    route_is_current: RelevanceRouteCurrentness = field(repr=False, compare=False)
    response_is_current: RelevanceResponseCurrentness = field(repr=False, compare=False)
    consume_operation_nonce: RelevanceOperationNonceConsumer = field(
        repr=False,
        compare=False,
    )
    validation: RelevanceQueryValidation | None = field(default=None, repr=False, compare=False)
    local_execution_binding: RelevanceQueryLocalExecutionBinding | None = field(
        default=None,
        repr=False,
        compare=False,
    )
    invocation_read_scope: Callable[[], AbstractContextManager] = field(
        default=nullcontext, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        object.__setattr__(self, "query", _frozen_mapping("query", self.query))
        if type(self.target_classes) is not tuple or not all(
            isinstance(item, Mapping) for item in self.target_classes
        ):
            raise ValueError("target_classes must be a tuple of JSON objects.")
        object.__setattr__(
            self,
            "target_classes",
            tuple(_frozen_mapping("target class", item) for item in self.target_classes),
        )
        object.__setattr__(self, "ranking", _frozen_mapping("ranking", self.ranking))
        if not all(
            callable(callback)
            for callback in (
                self.resolve_scoped_grant,
                self.grant_is_current,
                self.route_is_current,
                self.response_is_current,
                self.consume_operation_nonce,
                self.invocation_read_scope,
            )
        ):
            raise ValueError("prepared relevance currentness and nonce facts must be callable.")
        if (
            self.local_execution_binding is not None
            and type(self.local_execution_binding) is not RelevanceQueryLocalExecutionBinding
        ):
            raise ValueError("local_execution_binding must be an exact local execution binding.")


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceLanePreparation:
    state: RelevanceLanePreparationState
    facts: PreparedRelevanceLaneFacts | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if type(self.state) is not RelevanceLanePreparationState:
            raise ValueError("state must be a relevance lane preparation state.")
        if self.state is RelevanceLanePreparationState.READY:
            if type(self.facts) is not PreparedRelevanceLaneFacts:
                raise ValueError("a ready relevance lane must carry prepared facts.")
        elif self.facts is not None:
            raise ValueError("an unavailable relevance lane cannot carry prepared facts.")

    @classmethod
    def ready(cls, facts: PreparedRelevanceLaneFacts) -> RelevanceLanePreparation:
        return cls(state=RelevanceLanePreparationState.READY, facts=facts)

    @classmethod
    def unavailable(
        cls,
        reason: RelevanceLanePreparationState,
    ) -> RelevanceLanePreparation:
        if reason is RelevanceLanePreparationState.READY:
            raise ValueError("an unavailable relevance lane requires a failure reason.")
        return cls(state=reason)


RelevanceLaneFactResolver = Callable[[SealedRelevanceRoute], RelevanceLanePreparation]


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceCoordinationRouteInput:
    """One already resolved route plus its authority-owned fact resolver."""

    source_plugin_id: str
    resolution: RelevanceRouteResolution
    resolve_facts: RelevanceLaneFactResolver | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        _identifier("source_plugin_id", self.source_plugin_id)
        if type(self.resolution) is not RelevanceRouteResolution:
            raise ValueError("resolution must be an exact relevance route resolution.")
        if self.resolution.dataset is not None and (
            self.resolution.dataset.source_plugin_id != self.source_plugin_id
        ):
            raise ValueError("route input source does not match its dataset coordinate.")
        resolved = self.resolution.state is RelevanceRouteResolutionState.RESOLVED
        if resolved != callable(self.resolve_facts):
            raise ValueError("only a resolved relevance route may carry a fact resolver.")


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceCoordinatedLane:
    source_plugin_id: str
    authority_id: str | None
    authority_mode_id: str | None
    route_kind: RelevanceRouteKind | None
    state: RelevanceCoordinationLaneState
    reason_code: str | None = None
    request: RelevanceQueryRequest | None = field(default=None, repr=False)
    response: RelevanceQueryResponse | None = field(default=None, repr=False)
    completion_proven: bool = False
    source_refresh_required: bool = False

    def __post_init__(self) -> None:
        _identifier("source_plugin_id", self.source_plugin_id)
        if type(self.state) is not RelevanceCoordinationLaneState:
            raise ValueError("state must be a relevance coordination lane state.")
        if type(self.completion_proven) is not bool:
            raise ValueError("completion evidence must be an exact boolean.")
        if type(self.source_refresh_required) is not bool:
            raise ValueError("source refresh evidence must be an exact boolean.")
        if self.state is RelevanceCoordinationLaneState.NOT_DECLARED:
            if any(
                value is not None
                for value in (
                    self.authority_id,
                    self.authority_mode_id,
                    self.route_kind,
                    self.reason_code,
                    self.request,
                    self.response,
                )
            ):
                raise ValueError("a not-declared lane cannot expose route facts.")
            return
        if self.state is RelevanceCoordinationLaneState.DISCOVERY_UNAVAILABLE:
            if any(
                value is not None
                for value in (
                    self.authority_id,
                    self.authority_mode_id,
                    self.route_kind,
                    self.request,
                    self.response,
                )
            ):
                raise ValueError("a discovery-unavailable lane cannot invent route facts.")
            _identifier("reason_code", self.reason_code)
            return
        if self.authority_id is None or self.authority_mode_id is None:
            raise ValueError("a declared lane must identify its authority.")
        if type(self.route_kind) is not RelevanceRouteKind:
            raise ValueError("a declared lane must identify its route kind.")
        if self.state is RelevanceCoordinationLaneState.NOT_PARTICIPATING:
            if (
                self.reason_code is not None
                or self.request is not None
                or self.response is not None
            ):
                raise ValueError("a nonparticipating lane cannot expose invocation facts.")
            return
        if self.state is RelevanceCoordinationLaneState.RESPONSE_ACCEPTED:
            if (
                self.reason_code is not None
                or type(self.request) is not RelevanceQueryRequest
                or type(self.response) is not RelevanceQueryResponse
            ):
                raise ValueError("an accepted lane requires its exact request and response.")
            return
        _identifier("reason_code", self.reason_code)
        if self.response is not None:
            raise ValueError("a failed relevance lane cannot expose a response.")


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceCoordinationResult:
    lanes: tuple[RelevanceCoordinatedLane, ...] = field(repr=False)
    federation: RelevanceFederationProjection = field(repr=False)
    source_refresh_pending: bool = False

    def __post_init__(self) -> None:
        if type(self.source_refresh_pending) is not bool:
            raise ValueError("source admission deferral must be an exact boolean.")
        if type(self.lanes) is not tuple or not all(
            type(lane) is RelevanceCoordinatedLane for lane in self.lanes
        ):
            raise ValueError("lanes must be coordinated relevance lanes.")
        if type(self.federation) is not RelevanceFederationProjection:
            raise ValueError("federation must be an exact relevance federation projection.")


@dataclass(frozen=True, slots=True, repr=False)
class _PendingRelevanceLane:
    route_index: int
    sealed_route: SealedRelevanceRoute
    facts: PreparedRelevanceLaneFacts = field(repr=False)
    scoped_grant: ScopedPermissionGrant = field(repr=False)
    request: RelevanceQueryRequest = field(repr=False)
    invocation_lane: RelevanceProviderInvocationLane = field(repr=False, compare=False)


def coordinate_relevance_query(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    context: RelevanceCoordinationContext,
    routes: Iterable[RelevanceCoordinationRouteInput],
    max_results: int,
    resolve_invocation_lane: RelevanceInvocationLaneResolver | None,
    vault: SecretVault | None = None,
    max_concurrency: int = 8,
    now_unix_ms: Callable[[], int] | None = None,
) -> RelevanceCoordinationResult:
    """Prepare, invoke, and federate one bounded set of exact relevance routes."""

    if type(context) is not RelevanceCoordinationContext:
        raise RelevanceCoordinationError("context must be an exact relevance context.")
    if type(max_concurrency) is not int or not 1 <= max_concurrency <= (
        MAX_RELEVANCE_FEDERATION_LANES
    ):
        raise RelevanceCoordinationError("max_concurrency must be a positive bounded integer.")
    if type(max_results) is not int or not 1 <= max_results <= MAX_RELEVANCE_QUERY_RESULTS:
        raise RelevanceCoordinationError("max_results is outside the relevance result bound.")
    if resolve_invocation_lane is not None and not callable(resolve_invocation_lane):
        raise RelevanceCoordinationError("resolve_invocation_lane must be callable.")
    route_inputs = _route_inputs(routes)
    source_roots = tuple(Path(root) for root in plugin_source_roots)
    coordinated: dict[int, RelevanceCoordinatedLane] = {}
    federation_lanes: dict[int, RelevanceFederationLaneOutcome] = {}
    pending: list[_PendingRelevanceLane] = []

    for route_index, route_input in enumerate(route_inputs):
        resolution = route_input.resolution
        if resolution.state is RelevanceRouteResolutionState.NOT_DECLARED:
            coordinated[route_index] = RelevanceCoordinatedLane(
                source_plugin_id=route_input.source_plugin_id,
                authority_id=None,
                authority_mode_id=None,
                route_kind=None,
                state=RelevanceCoordinationLaneState.NOT_DECLARED,
            )
            continue

        dataset = resolution.dataset
        assert dataset is not None
        authority_id = f"{dataset.source_plugin_id}/{dataset.authority_mode.id}"
        route_kind = dataset.relevance_route.kind
        if resolution.state is RelevanceRouteResolutionState.NOT_PARTICIPATING:
            route = RelevanceFederationRoute(
                source_plugin_id=dataset.source_plugin_id,
                authority_id=authority_id,
                authority_mode_id=dataset.authority_mode.id,
                route_kind=route_kind,
                route_coordinate_digest=dataset.digest,
            )
            federation_lanes[route_index] = RelevanceFederationLaneOutcome(route=route)
            coordinated[route_index] = RelevanceCoordinatedLane(
                source_plugin_id=dataset.source_plugin_id,
                authority_id=authority_id,
                authority_mode_id=dataset.authority_mode.id,
                route_kind=route_kind,
                state=RelevanceCoordinationLaneState.NOT_PARTICIPATING,
            )
            continue

        sealed_route = resolution.sealed_route
        assert sealed_route is not None
        preparation = _resolve_preparation(route_input, sealed_route=sealed_route)
        if preparation.state is not RelevanceLanePreparationState.READY:
            reason_code = preparation.state.value
            federation_lanes[route_index] = _failed_federation_lane(
                sealed_route=sealed_route,
                request=None,
                reason_code=reason_code,
            )
            coordinated[route_index] = _failed_coordinated_lane(
                sealed_route=sealed_route,
                state=RelevanceCoordinationLaneState.PREPARATION_UNAVAILABLE,
                reason_code=reason_code,
            )
            continue

        facts = preparation.facts
        assert facts is not None
        try:
            request = _build_relevance_request(
                context=context,
                sealed_route=sealed_route,
                facts=facts,
                max_results=max_results,
            )
        except KeyError, TypeError, ValueError, RelevanceQueryContractValidationError:
            reason_code = "relevance.request_invalid"
            federation_lanes[route_index] = _failed_federation_lane(
                sealed_route=sealed_route,
                request=None,
                reason_code=reason_code,
            )
            coordinated[route_index] = _failed_coordinated_lane(
                sealed_route=sealed_route,
                state=RelevanceCoordinationLaneState.REQUEST_INVALID,
                reason_code=reason_code,
            )
            continue

        try:
            scoped_grant = facts.resolve_scoped_grant(request.authority_scope)
            validate_relevance_query_request_for_grant(request, scoped_grant)
        except Exception:
            reason_code = RelevanceLanePreparationState.SCOPED_GRANT_UNAVAILABLE.value
            federation_lanes[route_index] = _failed_federation_lane(
                sealed_route=sealed_route,
                request=request,
                reason_code=reason_code,
            )
            coordinated[route_index] = _failed_coordinated_lane(
                sealed_route=sealed_route,
                state=RelevanceCoordinationLaneState.PREPARATION_UNAVAILABLE,
                reason_code=reason_code,
                request=request,
            )
            continue
        assert scoped_grant is not None
        invocation_lane = _resolve_invocation_lane(
            sealed_route,
            resolver=resolve_invocation_lane,
        )
        if invocation_lane is None:
            reason_code = "relevance.invocation_lane_unavailable"
            federation_lanes[route_index] = _failed_federation_lane(
                sealed_route=sealed_route,
                request=request,
                reason_code=reason_code,
            )
            coordinated[route_index] = _failed_coordinated_lane(
                sealed_route=sealed_route,
                state=RelevanceCoordinationLaneState.PREPARATION_UNAVAILABLE,
                reason_code=reason_code,
                request=request,
            )
            continue
        pending.append(
            _PendingRelevanceLane(
                route_index=route_index,
                sealed_route=sealed_route,
                facts=facts,
                scoped_grant=scoped_grant,
                request=request,
                invocation_lane=invocation_lane,
            )
        )

    pending = _exclude_reused_operation_coordinates(
        pending,
        coordinated=coordinated,
        federation_lanes=federation_lanes,
    )
    invocations = _invoke_pending_lanes(
        pending,
        app_home=app_home,
        plugin_source_roots=source_roots,
        mounted_runtime=mounted_runtime,
        vault=vault,
        max_concurrency=max_concurrency,
        now_unix_ms=now_unix_ms,
    )
    for pending_lane, invocation in zip(pending, invocations, strict=True):
        route_index = pending_lane.route_index
        sealed_route = pending_lane.sealed_route
        request = pending_lane.request
        dataset = sealed_route.dataset
        authority_id = f"{dataset.source_plugin_id}/{dataset.authority_mode.id}"
        route_kind = dataset.relevance_route.kind
        if (
            invocation is not None
            and invocation.state is RelevanceQueryInvocationState.RESPONSE_ACCEPTED
            and invocation.reason is RelevanceQueryInvocationReason.RESPONSE_ACCEPTED
            and invocation.response is not None
        ):
            federation_route = _federation_route(
                sealed_route,
                request=request,
            )
            federation_lanes[route_index] = RelevanceFederationLaneOutcome(
                route=federation_route,
                response=invocation.response,
            )
            coordinated[route_index] = RelevanceCoordinatedLane(
                source_plugin_id=dataset.source_plugin_id,
                authority_id=authority_id,
                authority_mode_id=dataset.authority_mode.id,
                route_kind=route_kind,
                state=RelevanceCoordinationLaneState.RESPONSE_ACCEPTED,
                request=request,
                response=invocation.response,
                completion_proven=invocation.completion_proven,
            )
            continue

        reason = (
            RelevanceQueryInvocationReason.MOUNTED_RUNTIME_UNAVAILABLE
            if invocation is None
            else invocation.reason
        )
        reason_code = f"relevance.invocation.{reason.value}"
        federation_lanes[route_index] = _failed_federation_lane(
            sealed_route=sealed_route,
            request=request,
            reason_code=reason_code,
        )
        coordinated[route_index] = _failed_coordinated_lane(
            sealed_route=sealed_route,
            state=RelevanceCoordinationLaneState.INVOCATION_FAILED,
            reason_code=reason_code,
            request=request,
            completion_proven=invocation.completion_proven if invocation is not None else False,
            source_refresh_required=invocation.source_refresh_required if invocation else False,
        )

    return RelevanceCoordinationResult(
        lanes=tuple(coordinated[index] for index in sorted(coordinated)),
        federation=federate_relevance_lanes(
            (federation_lanes[index] for index in sorted(federation_lanes)),
            max_results=max_results,
        ),
    )


def _exclude_reused_operation_coordinates(
    pending: list[_PendingRelevanceLane],
    *,
    coordinated: dict[int, RelevanceCoordinatedLane],
    federation_lanes: dict[int, RelevanceFederationLaneOutcome],
) -> list[_PendingRelevanceLane]:
    operation_counts: dict[str, int] = {}
    nonce_counts: dict[str, int] = {}
    for lane in pending:
        operation_counts[lane.facts.operation_id] = (
            operation_counts.get(lane.facts.operation_id, 0) + 1
        )
        nonce_counts[lane.facts.operation_nonce] = (
            nonce_counts.get(lane.facts.operation_nonce, 0) + 1
        )

    eligible: list[_PendingRelevanceLane] = []
    for lane in pending:
        if (
            operation_counts[lane.facts.operation_id] == 1
            and nonce_counts[lane.facts.operation_nonce] == 1
        ):
            eligible.append(lane)
            continue
        reason_code = "relevance.operation_coordinates_reused"
        federation_lanes[lane.route_index] = _failed_federation_lane(
            sealed_route=lane.sealed_route,
            request=lane.request,
            reason_code=reason_code,
        )
        coordinated[lane.route_index] = _failed_coordinated_lane(
            sealed_route=lane.sealed_route,
            state=RelevanceCoordinationLaneState.REQUEST_INVALID,
            reason_code=reason_code,
            request=lane.request,
        )
    return eligible


def _invoke_pending_lanes(
    pending: list[_PendingRelevanceLane],
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    vault: SecretVault | None,
    max_concurrency: int,
    now_unix_ms: Callable[[], int] | None,
) -> tuple[RelevanceQueryInvocationResult | None, ...]:
    if not pending:
        return ()
    workers = min(max_concurrency, len(pending))
    with ThreadPoolExecutor(
        max_workers=workers,
        thread_name_prefix="branespace-relevance-fanout",
    ) as executor:
        futures = tuple(
            executor.submit(
                _invoke_pending_lane,
                lane,
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=mounted_runtime,
                vault=vault,
                now_unix_ms=now_unix_ms,
            )
            for lane in pending
        )
        outcomes: list[RelevanceQueryInvocationResult | None] = []
        for future in futures:
            try:
                outcome = future.result()
            except BaseException:
                outcome = None
            if type(outcome) is not RelevanceQueryInvocationResult:
                outcome = None
            outcomes.append(outcome)
    return tuple(outcomes)


def _invoke_pending_lane(
    lane: _PendingRelevanceLane,
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    vault: SecretVault | None,
    now_unix_ms: Callable[[], int] | None,
) -> RelevanceQueryInvocationResult:
    sealed_route = lane.sealed_route
    request = lane.request
    facts = lane.facts
    scoped_grant = lane.scoped_grant
    return invoke_relevance_query(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        sealed_route=sealed_route,
        request=request,
        consume_operation_nonce=facts.consume_operation_nonce,
        revalidate_grant=partial(
            query_grant_remains_current,
            is_current=facts.grant_is_current,
            grant=scoped_grant,
            expected_route=sealed_route,
        ),
        revalidate_currentness=partial(
            _route_remains_current,
            facts=facts,
            expected_request=request,
            expected_route=sealed_route,
        ),
        revalidate_response=partial(
            _response_remains_current,
            facts=facts,
            expected_request=request,
            expected_route=sealed_route,
        ),
        vault=vault,
        invocation_lane=lane.invocation_lane,
        local_execution_binding=facts.local_execution_binding,
        invocation_read_scope=facts.invocation_read_scope,
        validation=facts.validation,
        now_unix_ms=now_unix_ms,
    )


def _resolve_invocation_lane(
    sealed_route: SealedRelevanceRoute,
    *,
    resolver: RelevanceInvocationLaneResolver | None,
) -> RelevanceProviderInvocationLane | None:
    if resolver is None:
        return None
    try:
        lane = resolver(sealed_route)
    except BaseException:
        return None
    return lane if type(lane) is RelevanceProviderInvocationLane else None


def _build_relevance_request(
    *,
    context: RelevanceCoordinationContext,
    sealed_route: SealedRelevanceRoute,
    facts: PreparedRelevanceLaneFacts,
    max_results: int,
) -> RelevanceQueryRequest:
    return _build_authorized_relevance_request(
        caller_plugin_id=context.caller_plugin_id,
        purpose_id=context.purpose_id,
        focus=context.focus,
        sealed_route=sealed_route,
        query=facts.query,
        target_classes=facts.target_classes,
        authority_binding_digest=facts.authority_binding_digest,
        privacy_scope_digest=facts.privacy_scope_digest,
        tenant_scope_digest=facts.tenant_scope_digest,
        connection_binding_digest=facts.connection_binding_digest,
        corpus_id=facts.corpus_id,
        corpus_revision=facts.corpus_revision,
        ranking=facts.ranking,
        operation_id=facts.operation_id,
        operation_nonce=facts.operation_nonce,
        deadline_unix_ms=facts.deadline_unix_ms,
        max_results=max_results,
    )


def build_relevance_query_authority_scope(
    *,
    context: RelevanceCoordinationContext,
    sealed_route: SealedRelevanceRoute,
    query: Mapping[str, Any],
    authority_binding_digest: str,
    privacy_scope_digest: str,
    tenant_scope_digest: str,
    connection_binding_digest: str | None,
    corpus_id: str,
) -> RelevanceQueryAuthorityScope:
    """Build the same exact stable scope used by request construction and inspection."""

    if (
        type(context) is not RelevanceCoordinationContext
        or type(sealed_route) is not SealedRelevanceRoute
    ):
        raise ValueError("relevance authority scope inputs are unavailable")
    return build_relevance_query_authority_scope_for_caller(
        caller_plugin_id=context.caller_plugin_id,
        purpose_id=context.purpose_id,
        sealed_route=sealed_route,
        query=query,
        authority_binding_digest=authority_binding_digest,
        privacy_scope_digest=privacy_scope_digest,
        tenant_scope_digest=tenant_scope_digest,
        connection_binding_digest=connection_binding_digest,
        corpus_id=corpus_id,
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

    return _build_authority_scope_for_caller(
        caller_plugin_id=caller_plugin_id,
        purpose_id=purpose_id,
        sealed_route=sealed_route,
        query=query,
        authority_binding_digest=authority_binding_digest,
        privacy_scope_digest=privacy_scope_digest,
        tenant_scope_digest=tenant_scope_digest,
        connection_binding_digest=connection_binding_digest,
        corpus_id=corpus_id,
    )


def _resolve_preparation(
    route_input: RelevanceCoordinationRouteInput,
    *,
    sealed_route: SealedRelevanceRoute,
) -> RelevanceLanePreparation:
    resolver = route_input.resolve_facts
    assert resolver is not None
    try:
        preparation = resolver(sealed_route)
    except Exception:
        return RelevanceLanePreparation.unavailable(
            RelevanceLanePreparationState.PREPARATION_UNAVAILABLE
        )
    if type(preparation) is not RelevanceLanePreparation:
        return RelevanceLanePreparation.unavailable(
            RelevanceLanePreparationState.PREPARATION_UNAVAILABLE
        )
    return preparation


def _route_remains_current(
    request: RelevanceQueryRequest,
    sealed_route: SealedRelevanceRoute,
    *,
    facts: PreparedRelevanceLaneFacts,
    expected_request: RelevanceQueryRequest,
    expected_route: SealedRelevanceRoute,
) -> bool:
    try:
        return (
            request is expected_request
            and sealed_route is expected_route
            and facts.route_is_current(request, sealed_route) is True
        )
    except BaseException:
        return False


def _response_remains_current(
    request: RelevanceQueryRequest,
    response: RelevanceQueryResponse,
    sealed_route: SealedRelevanceRoute,
    *,
    facts: PreparedRelevanceLaneFacts,
    expected_request: RelevanceQueryRequest,
    expected_route: SealedRelevanceRoute,
) -> bool | RelevanceQueryResponseValidation:
    try:
        if request is not expected_request or sealed_route is not expected_route:
            return RelevanceQueryResponseValidation.UNAVAILABLE
        return facts.response_is_current(request, response, sealed_route)
    except BaseException:
        return False


def _failed_coordinated_lane(
    *,
    sealed_route: SealedRelevanceRoute,
    state: RelevanceCoordinationLaneState,
    reason_code: str,
    request: RelevanceQueryRequest | None = None,
    completion_proven: bool = False,
    source_refresh_required: bool = False,
) -> RelevanceCoordinatedLane:
    dataset = sealed_route.dataset
    return RelevanceCoordinatedLane(
        source_plugin_id=dataset.source_plugin_id,
        authority_id=f"{dataset.source_plugin_id}/{dataset.authority_mode.id}",
        authority_mode_id=dataset.authority_mode.id,
        route_kind=dataset.relevance_route.kind,
        state=state,
        reason_code=reason_code,
        request=request,
        completion_proven=completion_proven,
        source_refresh_required=source_refresh_required,
    )


def _failed_federation_lane(
    *,
    sealed_route: SealedRelevanceRoute,
    request: RelevanceQueryRequest | None,
    reason_code: str,
) -> RelevanceFederationLaneOutcome:
    return RelevanceFederationLaneOutcome(
        route=_federation_route(sealed_route, request=request),
        failure_code=reason_code,
    )


def _federation_route(
    sealed_route: SealedRelevanceRoute,
    *,
    request: RelevanceQueryRequest | None,
) -> RelevanceFederationRoute:
    dataset = sealed_route.dataset
    return RelevanceFederationRoute(
        source_plugin_id=dataset.source_plugin_id,
        authority_id=f"{dataset.source_plugin_id}/{dataset.authority_mode.id}",
        authority_mode_id=dataset.authority_mode.id,
        route_kind=dataset.relevance_route.kind,
        route_coordinate_digest=sealed_route.operation_route_digest,
        request_route_digest=(
            None if request is None else request.payload["route"]["route_digest"]
        ),
    )


def _route_inputs(
    values: Iterable[RelevanceCoordinationRouteInput],
) -> tuple[RelevanceCoordinationRouteInput, ...]:
    try:
        routes = tuple(values)
    except TypeError as exc:
        raise RelevanceCoordinationError("routes must be iterable.") from exc
    if len(routes) > MAX_RELEVANCE_FEDERATION_LANES:
        raise RelevanceCoordinationError("relevance coordination exceeds its route bound.")
    if not all(type(route) is RelevanceCoordinationRouteInput for route in routes):
        raise RelevanceCoordinationError("routes must contain exact coordination inputs.")
    keys: list[tuple[str, str | None]] = []
    for route_input in routes:
        dataset = route_input.resolution.dataset
        keys.append(
            (
                route_input.source_plugin_id,
                None if dataset is None else dataset.authority_mode.id,
            )
        )
    if len(set(keys)) != len(keys):
        raise RelevanceCoordinationError("relevance coordination contains duplicate routes.")
    return tuple(
        sorted(
            routes,
            key=lambda item: (
                item.source_plugin_id,
                (
                    ""
                    if item.resolution.dataset is None
                    else item.resolution.dataset.authority_mode.id
                ),
            ),
        )
    )


def _identifier(field_name: str, value: object) -> str:
    if type(value) is not str or _IDENTIFIER_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field_name} must be a lowercase dotted identifier.")
    return value


def _frozen_mapping(field_name: str, value: object) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{field_name} must be a JSON object.")
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise ValueError(f"{field_name} must be JSON-compatible.") from exc
    if not isinstance(compatible, dict):
        raise ValueError(f"{field_name} must be a JSON object.")
    return freeze_json_like(compatible)


__all__ = (
    "PreparedRelevanceLaneFacts",
    "RelevanceCoordinatedLane",
    "RelevanceCoordinationContext",
    "RelevanceCoordinationError",
    "RelevanceCoordinationLaneState",
    "RelevanceCoordinationResult",
    "RelevanceCoordinationRouteInput",
    "RelevanceGrantCurrentness",
    "RelevanceInvocationLaneResolver",
    "RelevanceLaneFactResolver",
    "RelevanceLanePreparation",
    "RelevanceLanePreparationState",
    "RelevanceOperationNonceConsumer",
    "RelevanceResponseCurrentness",
    "RelevanceRouteCurrentness",
    "RelevanceScopedGrantResolver",
    "build_relevance_query_authority_scope",
    "build_relevance_query_authority_scope_for_caller",
    "coordinate_relevance_query",
)
