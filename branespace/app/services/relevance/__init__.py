"""Transport-neutral relevance application services."""

from __future__ import annotations

from .query.federation import (
    MAX_RELEVANCE_FEDERATION_LANES,
    MAX_RELEVANCE_FEDERATION_PROVENANCE_ITEMS,
    RELEVANCE_FEDERATION_ALGORITHM_DIGEST,
    RELEVANCE_FEDERATION_ALGORITHM_ID,
    RELEVANCE_FEDERATION_RANK_CONSTANT,
    RelevanceFederationDiscoveryFailure,
    RelevanceFederationError,
    RelevanceFederationLaneKind,
    RelevanceFederationLaneOutcome,
    RelevanceFederationProjection,
    RelevanceFederationRoute,
    RelevanceFederationState,
    federate_relevance_lanes,
    include_relevance_discovery_failures,
)

_INVOCATION_EXPORTS = frozenset(
    {
        "RelevanceProviderInvocationLane",
        "RelevanceQueryInvocationReason",
        "RelevanceQueryInvocationResult",
        "RelevanceQueryInvocationState",
        "RelevanceQueryNonceConsumer",
        "RelevanceQueryPreconditionRevalidator",
        "RelevanceQueryResponseRevalidator",
        "invoke_relevance_query",
    }
)

_PROVIDER_CONTEXT_EXPORTS = frozenset(
    {
        "RELEVANCE_QUERY_OPERATION_BINDING_SCHEMA_ID",
        "RelevanceQueryOperationBindingContext",
        "RelevanceQueryProviderContext",
    }
)

_PREPARATION_EXPORTS = frozenset(
    {
        "ProductionRelevanceQueryService",
        "RelevanceAuthorizationInspection",
        "RelevanceAuthorizationRouteInspection",
        "RelevanceAuthorizationRouteState",
        "RelevanceCompletedFocus",
        "RelevanceHostLocalExecutionBindingResolver",
        "RelevanceHostLocalQueryProjection",
        "RelevancePreparationUnavailable",
    }
)

_SOURCE_COORDINATE_EXPORTS = frozenset(
    {
        "RelevanceHostLocalSourceCoordinate",
        "RelevanceSourceCoordinateUnavailable",
        "RelevanceSourceScopeFacts",
        "build_relevance_source_scope_facts",
        "resolve_core_local_domain_record_relevance_source_coordinate",
    }
)


def __getattr__(name: str) -> object:
    if name in _INVOCATION_EXPORTS:
        from .query import invocations

        return getattr(invocations, name)
    if name in _PROVIDER_CONTEXT_EXPORTS:
        from .runtime import context as provider_context

        return getattr(provider_context, name)
    if name in _PREPARATION_EXPORTS:
        from .query import preparation

        return getattr(preparation, name)
    if name in _SOURCE_COORDINATE_EXPORTS:
        from .sources import coordinates as source_coordinates

        return getattr(source_coordinates, name)
    raise AttributeError(name)


__all__ = (
    "MAX_RELEVANCE_FEDERATION_LANES",
    "MAX_RELEVANCE_FEDERATION_PROVENANCE_ITEMS",
    "RELEVANCE_FEDERATION_ALGORITHM_DIGEST",
    "RELEVANCE_FEDERATION_ALGORITHM_ID",
    "RELEVANCE_FEDERATION_RANK_CONSTANT",
    "RELEVANCE_QUERY_OPERATION_BINDING_SCHEMA_ID",
    "ProductionRelevanceQueryService",
    "RelevanceAuthorizationInspection",
    "RelevanceAuthorizationRouteInspection",
    "RelevanceAuthorizationRouteState",
    "RelevanceCompletedFocus",
    "RelevanceFederationDiscoveryFailure",
    "RelevanceFederationError",
    "RelevanceFederationLaneKind",
    "RelevanceFederationLaneOutcome",
    "RelevanceFederationProjection",
    "RelevanceFederationRoute",
    "RelevanceFederationState",
    "RelevanceProviderInvocationLane",
    "RelevanceHostLocalExecutionBindingResolver",
    "RelevanceHostLocalQueryProjection",
    "RelevanceHostLocalSourceCoordinate",
    "RelevancePreparationUnavailable",
    "RelevanceQueryInvocationReason",
    "RelevanceQueryInvocationResult",
    "RelevanceQueryInvocationState",
    "RelevanceQueryNonceConsumer",
    "RelevanceQueryOperationBindingContext",
    "RelevanceQueryPreconditionRevalidator",
    "RelevanceQueryProviderContext",
    "RelevanceQueryResponseRevalidator",
    "RelevanceSourceCoordinateUnavailable",
    "RelevanceSourceScopeFacts",
    "build_relevance_source_scope_facts",
    "federate_relevance_lanes",
    "include_relevance_discovery_failures",
    "invoke_relevance_query",
    "resolve_core_local_domain_record_relevance_source_coordinate",
)
