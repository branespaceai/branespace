from __future__ import annotations

import json
import unittest

from branespace.app.services.extensions.registry import (
    REGISTRY_CATALOG_MAX_BYTES,
    REGISTRY_DISCOVERY_MAX_BYTES,
    REGISTRY_READ_TIMEOUT_SECONDS,
    PluginRegistryClient,
    RegistryHttpResponse,
    RegistryProtocolValidationError,
    RegistryResponseError,
    RegistryUrlValidationError,
    build_registry_catalog_url,
    canonicalize_registry_base_url,
)
from branespace.app.services.extensions.registry.parsing import (
    parse_bounded_json_object,
    parse_registry_catalog_page,
    parse_registry_discovery,
)

ORIGIN = "https://registry.branespace.ai"
PLACEHOLDER_KEY = "PROTOTYPE_ONLY_REPLACE_WITH_REAL_ED25519_PUBLIC_KEY"


def discovery_value(
    *,
    public_keys: list[dict[str, object]] | None = None,
    anonymous_access: bool = True,
) -> dict[str, object]:
    return {
        "protocol": "ai.branespace.registry",
        "protocolVersion": "1.0",
        "id": "ai.branespace.registry.official",
        "name": "Official branespace Registry",
        "origin": ORIGIN,
        "apiBaseUrl": ORIGIN + "/api/registry/v1",
        "catalogSnapshotUrl": ORIGIN + "/api/registry/v1/catalog/snapshot",
        "publicKeys": public_keys
        if public_keys is not None
        else [
            {
                "id": "official-prototype-2026-01",
                "algorithm": "ed25519",
                "publicKey": PLACEHOLDER_KEY,
                "status": "prototype-placeholder",
            }
        ],
        "capabilities": [
            "search",
            "packages",
            "release-descriptors",
            "publishers",
            "categories",
        ],
        "anonymousAccess": anonymous_access,
        "termsUrl": ORIGIN + "/docs/registry-terms",
        "privacyUrl": ORIGIN + "/docs/privacy",
        "generatedAt": "2026-08-20T12:00:00.000Z",
    }


def catalog_item(plugin_id: str = "ai.branespace.standard.spatial") -> dict[str, object]:
    return {
        "id": plugin_id,
        "slug": "spatial-workspace",
        "displayName": "  Spatial   Workspace ",
        "summary": "A standard spatial workspace.",
        "publisher": {
            "id": "ai.branespace",
            "slug": "branespace",
            "displayName": "branespace",
            "description": "The official project.",
            "verification": "official",
            "websiteUrl": "https://branespace.ai",
            "sourceProfileUrl": "https://github.com/branespaceai",
        },
        "currentVersion": "0.1.0",
        "releaseChannel": "stable",
        "trustMode": "trusted-native",
        "verification": "official",
        "categories": ["UI & Visualization", "Productivity"],
        "tags": ["webgpu", "spatial"],
        "iconUrl": "/icons/spatial.svg",
        "licenseSpdx": "Apache-2.0",
        "sourceRepositoryUrl": "https://github.com/branespaceai/branespace",
        "documentationUrl": "/docs/spatial-workspace",
        "compatibility": {
            "kernel": ">=0.1.0 <0.3.0",
            "frontendSdk": "^1.0.0",
            "backendSdk": "^1.0.0",
            "platforms": ["macOS", "Linux", "Windows"],
        },
        "updatedAt": "2026-08-05T00:00:00.000Z",
        "featured": True,
        "official": True,
    }


def catalog_page_value(
    *,
    items: list[dict[str, object]] | None = None,
    page: int = 1,
    page_size: int = 12,
    total: int | None = None,
) -> dict[str, object]:
    exact_items = items if items is not None else [catalog_item()]
    exact_total = len(exact_items) if total is None else total
    return {
        "items": exact_items,
        "page": page,
        "pageSize": page_size,
        "total": exact_total,
        "totalPages": max(1, (exact_total + page_size - 1) // page_size),
    }


class FakeTransport:
    def __init__(self, responses: list[RegistryHttpResponse]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, int, float]] = []

    def get(self, url: str, *, max_bytes: int, timeout_seconds: float) -> RegistryHttpResponse:
        self.calls.append((url, max_bytes, timeout_seconds))
        response = self.responses.pop(0)
        if response.requested_url == "<requested>":
            return RegistryHttpResponse(
                requested_url=url,
                final_url=url,
                status=response.status,
                content_type=response.content_type,
                content_encoding=response.content_encoding,
                body=response.body,
            )
        return response


def json_response(value: object) -> RegistryHttpResponse:
    return RegistryHttpResponse(
        requested_url="<requested>",
        final_url="<requested>",
        status=200,
        content_type="application/json; charset=utf-8",
        body=json.dumps(value).encode("utf-8"),
    )


class RegistryUrlTests(unittest.TestCase):
    def test_origin_rejects_ambiguous_or_non_origin_values(self) -> None:
        invalid = (
            "registry.branespace.ai",
            "ftp://registry.branespace.ai",
            "https://user@registry.branespace.ai",
            "https://registry.branespace.ai/plugins",
            "https://registry.branespace.ai?x=1",
            "https://registry.branespace.ai?",
            "https://registry.branespace.ai#x",
            "https://registry.branespace.ai#",
            "https://registry.branespace.ai.",
            "https://registry.branespace.ai:",
            "https://127.0.0.01",
            "https://reg_istry.branespace.ai",
            "https://régistry.branespace.ai",
            "https://registry.branespace.ai\t.evil.test",
        )
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(RegistryUrlValidationError):
                canonicalize_registry_base_url(value)

    def test_only_the_complete_official_coordinate_selects_core_compatibility(self) -> None:
        official = "ai.branespace.registry.official"
        for kind, registry_id, origin in (
            ("custom", official, ORIGIN),
            ("official", "test.example", ORIGIN),
            ("official", official, "https://registry.example"),
        ):
            with self.subTest(kind=kind, registry_id=registry_id, origin=origin):
                url = build_registry_catalog_url(
                    origin + "/api/registry/v1", source_kind=kind, registry_id=registry_id
                )
                self.assertNotIn("coreVersion", url)


class BoundedJsonTests(unittest.TestCase):
    def test_duplicate_keys_constants_long_numbers_and_deep_nesting_are_rejected(self) -> None:
        invalid = (
            b'{"id":1,"id":2}',
            b'{"value":NaN}',
            b'{"value":Infinity}',
            ('{"value":' + "1" * 129 + "}").encode(),
            ("[" * 65 + "0" + "]" * 65).encode(),
        )
        for raw in invalid:
            with self.subTest(raw=raw[:40]), self.assertRaises(RegistryProtocolValidationError):
                parse_bounded_json_object(raw, max_bytes=1_024)

    def test_empty_non_object_and_oversized_documents_are_rejected(self) -> None:
        for raw in (b"", b"[]", b'{"x":"' + b"a" * 50 + b'"}'):
            with self.subTest(raw=raw[:20]), self.assertRaises(RegistryProtocolValidationError):
                parse_bounded_json_object(raw, max_bytes=32)


class DiscoveryParsingTests(unittest.TestCase):
    def test_discovery_rejects_protocol_origin_endpoint_and_shape_confusion(self) -> None:
        mutations: list[tuple[str, object]] = [
            ("protocol", "example.registry"),
            ("protocolVersion", "2.0"),
            ("origin", "https://evil.test"),
            ("apiBaseUrl", ORIGIN + "/api/registry/v2"),
            ("apiBaseUrl", "https://evil.test/api/registry/v1"),
            ("catalogSnapshotUrl", ORIGIN + "/catalog"),
            ("anonymousAccess", 1),
            ("generatedAt", "2026-08-20 12:00:00Z"),
        ]
        for field, replacement in mutations:
            value = discovery_value()
            value[field] = replacement
            with (
                self.subTest(field=field),
                self.assertRaises((RegistryProtocolValidationError, RegistryUrlValidationError)),
            ):
                parse_registry_discovery(value, approved_base_url=ORIGIN)
        extra = discovery_value()
        extra["unexpected"] = True
        with self.assertRaises(RegistryProtocolValidationError):
            parse_registry_discovery(extra, approved_base_url=ORIGIN)

        surrogate = discovery_value()
        surrogate["name"] = "unsafe\ud800"
        with self.assertRaises(RegistryProtocolValidationError):
            parse_registry_discovery(surrogate, approved_base_url=ORIGIN)

        oversized_name = discovery_value()
        oversized_name["name"] = "x" * 129
        with self.assertRaises(RegistryProtocolValidationError):
            parse_registry_discovery(oversized_name, approved_base_url=ORIGIN)


class CatalogParsingTests(unittest.TestCase):
    def test_catalog_rejects_excess_items_duplicates_and_page_confusion(self) -> None:
        too_many = catalog_page_value(
            items=[catalog_item(f"example.plugin-{index}") for index in range(13)]
        )
        duplicate = catalog_page_value(items=[catalog_item(), catalog_item()])
        mismatched = catalog_page_value(page=2)
        for value in (too_many, duplicate, mismatched):
            with self.subTest(kind=id(value)), self.assertRaises(RegistryProtocolValidationError):
                parse_registry_catalog_page(
                    value,
                    approved_base_url=ORIGIN,
                    expected_page=1,
                    expected_page_size=12,
                )


class RegistryClientTests(unittest.TestCase):
    def test_client_uses_injected_transport_and_exact_read_limits(self) -> None:
        transport = FakeTransport(
            [json_response(discovery_value()), json_response(catalog_page_value())]
        )
        client = PluginRegistryClient(transport)
        discovery = client.discover(ORIGIN)
        page = client.list_plugins(discovery, q="local models")
        self.assertEqual(len(page.items), 1)
        self.assertEqual(
            transport.calls,
            [
                (
                    ORIGIN + "/.well-known/branespace-registry.json",
                    REGISTRY_DISCOVERY_MAX_BYTES,
                    REGISTRY_READ_TIMEOUT_SECONDS,
                ),
                (
                    ORIGIN + "/api/registry/v1/plugins?q=local+models&page=1&pageSize=12",
                    REGISTRY_CATALOG_MAX_BYTES,
                    REGISTRY_READ_TIMEOUT_SECONDS,
                ),
            ],
        )

    def test_client_rejects_response_status_type_encoding_redirect_and_size(self) -> None:
        discovery_url = ORIGIN + "/.well-known/branespace-registry.json"
        valid_body = json.dumps(discovery_value()).encode()
        responses = (
            RegistryHttpResponse(discovery_url, discovery_url, 204, "application/json", valid_body),
            RegistryHttpResponse(discovery_url, discovery_url, 200, "text/json", valid_body),
            RegistryHttpResponse(
                discovery_url, discovery_url, 200, "application/json", valid_body, "gzip"
            ),
            RegistryHttpResponse(
                discovery_url, ORIGIN + "/other", 200, "application/json", valid_body
            ),
            RegistryHttpResponse(
                discovery_url,
                discovery_url,
                200,
                "application/json",
                b"a" * (REGISTRY_DISCOVERY_MAX_BYTES + 1),
            ),
        )
        for response in responses:
            with self.subTest(response=response), self.assertRaises(RegistryResponseError):
                PluginRegistryClient(FakeTransport([response])).discover(ORIGIN)


if __name__ == "__main__":
    unittest.main()
