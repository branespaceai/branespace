from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from branespace.app.services.extensions.runtime.facets.relevance_authority_local_readiness_facets import (
    relevance_authority_local_readiness_runtime_facet_validation_failures_for,
)
from branespace.app.services.extensions.runtime.facets.relevance_projection_planner_facets import (
    relevance_host_projection_planner_runtime_facet_validation_failures_for,
)
from branespace.app.services.extensions.runtime.facets.relevance_projection_worker_facets import (
    relevance_projection_worker_runtime_facet_validation_failures_for,
)
from branespace.app.services.extensions.runtime.facets.relevance_provider_facets import (
    RelevanceProviderRuntimeFacet,
)
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_CAPABILITY_NAME,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)


def relevance_provider_runtime_facet_validation_failures_for(
    contributions: Iterable[Any],
) -> dict[str, str]:
    """Require app-materialized relevance evidence to remain in exact custody."""

    failures: dict[str, str] = {}
    for contribution in contributions:
        plugin_id = contribution.plugin_result.plugin_id
        providers_by_id: dict[str, list[ActiveCapabilityProviderDescriptor]] = {}
        for provider in contribution.provider_descriptors:
            if (
                provider.provider_plugin_id == plugin_id
                and provider.capability_name == RELEVANCE_QUERY_CAPABILITY_NAME
            ):
                providers_by_id.setdefault(provider.provider_id, []).append(provider)

        facets = contribution.relevance_provider_runtime_facets
        load_result_facets = contribution.plugin_result.relevance_provider_runtime_facets
        if (
            type(facets) is not tuple
            or type(load_result_facets) is not tuple
            or len(facets) != len(load_result_facets)
            or {id(facet) for facet in facets} != {id(facet) for facet in load_result_facets}
        ):
            failures.setdefault(
                plugin_id,
                "relevance provider runtime facets escaped exact load-result custody",
            )

        facets_by_provider_id: dict[str, list[RelevanceProviderRuntimeFacet]] = {}
        for facet in facets:
            if type(facet) is not RelevanceProviderRuntimeFacet:
                failures.setdefault(plugin_id, "relevance provider runtime facet is malformed")
                continue
            facets_by_provider_id.setdefault(facet.provider_id, []).append(facet)
            matching_providers = providers_by_id.get(facet.provider_id, ())
            if len(matching_providers) != 1 or facet.provider is not matching_providers[0]:
                failures.setdefault(
                    plugin_id,
                    "relevance provider runtime facet has no exact provider descriptor",
                )
                continue
            if facet.provider_plugin_id != plugin_id:
                failures.setdefault(
                    plugin_id,
                    "relevance provider runtime facet plugin id does not match loaded plugin",
                )
                continue
            matching_sidecars = tuple(
                sidecar
                for sidecar in contribution.provider_contract_sidecars
                if sidecar is facet.contract_sidecar
            )
            if len(matching_sidecars) != 1:
                failures.setdefault(
                    plugin_id,
                    "relevance provider runtime facet has no exact contract sidecar",
                )

        for provider_id, providers in providers_by_id.items():
            if len(providers) != 1 or len(facets_by_provider_id.get(provider_id, ())) != 1:
                failures.setdefault(
                    plugin_id,
                    "relevance.query provider must publish exactly one runtime facet: "
                    f"{provider_id}.",
                )
        for provider_id, provider_facets in facets_by_provider_id.items():
            if provider_id not in providers_by_id or len(provider_facets) != 1:
                failures.setdefault(
                    plugin_id,
                    "relevance provider runtime facet must match one unique provider: "
                    f"{provider_id}.",
                )
    return failures


def published_relevance_provider_runtime_facets(
    contributions: Iterable[Any],
) -> tuple[RelevanceProviderRuntimeFacet, ...]:
    return tuple(
        sorted(
            (
                facet
                for contribution in contributions
                for facet in contribution.relevance_provider_runtime_facets
            ),
            key=lambda facet: (facet.provider_id, facet.capability_name),
        )
    )


def relevance_runtime_facet_validation_failures_for(
    contributions: Iterable[Any],
) -> dict[str, str]:
    """Aggregate the three exact relevance runtime-custody validations."""

    materialized = tuple(contributions)
    failures = relevance_provider_runtime_facet_validation_failures_for(materialized)
    for validator in (
        relevance_host_projection_planner_runtime_facet_validation_failures_for,
        relevance_projection_worker_runtime_facet_validation_failures_for,
        relevance_authority_local_readiness_runtime_facet_validation_failures_for,
    ):
        for plugin_id, detail in validator(materialized).items():
            failures.setdefault(plugin_id, detail)
    return failures


__all__ = (
    "published_relevance_provider_runtime_facets",
    "relevance_provider_runtime_facet_validation_failures_for",
    "relevance_runtime_facet_validation_failures_for",
)
