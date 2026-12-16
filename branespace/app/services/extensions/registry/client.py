from __future__ import annotations

from .contracts import (
    REGISTRY_CATALOG_DEFAULT_PAGE_SIZE,
    REGISTRY_CATALOG_MAX_BYTES,
    REGISTRY_DISCOVERY_MAX_BYTES,
    REGISTRY_READ_TIMEOUT_SECONDS,
    RegistryCatalogPage,
    RegistryClientError,
    RegistryDiscovery,
    RegistryHttpResponse,
    RegistryReadTransport,
    RegistryResponseError,
)
from .parsing import (
    parse_bounded_json_object,
    parse_registry_catalog_page,
    parse_registry_discovery,
)
from .urls import (
    build_registry_catalog_url,
    build_registry_discovery_url,
    canonicalize_registry_base_url,
    normalize_registry_api_base_url,
    require_catalog_page,
    require_catalog_page_size,
)


class PluginRegistryClient:
    def __init__(self, transport: RegistryReadTransport) -> None:
        self._transport = transport

    def discover(
        self,
        base_url: str,
        *,
        allow_insecure_http: bool = False,
    ) -> RegistryDiscovery:
        approved_base_url = canonicalize_registry_base_url(
            base_url,
            allow_insecure_http=allow_insecure_http,
        )
        discovery_url = build_registry_discovery_url(approved_base_url)
        response = self._get_json(discovery_url, max_bytes=REGISTRY_DISCOVERY_MAX_BYTES)
        value = parse_bounded_json_object(
            response.body,
            max_bytes=REGISTRY_DISCOVERY_MAX_BYTES,
        )
        return parse_registry_discovery(value, approved_base_url=approved_base_url)

    def list_plugins(
        self,
        discovery: RegistryDiscovery,
        *,
        q: str | None = None,
        page: int = 1,
        page_size: int = REGISTRY_CATALOG_DEFAULT_PAGE_SIZE,
        source_kind: str | None = None,
    ) -> RegistryCatalogPage:
        if not isinstance(discovery, RegistryDiscovery):
            raise RegistryResponseError("registry discovery input is invalid.")
        if not discovery.anonymous_access:
            raise RegistryResponseError(
                "registry catalog browsing requires anonymous protocol access."
            )
        requested_page = require_catalog_page(page)
        requested_page_size = require_catalog_page_size(page_size)
        approved_base_url = canonicalize_registry_base_url(
            discovery.base_url,
            allow_insecure_http=discovery.base_url.startswith("http://"),
        )
        approved_api_base_url = normalize_registry_api_base_url(
            discovery.api_base_url,
            approved_base_url=approved_base_url,
        )
        catalog_url = build_registry_catalog_url(
            approved_api_base_url,
            q=q,
            page=requested_page,
            page_size=requested_page_size,
            source_kind=source_kind,
            registry_id=discovery.registry_id,
        )
        response = self._get_json(catalog_url, max_bytes=REGISTRY_CATALOG_MAX_BYTES)
        value = parse_bounded_json_object(
            response.body,
            max_bytes=REGISTRY_CATALOG_MAX_BYTES,
        )
        return parse_registry_catalog_page(
            value,
            approved_base_url=approved_base_url,
            expected_page=requested_page,
            expected_page_size=requested_page_size,
        )

    def _get_json(self, url: str, *, max_bytes: int) -> RegistryHttpResponse:
        try:
            response = self._transport.get(
                url,
                max_bytes=max_bytes,
                timeout_seconds=REGISTRY_READ_TIMEOUT_SECONDS,
            )
        except RegistryClientError:
            raise
        except Exception as exc:
            raise RegistryResponseError("registry read failed.") from exc
        _validate_json_response(response, requested_url=url, max_bytes=max_bytes)
        return response


def _validate_json_response(
    response: RegistryHttpResponse,
    *,
    requested_url: str,
    max_bytes: int,
) -> None:
    if not isinstance(response, RegistryHttpResponse):
        raise RegistryResponseError("registry transport returned an invalid response.")
    if response.requested_url != requested_url or response.final_url != requested_url:
        raise RegistryResponseError("registry response URL changed during the read.")
    if type(response.status) is not int or response.status != 200:
        raise RegistryResponseError("registry response must use HTTP status 200.")
    if type(response.content_type) is not str:
        raise RegistryResponseError("registry response content type is invalid.")
    media_type = response.content_type.partition(";")[0].strip().lower()
    if media_type != "application/json":
        raise RegistryResponseError("registry response must use application/json.")
    if response.content_encoding is not None and type(response.content_encoding) is not str:
        raise RegistryResponseError("registry response content encoding is invalid.")
    content_encoding = (response.content_encoding or "identity").strip().lower()
    if content_encoding != "identity":
        raise RegistryResponseError("registry response content encoding is unsupported.")
    if type(response.body) is not bytes or not response.body or len(response.body) > max_bytes:
        raise RegistryResponseError("registry response body exceeds the supported limit.")
