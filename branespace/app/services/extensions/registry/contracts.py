from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

REGISTRY_PROTOCOL = "ai.branespace.registry"
REGISTRY_PROTOCOL_VERSION = "1.0"
REGISTRY_DISCOVERY_PATH = "/.well-known/branespace-registry.json"
REGISTRY_API_PATH = "/api/registry/v1"
REGISTRY_CATALOG_SNAPSHOT_PATH = "/api/registry/v1/catalog/snapshot"
REGISTRY_DISCOVERY_MAX_BYTES = 64 * 1024
REGISTRY_CATALOG_MAX_BYTES = 1024 * 1024
REGISTRY_READ_TIMEOUT_SECONDS = 5.0
REGISTRY_CATALOG_DEFAULT_PAGE_SIZE = 12
REGISTRY_CATALOG_MAX_PAGE_SIZE = 50
OFFICIAL_PLUGIN_REGISTRY_SOURCE_KIND = "official"
OFFICIAL_PLUGIN_REGISTRY_BASE_URL = "https://registry.branespace.ai"
OFFICIAL_PLUGIN_REGISTRY_ID = "ai.branespace.registry.official"


def is_official_plugin_registry(
    kind: str | None, registry_id: str | None, api_base_url: str
) -> bool:
    return (
        kind == OFFICIAL_PLUGIN_REGISTRY_SOURCE_KIND
        and registry_id == OFFICIAL_PLUGIN_REGISTRY_ID
        and api_base_url == OFFICIAL_PLUGIN_REGISTRY_BASE_URL + REGISTRY_API_PATH
    )


class RegistryClientError(RuntimeError):
    """Base error for a rejected registry read or protocol document."""


class RegistryUrlValidationError(RegistryClientError):
    """Raised when a registry URL is not an approved canonical endpoint."""


class RegistryProtocolValidationError(RegistryClientError):
    """Raised when untrusted registry JSON does not satisfy protocol v1."""


class RegistryResponseError(RegistryClientError):
    """Raised when a registry HTTP response violates the read contract."""


class RegistryTransportError(RegistryClientError):
    """Raised when the concrete read transport cannot complete a safe GET."""


@dataclass(frozen=True)
class RegistryHttpResponse:
    requested_url: str
    final_url: str
    status: int
    content_type: str
    body: bytes
    content_encoding: str | None = None


class RegistryReadTransport(Protocol):
    def get(
        self,
        url: str,
        *,
        max_bytes: int,
        timeout_seconds: float,
    ) -> RegistryHttpResponse: ...


@dataclass(frozen=True)
class RegistryPublicKey:
    key_id: str
    algorithm: str
    encoded_public_key: str
    fingerprint: str
    status: str


@dataclass(frozen=True)
class RegistryDiscovery:
    base_url: str
    registry_id: str
    name: str
    api_base_url: str
    catalog_snapshot_url: str
    public_keys: tuple[RegistryPublicKey, ...]
    capabilities: tuple[str, ...]
    anonymous_access: bool
    terms_url: str | None
    privacy_url: str | None
    generated_at: str
    identity_digest: str
    acquisition_ready: bool


@dataclass(frozen=True)
class RegistryPublisherSummary:
    publisher_id: str
    slug: str
    display_name: str
    description: str
    claimed_verification: str
    website_url: str | None
    source_profile_url: str | None


@dataclass(frozen=True)
class RegistryCompatibility:
    kernel: str
    frontend_sdk: str | None
    backend_sdk: str | None
    platforms: tuple[str, ...]


@dataclass(frozen=True)
class RegistryCatalogItem:
    plugin_id: str
    slug: str
    display_name: str
    summary: str
    publisher: RegistryPublisherSummary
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
    compatibility: RegistryCompatibility
    updated_at: str
    featured: bool
    claims_official: bool


@dataclass(frozen=True)
class RegistryCatalogPage:
    items: tuple[RegistryCatalogItem, ...]
    page: int
    page_size: int
    total: int
    total_pages: int
