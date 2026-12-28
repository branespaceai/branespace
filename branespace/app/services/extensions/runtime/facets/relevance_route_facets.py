"""Read-only provider coordinates of route-bound relevance facets."""

from __future__ import annotations

from branespace.kernel.services.capabilities.registry import ActiveCapabilityProviderDescriptor

from .relevance_provider_facets import RelevanceProviderRouteSupport, RelevanceProviderRuntimeFacet


class _RelevanceRouteFacet:
    __slots__ = ()
    _provider_runtime_facet: RelevanceProviderRuntimeFacet
    _route_support: RelevanceProviderRouteSupport

    @property
    def provider_runtime_facet(self) -> RelevanceProviderRuntimeFacet:
        return self._provider_runtime_facet

    @property
    def provider(self) -> ActiveCapabilityProviderDescriptor:
        return self.provider_runtime_facet.provider

    @property
    def provider_id(self) -> str:
        return self.provider_runtime_facet.provider_id

    @property
    def provider_plugin_id(self) -> str:
        return self.provider_runtime_facet.provider_plugin_id

    @property
    def provider_plugin_version(self) -> str:
        return self.provider_runtime_facet.provider_plugin_version

    @property
    def activated_manifest_digest(self) -> str:
        return self.provider_runtime_facet.activated_manifest_digest

    @property
    def runtime_artifact_revision(self) -> str:
        return self.provider_runtime_facet.runtime_artifact_revision

    @property
    def provider_artifact_digest(self) -> str:
        return self.provider_runtime_facet.provider_artifact_digest

    @property
    def artifact_paths(self) -> tuple[str, ...]:
        return self.provider_runtime_facet.artifact_paths

    @property
    def route_support(self) -> RelevanceProviderRouteSupport:
        return self._route_support
