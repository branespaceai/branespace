from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class PluginRegistrySourceEndpointError(RuntimeError):
    """Base failure exposed by the transport-neutral registry endpoint."""


class PluginRegistrySourceEndpointConflict(PluginRegistrySourceEndpointError):
    """The requested identity or compare-and-swap revision conflicts."""


class PluginRegistrySourceEndpointNotFound(PluginRegistrySourceEndpointError):
    """The named durable registry source does not exist."""


class PluginRegistrySourceEndpointRejected(PluginRegistrySourceEndpointError):
    """The command or explicit registry read was safely rejected."""


class PluginRegistrySourceEndpointUnavailable(PluginRegistrySourceEndpointError):
    """The durable service or selected remote registry is unavailable."""


class PluginRegistrySourceEndpointOutcomeUnknown(PluginRegistrySourceEndpointUnavailable):
    """A mutation response was lost after its durable outcome became uncertain."""


@dataclass(frozen=True, slots=True)
class PluginRegistryTrustedKeyProjection:
    key_id: str
    algorithm: str
    fingerprint: str
    status: str


@dataclass(frozen=True, slots=True)
class PluginRegistryRecommendedSourceProjection:
    kind: str
    display_name: str
    base_url: str
    allow_insecure_http: bool


@dataclass(frozen=True, slots=True)
class PluginRegistrySourceProjection:
    source_id: str
    kind: str
    registry_id: str
    display_name: str
    base_url: str
    api_base_url: str
    protocol_version: str
    anonymous_access: bool
    enabled: bool
    priority: int
    allow_insecure_http: bool
    identity_digest: str
    revision: str
    status: str
    created_at: str
    updated_at: str
    deleted_at: str | None
    acquisition_ready: bool
    acquisition_available: bool
    acquisition_unavailable_reason: str
    trusted_keys: tuple[PluginRegistryTrustedKeyProjection, ...]


@dataclass(frozen=True, slots=True)
class PluginRegistrySourceListProjection:
    recommended: PluginRegistryRecommendedSourceProjection
    acquisition_available: bool
    acquisition_unavailable_reason: str
    sources: tuple[PluginRegistrySourceProjection, ...]


@dataclass(frozen=True, slots=True)
class PluginRegistryProbeProjection:
    registry_id: str
    registry_name: str
    base_url: str
    api_base_url: str
    protocol_version: str
    anonymous_access: bool
    identity_digest: str
    acquisition_ready: bool
    acquisition_available: bool
    acquisition_unavailable_reason: str
    trusted_keys: tuple[PluginRegistryTrustedKeyProjection, ...]


@dataclass(frozen=True, slots=True)
class PluginRegistrySourceMutationProjection:
    source: PluginRegistrySourceProjection
    changed: bool


@dataclass(frozen=True, slots=True)
class PluginRegistryCatalogItemProjection:
    plugin_id: str
    display_name: str
    summary: str
    current_version: str
    release_channel: str
    publisher_id: str
    publisher_name: str
    publisher_verification: str
    trust_mode: str
    verification: str
    categories: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PluginRegistryCatalogProjection:
    source_id: str
    registry_id: str
    page: int
    page_size: int
    total: int
    total_pages: int
    acquisition_available: bool
    items: tuple[PluginRegistryCatalogItemProjection, ...]


class PluginRegistrySourceEndpoint(Protocol):
    def acquisition(self, *, operation: str, source_id: str, **values) -> dict: ...

    def list_sources(self) -> PluginRegistrySourceListProjection: ...

    def get_source(
        self,
        *,
        source_id: str,
    ) -> PluginRegistrySourceProjection: ...

    def probe_source(
        self,
        *,
        base_url: str,
        allow_insecure_http: bool,
    ) -> PluginRegistryProbeProjection: ...

    def create_source(
        self,
        *,
        kind: str,
        base_url: str,
        allow_insecure_http: bool,
        display_name: str,
        enabled: bool,
        priority: int,
        expected_registry_id: str,
        expected_identity_digest: str,
    ) -> PluginRegistrySourceMutationProjection: ...

    def replace_source(
        self,
        *,
        source_id: str,
        expected_revision: str,
        display_name: str,
        enabled: bool,
        priority: int,
    ) -> PluginRegistrySourceMutationProjection: ...

    def delete_source(
        self,
        *,
        source_id: str,
        expected_revision: str,
    ) -> PluginRegistrySourceMutationProjection: ...

    def list_catalog(
        self,
        *,
        source_id: str,
        q: str | None,
        page: int,
        page_size: int,
    ) -> PluginRegistryCatalogProjection: ...
