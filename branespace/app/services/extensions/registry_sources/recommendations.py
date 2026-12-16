from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from urllib.parse import urlsplit

from branespace.app.services.extensions.registry import (
    REGISTRY_PROTOCOL_VERSION,
    RegistryClientError,
    canonicalize_registry_base_url,
)
from branespace.app.services.extensions.registry.contracts import (
    OFFICIAL_PLUGIN_REGISTRY_BASE_URL,
    OFFICIAL_PLUGIN_REGISTRY_SOURCE_KIND,
)
from branespace.app.services.extensions.registry.contracts import (
    OFFICIAL_PLUGIN_REGISTRY_ID as OFFICIAL_PLUGIN_REGISTRY_ID,
)

from .dtos import PluginRegistrySourceRecommendationResult

OFFICIAL_PLUGIN_REGISTRY_DISPLAY_NAME = "Official branespace Registry"

DEVELOPMENT_MODE_ENVIRONMENT_VARIABLE = "BRANESPACE_DEVELOPMENT_MODE"
DEVELOPMENT_REGISTRY_URL_ENVIRONMENT_VARIABLE = "BRANESPACE_DEVELOPMENT_REGISTRY_URL"
DEVELOPMENT_PLUGIN_REGISTRY_DISPLAY_NAME = "Local development Registry"


class PluginRegistryRecommendationConfigurationError(ValueError):
    pass


def plugin_registry_source_recommendation_from_environment(
    environment: Mapping[str, str],
) -> PluginRegistrySourceRecommendationResult:
    mode = environment.get(DEVELOPMENT_MODE_ENVIRONMENT_VARIABLE)
    configured_url = environment.get(DEVELOPMENT_REGISTRY_URL_ENVIRONMENT_VARIABLE)
    if mode not in {None, "1"}:
        raise PluginRegistryRecommendationConfigurationError(
            f"{DEVELOPMENT_MODE_ENVIRONMENT_VARIABLE} must be exactly 1 when present."
        )
    if configured_url is None:
        return official_plugin_registry_source_recommendation()
    if mode != "1":
        raise PluginRegistryRecommendationConfigurationError(
            f"{DEVELOPMENT_REGISTRY_URL_ENVIRONMENT_VARIABLE} requires "
            f"{DEVELOPMENT_MODE_ENVIRONMENT_VARIABLE}=1."
        )
    try:
        base_url = canonicalize_registry_base_url(
            configured_url,
            allow_insecure_http=True,
        )
    except RegistryClientError as exc:
        raise PluginRegistryRecommendationConfigurationError(
            "development registry URL is invalid."
        ) from exc
    if base_url == OFFICIAL_PLUGIN_REGISTRY_BASE_URL:
        raise PluginRegistryRecommendationConfigurationError(
            "development registry URL must not impersonate the official registry."
        )
    if not _is_loopback_origin(base_url):
        raise PluginRegistryRecommendationConfigurationError(
            "development registry URL must use a canonical loopback origin."
        )
    return PluginRegistrySourceRecommendationResult(
        kind="custom",
        display_name=DEVELOPMENT_PLUGIN_REGISTRY_DISPLAY_NAME,
        base_url=base_url,
        protocol_version=REGISTRY_PROTOCOL_VERSION,
        requires_explicit_confirmation=True,
        allow_insecure_http=base_url.startswith("http://"),
    )


def official_plugin_registry_source_recommendation() -> PluginRegistrySourceRecommendationResult:
    return PluginRegistrySourceRecommendationResult(
        kind=OFFICIAL_PLUGIN_REGISTRY_SOURCE_KIND,
        display_name=OFFICIAL_PLUGIN_REGISTRY_DISPLAY_NAME,
        base_url=OFFICIAL_PLUGIN_REGISTRY_BASE_URL,
        protocol_version=REGISTRY_PROTOCOL_VERSION,
        requires_explicit_confirmation=True,
        allow_insecure_http=False,
    )


def _is_loopback_origin(base_url: str) -> bool:
    hostname = urlsplit(base_url).hostname
    if hostname == "localhost":
        return True
    if hostname is None:
        return False
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False
