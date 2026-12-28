"""Read-only provider coordinates of route-bound relevance facets."""

from __future__ import annotations

from branespace.app.runtime.plugins.artifacts import PluginRuntimeArtifactSnapshot
from branespace.app.runtime.plugins.snapshot_imports import RuntimeArtifactImportProvenance
from branespace.kernel.services.capabilities.registry import ActiveCapabilityProviderDescriptor
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)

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


def _validate_projection_runtime(
    activated: ActivatedPluginManifest,
    *,
    role: str,
    error: type[ValueError],
    provider_facets: tuple[RelevanceProviderRuntimeFacet, ...],
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
    runtime_import_provenance: RuntimeArtifactImportProvenance | None,
) -> None:
    runtime_revision = activated.runtime_artifact_revision
    if runtime_revision is None or not activated.manifest.runtime_artifacts:
        raise error(f"relevance {role}s require activated runtime artifacts.")
    if type(runtime_artifact_snapshot) is not PluginRuntimeArtifactSnapshot:
        raise error(f"relevance {role}s require an exact runtime artifact snapshot.")
    if type(runtime_import_provenance) is not RuntimeArtifactImportProvenance:
        raise error(f"relevance {role} artifact provenance is unavailable.")
    try:
        snapshot_identity = (
            object.__getattribute__(runtime_artifact_snapshot, "plugin_id"),
            object.__getattribute__(runtime_artifact_snapshot, "runtime_artifact_revision"),
            tuple(
                artifact.path
                for artifact in object.__getattribute__(runtime_artifact_snapshot, "artifacts")
            ),
            tuple(path for path, _content in runtime_artifact_snapshot.contents),
        )
    except (AttributeError, TypeError, ValueError) as exc:
        raise error(f"relevance {role} runtime artifact snapshot is malformed.") from exc
    expected_paths = activated.manifest.runtime_artifacts
    if snapshot_identity != (
        activated.plugin_id,
        runtime_revision,
        expected_paths,
        expected_paths,
    ):
        raise error(f"relevance {role} runtime artifact snapshot does not match activation.")
    if len({facet.provider_id for facet in provider_facets}) != len(provider_facets):
        raise error(f"relevance {role}s require unique provider runtime facets.")
    for facet in provider_facets:
        if type(facet) is not RelevanceProviderRuntimeFacet or (
            facet.provider_plugin_id != activated.plugin_id
            or facet.provider_plugin_version != activated.version
            or facet.activated_manifest_digest != activated.manifest_digest
            or facet.runtime_artifact_revision != runtime_revision
        ):
            raise error(f"relevance {role} provider runtime facet does not match activation.")
