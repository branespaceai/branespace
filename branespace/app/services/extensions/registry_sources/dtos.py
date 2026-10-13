from __future__ import annotations

from dataclasses import dataclass

PLUGIN_REGISTRY_ACQUISITION_UNAVAILABLE_REASON = (
    "Confirm this registry’s package signing root before installing plugins."
)


@dataclass(frozen=True, slots=True)
class PluginRegistrySourceRecommendationResult:
    kind: str
    display_name: str
    base_url: str
    protocol_version: str
    requires_explicit_confirmation: bool
    allow_insecure_http: bool


@dataclass(frozen=True, slots=True)
class PluginRegistryPublicKeyResult:
    key_id: str
    algorithm: str
    fingerprint: str
    status: str


@dataclass(frozen=True, slots=True)
class PluginRegistryProbeResult:
    base_url: str
    registry_id: str
    registry_name: str
    protocol_version: str
    identity_digest: str
    api_base_url: str
    catalog_snapshot_url: str
    public_keys: tuple[PluginRegistryPublicKeyResult, ...]
    capabilities: tuple[str, ...]
    anonymous_access: bool
    terms_url: str | None
    privacy_url: str | None
    generated_at: str
    acquisition_ready: bool
    acquisition_available: bool
    acquisition_unavailable_reason: str


@dataclass(frozen=True, slots=True)
class PluginRegistrySourceResult:
    source_id: str
    kind: str
    display_name: str
    base_url: str
    registry_id: str
    protocol_version: str
    identity_digest: str
    api_base_url: str
    catalog_snapshot_url: str
    public_keys: tuple[PluginRegistryPublicKeyResult, ...]
    anonymous_access: bool
    allow_insecure_http: bool
    enabled: bool
    priority: int
    revision: str
    status: str
    created_at: str
    updated_at: str
    deleted_at: str | None
    acquisition_ready: bool
    acquisition_available: bool
    acquisition_unavailable_reason: str


@dataclass(frozen=True, slots=True)
class PluginRegistrySourceMutationResult:
    source: PluginRegistrySourceResult
    changed: bool


@dataclass(frozen=True, slots=True)
class PluginRegistrySourceListResult:
    recommended: PluginRegistrySourceRecommendationResult
    sources: tuple[PluginRegistrySourceResult, ...]
    acquisition_available: bool
    acquisition_unavailable_reason: str


@dataclass(frozen=True, slots=True)
class PluginRegistryPublisherResult:
    publisher_id: str
    slug: str
    display_name: str
    description: str
    claimed_verification: str
    website_url: str | None
    source_profile_url: str | None


@dataclass(frozen=True, slots=True)
class PluginRegistryCompatibilityResult:
    kernel: str
    frontend_sdk: str | None
    backend_sdk: str | None
    platforms: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PluginRegistryCatalogItemResult:
    plugin_id: str
    slug: str
    display_name: str
    summary: str
    publisher: PluginRegistryPublisherResult
    current_version: str
    claimed_release_channel: str
    claimed_trust_mode: str
    claimed_verification: str
    categories: tuple[str, ...]
    tags: tuple[str, ...]
    icon_url: str
    license_spdx: str
    source_repository_url: str | None
    documentation_url: str | None
    compatibility: PluginRegistryCompatibilityResult
    updated_at: str
    featured: bool
    claims_official: bool
    acquisition_available: bool
    acquisition_unavailable_reason: str


@dataclass(frozen=True, slots=True)
class PluginRegistryCatalogPageResult:
    source_id: str
    source_revision: str
    registry_id: str
    identity_digest: str
    page: int
    page_size: int
    total: int
    total_pages: int
    items: tuple[PluginRegistryCatalogItemResult, ...]
    acquisition_available: bool
    acquisition_unavailable_reason: str
