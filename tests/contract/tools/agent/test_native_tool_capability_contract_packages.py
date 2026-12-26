from __future__ import annotations

import base64
import hashlib
import unittest

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
)
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractInstanceValidationError,
)
from branespace.kernel.domain.tools.capabilities.image_generation import (
    IMAGE_GENERATE_CAPABILITY_NAME,
    IMAGE_GENERATE_CONTRACT_DIGEST,
    IMAGE_GENERATE_CONTRACT_ID,
    IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID,
    IMAGE_GENERATE_REQUEST_SCHEMA_ID,
    IMAGE_GENERATE_RESPONSE_SCHEMA_ID,
    ImageGenerationContractValidationError,
    ImageGenerationRequest,
    ImageGenerationResponse,
    validate_image_generate_response_for_request,
)
from branespace.kernel.domain.tools.capabilities.image_generation_authority import (
    ImageGenerationAuthorityScope,
    ImageGenerationAuthorityValidationError,
)
from branespace.kernel.domain.tools.capabilities.image_generation_authority_v2 import (
    ImageGenerationAuthorityScope as ImageGenerationAuthorityScopeV2,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CONTRACT_DIGEST as IMAGE_GENERATE_V2_CONTRACT_DIGEST,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CONTRACT_ID as IMAGE_GENERATE_V2_CONTRACT_ID,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_MAX_CONTENT_BYTES as IMAGE_GENERATE_V2_MAX_CONTENT_BYTES,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_MAX_CONTENT_CHUNK_BYTES,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_REQUEST_SCHEMA_ID as IMAGE_GENERATE_V2_REQUEST_SCHEMA_ID,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_RESPONSE_SCHEMA_ID as IMAGE_GENERATE_V2_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    ImageGenerationContractValidationError as ImageGenerationV2ContractValidationError,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    ImageGenerationRequest as ImageGenerationRequestV2,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    ImageGenerationResponse as ImageGenerationResponseV2,
)
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_CAPABILITY_NAME,
    WEB_SEARCH_CONTRACT_DIGEST,
    WEB_SEARCH_CONTRACT_ID,
    WEB_SEARCH_MAX_SOURCES,
    WEB_SEARCH_REQUEST_SCHEMA_ID,
    WEB_SEARCH_RESPONSE_SCHEMA_ID,
    WebSearchContractValidationError,
    WebSearchRequest,
    WebSearchResponse,
    normalize_web_search_source_url,
    validate_web_search_response_for_request,
)
from branespace.kernel.domain.tools.capabilities.web_search_authority import (
    WebSearchAuthorityScope,
    WebSearchAuthorityValidationError,
)
from branespace.kernel.services.capabilities.catalog import CapabilityCatalog
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from branespace.plugin_api.contracts.tools.image_generate_v1 import (
    ImageGenerationRequest as PublicImageGenerationRequest,
)
from branespace.plugin_api.contracts.tools.image_generate_v2 import (
    ImageGenerationRequest as PublicImageGenerationRequestV2,
)
from branespace.plugin_api.contracts.tools.web_search_v1 import (
    WebSearchRequest as PublicWebSearchRequest,
)
from tools.repository.repository_paths import REPOSITORY_ROOT

PLUGIN_ROOT = REPOSITORY_ROOT / "plugins"

IMAGE_SEMANTIC_DIGEST = "sha256:1cc66c829f80e3aa9b7128772c3f944a71ebe47721353f901913d2c5f1731346"
IMAGE_REQUEST_DIGEST = "sha256:3097525586fa049a17f95e3d18ec461346f35de540c88a9a336735545a4ab65a"
IMAGE_RESPONSE_DIGEST = "sha256:047ca1caa2c4b71a45794312d0a3dfbf386276364d8a544b326b69a2ccd1e207"
IMAGE_V2_SEMANTIC_DIGEST = "sha256:e009e9d137372421f0375c1ea5a68aa21749a58f7efe0a2ad150056794294510"
IMAGE_V2_REQUEST_DIGEST = "sha256:7500e3ff27eef631640a1b3ece89731b24b022b414296ac95b0fae519199fe27"
IMAGE_V2_RESPONSE_DIGEST = "sha256:883f88ee7931384e49efd59fea83b31065b46ce97f77a924c69c105ac71994b2"
WEB_SEMANTIC_DIGEST = "sha256:a1afd75760da981b893569035711702a74217e7869b821936a57ab3755c46b86"
WEB_REQUEST_DIGEST = "sha256:d47a96fbafa3c2d1a1cea1d36631946f434887fdaf62d89eab36c85f219d90e2"
WEB_RESPONSE_DIGEST = "sha256:51bec21df6b605dbf52a51e978eb9e5efeaf7a651ecf2f71219ae08eb0cde9c7"

VALIDATION_BUDGET = CapabilityContractInstanceValidationBudget(
    max_nodes=2_000,
    max_depth=16,
    max_string_utf8_bytes=2_000_000,
    max_array_items=1_000,
    max_integer_bits=128,
)


def image_request_payload(*, display_name: str = "portrait.webp") -> dict[str, object]:
    return {
        "schema_version": 1,
        "prompt": "A quiet portrait in a library.",
        "display_name": display_name,
        "model": {"requested_model_id": "model.one"},
    }


def image_response_payload(
    *,
    display_name: str = "portrait.webp",
    content: bytes | None = None,
) -> dict[str, object]:
    image = content if content is not None else b"RIFF\x08\x00\x00\x00WEBP"
    return {
        "schema_version": 1,
        "image": {
            "display_name": display_name,
            "media_type": "image/webp",
            "encoding": "base64",
            "data_base64": base64.b64encode(image).decode("ascii"),
            "size_bytes": len(image),
            "sha256": f"sha256:{hashlib.sha256(image).hexdigest()}",
        },
        "provider_trace": {
            "provider_id": "provider.one.image",
            "provider_plugin_id": "provider.one",
            "request_schema": IMAGE_GENERATE_REQUEST_SCHEMA_ID,
            "response_schema": IMAGE_GENERATE_RESPONSE_SCHEMA_ID,
        },
    }


def image_v2_request_payload(*, display_name: str = "portrait.png") -> dict[str, object]:
    return {
        "schema_version": 2,
        "prompt": "A quiet portrait in a library.",
        "display_name": display_name,
        "model": {"requested_model_id": "model.one"},
    }


def image_v2_response_payload(
    *,
    display_name: str = "portrait.png",
    content: bytes | None = None,
) -> dict[str, object]:
    image = content if content is not None else b"\x89PNG\r\n\x1a\ncontent"
    chunks = [
        base64.b64encode(image[offset : offset + IMAGE_GENERATE_MAX_CONTENT_CHUNK_BYTES]).decode(
            "ascii"
        )
        for offset in range(0, len(image), IMAGE_GENERATE_MAX_CONTENT_CHUNK_BYTES)
    ]
    return {
        "schema_version": 2,
        "image": {
            "display_name": display_name,
            "media_type": "image/png",
            "encoding": "base64_chunks",
            "data_base64_chunks": chunks,
            "size_bytes": len(image),
            "sha256": f"sha256:{hashlib.sha256(image).hexdigest()}",
        },
        "provider_trace": {
            "provider_id": "provider.one.image",
            "provider_plugin_id": "provider.one",
            "request_schema": IMAGE_GENERATE_V2_REQUEST_SCHEMA_ID,
            "response_schema": IMAGE_GENERATE_V2_RESPONSE_SCHEMA_ID,
        },
    }


def web_request_payload(*, max_sources: int = 2) -> dict[str, object]:
    return {
        "schema_version": 1,
        "query": "What is the current primary source?",
        "model": {"requested_model_id": "model.one"},
        "search": {"max_sources": max_sources},
    }


def web_response_payload() -> dict[str, object]:
    return {
        "schema_version": 1,
        "answer": "The bounded provider answer.",
        "sources": [
            {"url": "https://example.com/source", "title": "Primary source"},
            {"url": "https://example.org/", "title": "Supporting source"},
        ],
        "provider_trace": {
            "provider_id": "provider.one.search",
            "provider_plugin_id": "provider.one",
            "request_schema": WEB_SEARCH_REQUEST_SCHEMA_ID,
            "response_schema": WEB_SEARCH_RESPONSE_SCHEMA_ID,
        },
    }


class NativeToolCapabilityContractPackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.discovery = discover_source_plugins([PLUGIN_ROOT])
        cls.catalog = DeclaredCapabilityContractCatalog.from_source_records(cls.discovery.records)
        cls.packages = {
            package.contract_id: package
            for package in cls.catalog.packages()
            if package.declared_steward_plugin_id == IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID
        }
        cls.image = cls.packages[IMAGE_GENERATE_CONTRACT_ID]
        cls.image_v2 = cls.packages[IMAGE_GENERATE_V2_CONTRACT_ID]
        cls.web = cls.packages[WEB_SEARCH_CONTRACT_ID]

    def test_steward_preserves_native_packages_beside_mcp_and_routing_packages(self) -> None:
        self.assertEqual(self.discovery.errors, ())
        self.assertEqual(self.discovery.conflicts, ())
        self.assertEqual(
            frozenset(self.packages),
            frozenset(
                (
                    IMAGE_GENERATE_CONTRACT_ID,
                    IMAGE_GENERATE_V2_CONTRACT_ID,
                    WEB_SEARCH_CONTRACT_ID,
                    "mcp.catalog.read.v1",
                    "mcp.tool.invoke.v1",
                    "profile.route.v1",
                    "schedule.next.v1",
                )
            ),
        )
        self.assertEqual(self.image.capability_name, IMAGE_GENERATE_CAPABILITY_NAME)
        self.assertEqual(self.web.capability_name, WEB_SEARCH_CAPABILITY_NAME)
        self.assertEqual(self.image.contract_digest, IMAGE_GENERATE_CONTRACT_DIGEST)
        self.assertEqual(self.image_v2.contract_digest, IMAGE_GENERATE_V2_CONTRACT_DIGEST)
        self.assertEqual(self.web.contract_digest, WEB_SEARCH_CONTRACT_DIGEST)
        self.assertEqual(
            self.packages["schedule.next.v1"].contract_digest,
            "sha256:c6f55b4b4643a5eb5c36b4c2206799a7960ff018e34686747d66996ec356df31",
        )

        manifest = next(
            record.manifest
            for record in self.discovery.records
            if record.manifest.id == IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID
        )
        providers = CapabilityCatalog.from_manifests([manifest])
        self.assertEqual(manifest.version, "0.1.3")
        self.assertEqual(manifest.entrypoints, {})
        self.assertEqual(manifest.capabilities.provides, ())
        self.assertEqual(manifest.capabilities.requires, ())
        self.assertEqual(manifest.capabilities.contract_requirements, ())
        self.assertEqual(manifest.runtime_artifacts, ())
        self.assertEqual(providers.providers_for(IMAGE_GENERATE_CAPABILITY_NAME), ())
        self.assertEqual(providers.providers_for(WEB_SEARCH_CAPABILITY_NAME), ())

    def test_component_digests_and_schema_ids_are_literal(self) -> None:
        self.assertEqual(
            (
                self.image.semantic_profile_digest,
                self.image.request_schema_digest,
                self.image.response_schema_digest,
                self.image.request_schema_id,
                self.image.response_schema_id,
            ),
            (
                IMAGE_SEMANTIC_DIGEST,
                IMAGE_REQUEST_DIGEST,
                IMAGE_RESPONSE_DIGEST,
                IMAGE_GENERATE_REQUEST_SCHEMA_ID,
                IMAGE_GENERATE_RESPONSE_SCHEMA_ID,
            ),
        )
        self.assertEqual(
            (
                self.image_v2.semantic_profile_digest,
                self.image_v2.request_schema_digest,
                self.image_v2.response_schema_digest,
                self.image_v2.request_schema_id,
                self.image_v2.response_schema_id,
            ),
            (
                IMAGE_V2_SEMANTIC_DIGEST,
                IMAGE_V2_REQUEST_DIGEST,
                IMAGE_V2_RESPONSE_DIGEST,
                IMAGE_GENERATE_V2_REQUEST_SCHEMA_ID,
                IMAGE_GENERATE_V2_RESPONSE_SCHEMA_ID,
            ),
        )
        self.assertEqual(
            (
                self.web.semantic_profile_digest,
                self.web.request_schema_digest,
                self.web.response_schema_digest,
                self.web.request_schema_id,
                self.web.response_schema_id,
            ),
            (
                WEB_SEMANTIC_DIGEST,
                WEB_REQUEST_DIGEST,
                WEB_RESPONSE_DIGEST,
                WEB_SEARCH_REQUEST_SCHEMA_ID,
                WEB_SEARCH_RESPONSE_SCHEMA_ID,
            ),
        )

    def test_representative_payloads_pass_schema_and_domain_validation(self) -> None:
        image_request = ImageGenerationRequest.from_payload(image_request_payload())
        image_response = ImageGenerationResponse.from_payload(image_response_payload())
        web_request = WebSearchRequest.from_payload(web_request_payload())
        web_response = WebSearchResponse.from_payload(web_response_payload())

        for schema, payload in (
            (self.image.request_schema, image_request.payload),
            (self.image.response_schema, image_response.payload),
            (self.web.request_schema, web_request.payload),
            (self.web.response_schema, web_response.payload),
        ):
            validate_capability_contract_instance(
                schema,
                payload,
                budget=VALIDATION_BUDGET,
            )
        validate_image_generate_response_for_request(image_request, image_response)
        validate_web_search_response_for_request(web_request, web_response)
        self.assertEqual(image_response.content, b"RIFF\x08\x00\x00\x00WEBP")
        self.assertEqual(web_response.sources[0]["title"], "Primary source")

        image_v2_request = ImageGenerationRequestV2.from_payload(image_v2_request_payload())
        image_v2_response = ImageGenerationResponseV2.from_payload(image_v2_response_payload())
        validate_capability_contract_instance(
            self.image_v2.request_schema,
            image_v2_request.payload,
            budget=VALIDATION_BUDGET,
        )
        validate_capability_contract_instance(
            self.image_v2.response_schema,
            image_v2_response.payload,
            budget=VALIDATION_BUDGET,
        )
        self.assertEqual(image_v2_response.content, b"\x89PNG\r\n\x1a\ncontent")

    def test_image_v2_accepts_the_exact_aggregate_bound_and_rejects_overflow(self) -> None:
        maximum = b"\x89PNG\r\n\x1a\n" + bytes(IMAGE_GENERATE_V2_MAX_CONTENT_BYTES - 8)
        response = ImageGenerationResponseV2.from_payload(
            image_v2_response_payload(content=maximum)
        )
        self.assertEqual(len(response.content), IMAGE_GENERATE_V2_MAX_CONTENT_BYTES)
        self.assertEqual(len(response.payload["image"]["data_base64_chunks"]), 11)

        with self.assertRaises(ImageGenerationV2ContractValidationError):
            ImageGenerationResponseV2.from_payload(
                image_v2_response_payload(content=maximum + b"x")
            )

        noncanonical = image_v2_response_payload()
        noncanonical["image"]["data_base64_chunks"] = ["iVBORw0KGgoKY29udGVudA==="]  # type: ignore[index]
        with self.assertRaises(ImageGenerationV2ContractValidationError):
            ImageGenerationResponseV2.from_payload(noncanonical)

    def test_image_response_error_order_is_version_specific(self) -> None:
        # Both the byte count and file signature are wrong.
        v1 = image_response_payload(content=b"wrong")
        v2 = image_v2_response_payload(content=b"wrong")
        for payload in (v1, v2):
            image = payload["image"]
            assert isinstance(image, dict)
            image["size_bytes"] = 1

        with self.assertRaisesRegex(
            ImageGenerationContractValidationError, "byte count is invalid"
        ):
            ImageGenerationResponse.from_payload(v1)
        with self.assertRaisesRegex(
            ImageGenerationV2ContractValidationError, "bytes do not match the media type"
        ):
            ImageGenerationResponseV2.from_payload(v2)

    def test_image_domain_rejects_unsafe_or_unfulfillable_names_and_byte_drift(self) -> None:
        invalid_requests = (
            image_request_payload(display_name="portrait"),
            image_request_payload(display_name="../portrait.webp"),
            image_request_payload(display_name="portrait.svg"),
        )
        for payload in invalid_requests:
            with (
                self.subTest(payload=payload),
                self.assertRaises(ImageGenerationContractValidationError),
            ):
                ImageGenerationRequest.from_payload(payload)

        invalid_responses = []
        noncanonical = image_response_payload()
        noncanonical["image"]["data_base64"] = "UklGRggAAABXRUJQ=="  # type: ignore[index]
        invalid_responses.append(noncanonical)
        wrong_hash = image_response_payload()
        wrong_hash["image"]["sha256"] = "sha256:" + ("0" * 64)  # type: ignore[index]
        invalid_responses.append(wrong_hash)
        wrong_signature = image_response_payload(content=b"not a webp")
        invalid_responses.append(wrong_signature)
        for payload in invalid_responses:
            with (
                self.subTest(payload=payload),
                self.assertRaises(ImageGenerationContractValidationError),
            ):
                ImageGenerationResponse.from_payload(payload)

        request = ImageGenerationRequest.from_payload(image_request_payload())
        renamed = ImageGenerationResponse.from_payload(
            image_response_payload(display_name="other.webp")
        )
        with self.assertRaises(ImageGenerationContractValidationError):
            validate_image_generate_response_for_request(request, renamed)

    def test_web_sources_are_normalized_unique_bounded_and_request_limited(self) -> None:
        self.assertEqual(
            normalize_web_search_source_url("https://EXAMPLE.com:443"),
            "https://example.com/",
        )
        invalid_urls = (
            "ftp://example.com/",
            "https://user@example.com/",
            "https://example.com/#fragment",
        )
        for url in invalid_urls:
            with self.subTest(url=url), self.assertRaises(WebSearchContractValidationError):
                normalize_web_search_source_url(url)

        duplicate = web_response_payload()
        duplicate["sources"][1]["url"] = "https://example.com/source"  # type: ignore[index]
        with self.assertRaises(WebSearchContractValidationError):
            WebSearchResponse.from_payload(duplicate)

        unnormalized = web_response_payload()
        unnormalized["sources"][0]["url"] = "https://EXAMPLE.com:443/source"  # type: ignore[index]
        with self.assertRaises(WebSearchContractValidationError):
            WebSearchResponse.from_payload(unnormalized)

        request = WebSearchRequest.from_payload(web_request_payload(max_sources=1))
        response = WebSearchResponse.from_payload(web_response_payload())
        with self.assertRaises(WebSearchContractValidationError):
            validate_web_search_response_for_request(request, response)

    def test_schema_and_domain_reject_shape_drift(self) -> None:
        image = {**image_request_payload(), "provider_id": "caller-chosen"}
        web = {**web_response_payload(), "raw_provider_body": {}}
        with self.assertRaises(CapabilityContractInstanceValidationError):
            validate_capability_contract_instance(
                self.image.request_schema,
                image,
                budget=VALIDATION_BUDGET,
            )
        with self.assertRaises(ImageGenerationContractValidationError):
            ImageGenerationRequest.from_payload(image)
        with self.assertRaises(CapabilityContractInstanceValidationError):
            validate_capability_contract_instance(
                self.web.response_schema,
                web,
                budget=VALIDATION_BUDGET,
            )
        with self.assertRaises(WebSearchContractValidationError):
            WebSearchResponse.from_payload(web)

    def test_authority_scopes_are_distinct_exact_and_digestible(self) -> None:
        parts = {
            "provider_id": "provider.one",
            "provider_plugin_id": "plugin.one",
            "provider_class": "cloud_api",
            "model_id": "model.one",
            "data_egress_class": "external_provider",
            "connection_type_id": "connection.one",
        }
        image = ImageGenerationAuthorityScope.from_parts(**parts)
        image_v2 = ImageGenerationAuthorityScopeV2.from_parts(**parts)
        web = WebSearchAuthorityScope.from_parts(**parts)
        self.assertNotEqual(image.schema_id, web.schema_id)
        self.assertNotEqual(image.schema_id, image_v2.schema_id)
        self.assertEqual(image.payload, web.payload)
        self.assertEqual(image.digest, web.digest)

        invalid = {**parts, "data_egress_class": "none"}
        with self.assertRaises(ImageGenerationAuthorityValidationError):
            ImageGenerationAuthorityScope.from_parts(**invalid)
        with self.assertRaises(WebSearchAuthorityValidationError):
            WebSearchAuthorityScope.from_parts(**invalid)

    def test_plugin_api_values_are_exact_aliases_not_copies(self) -> None:
        self.assertIs(PublicImageGenerationRequest, ImageGenerationRequest)
        self.assertIs(PublicImageGenerationRequestV2, ImageGenerationRequestV2)
        self.assertIs(PublicWebSearchRequest, WebSearchRequest)
        self.assertLessEqual(len(web_response_payload()["sources"]), WEB_SEARCH_MAX_SOURCES)


if __name__ == "__main__":
    unittest.main()
