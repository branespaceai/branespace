from __future__ import annotations

import base64
import hashlib
import math
import struct
import unittest
from copy import deepcopy

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
    ModelEmbeddingContractValidationError,
    ModelEmbeddingRequest,
)
from branespace.kernel.domain.models.model_embedding_multimodal import (
    MODEL_EMBED_MULTIMODAL_ALIGNED_MODALITIES,
    MODEL_EMBED_MULTIMODAL_CONTRACT_DIGEST,
    MODEL_EMBED_MULTIMODAL_CONTRACT_ID,
    MODEL_EMBED_MULTIMODAL_MAX_INPUT_COUNT,
    MODEL_EMBED_MULTIMODAL_MAX_RASTER_AGGREGATE_AREA_PIXELS,
    MODEL_EMBED_MULTIMODAL_MAX_RASTER_CONTENT_CHUNK_BYTES,
    MODEL_EMBED_MULTIMODAL_MAX_RASTER_EDGE_PIXELS,
    MODEL_EMBED_MULTIMODAL_REQUEST_SCHEMA_ID,
    MODEL_EMBED_MULTIMODAL_RESPONSE_SCHEMA_ID,
    MODEL_EMBED_MULTIMODAL_RETRIEVAL_PAIRINGS,
    MODEL_EMBED_MULTIMODAL_SEMANTIC_PROFILE_ID,
    MODEL_EMBED_MULTIMODAL_UNIT_L2_NORM_TOLERANCE,
    MODEL_EMBED_MULTIMODAL_VECTOR_SPACE_SCHEMA_ID,
    ModelMultimodalEmbeddingContractValidationError,
    ModelMultimodalEmbeddingRequest,
    ModelMultimodalEmbeddingResponse,
    ModelMultimodalEmbeddingVectorSpace,
    model_embedding_multimodal_vector_space_digest,
    validate_model_embed_multimodal_response_for_request,
    validate_model_embed_multimodal_response_for_vector_space,
)
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from branespace.plugin_api.contracts.models import embed_multimodal_v1 as public_contract
from tests.support.plugins.catalog import PLUGIN_SOURCE_ROOTS

CORE_MODELS_PLUGIN_ID = "ai.branespace.core.models"
PROVIDER_ARTIFACT_DIGEST = "sha256:" + "a" * 64
SEMANTIC_PROFILE_DIGEST = "sha256:6e9485d285995114857c7ba33dc4d12739bb1b2d0d30e33ea6d6e7c4a40283a9"
REQUEST_SCHEMA_DIGEST = "sha256:fe6edd5d51e3b82b837a1aa2fe68e82f17e4fc52873d5bdec6385a09dfed7503"
RESPONSE_SCHEMA_DIGEST = "sha256:8c8788f8b0170956c4d420fcece25129b459ebd0b64c039f1b8e5e9d3df93854"

VALIDATION_BUDGET = CapabilityContractInstanceValidationBudget(
    max_nodes=4_000,
    max_depth=16,
    max_string_utf8_bytes=4_000_000,
    max_array_items=1_000,
    max_integer_bits=128,
)


def encoded_vector(*values: float) -> str:
    return base64.b64encode(struct.pack(f"<{len(values)}f", *values)).decode("ascii")


def raster_block(
    content: bytes = b"bounded-raster-content",
    *,
    media_type: object = "image/png",
    width_pixels: object = 16,
    height_pixels: object = 8,
) -> dict[str, object]:
    chunks = [
        base64.b64encode(
            content[offset : offset + MODEL_EMBED_MULTIMODAL_MAX_RASTER_CONTENT_CHUNK_BYTES]
        ).decode("ascii")
        for offset in range(0, len(content), MODEL_EMBED_MULTIMODAL_MAX_RASTER_CONTENT_CHUNK_BYTES)
    ]
    return {
        "type": "raster_image",
        "media_type": media_type,
        "encoding": "base64_chunks",
        "data_base64_chunks": chunks,
        "size_bytes": len(content),
        "sha256": "sha256:" + hashlib.sha256(content).hexdigest(),
        "width_pixels": width_pixels,
        "height_pixels": height_pixels,
    }


def request_payload(
    *inputs: dict[str, object],
    purpose: object = "retrieval_document",
    model_id: str = "fixture-joint-embedding-v1",
) -> dict[str, object]:
    return {
        "schema_version": 1,
        "input": list(inputs or ({"type": "text", "text": "hello"}, raster_block())),
        "purpose": purpose,
        "model": {"requested_model_id": model_id},
        "metadata": {},
    }


def resolved_target(
    *,
    retrieval_pairings: object = MODEL_EMBED_MULTIMODAL_RETRIEVAL_PAIRINGS,
    dimensions: object = 2,
    normalization: object = "unit_l2",
) -> dict[str, object]:
    return {
        "revision_kind": "immutable",
        "revision_id": "fixture.joint.weights.v1",
        "dimensions": dimensions,
        "aligned_modalities": list(MODEL_EMBED_MULTIMODAL_ALIGNED_MODALITIES),
        "retrieval_pairings": list(retrieval_pairings),
        "text_query_preprocessing_id": "fixture.joint.text.query.v1",
        "text_document_preprocessing_id": "fixture.joint.text.document.v1",
        "raster_query_preprocessing_id": "fixture.joint.raster.query.v1",
        "raster_document_preprocessing_id": "fixture.joint.raster.document.v1",
        "normalization": normalization,
    }


def vector_space(
    *,
    target: dict[str, object] | None = None,
) -> ModelMultimodalEmbeddingVectorSpace:
    return ModelMultimodalEmbeddingVectorSpace.from_resolved_target(
        provider_id="ai.branespace.provider.fixture.multimodal_embedding",
        provider_plugin_id="ai.branespace.provider.fixture",
        provider_artifact_digest=PROVIDER_ARTIFACT_DIGEST,
        model_id="fixture-joint-embedding-v1",
        resolved_target=resolved_target() if target is None else target,
    )


def response_payload(
    space: ModelMultimodalEmbeddingVectorSpace,
    *vectors: tuple[float, ...],
) -> dict[str, object]:
    values = vectors or ((0.6, 0.8), (0.8, 0.6))
    return {
        "schema_version": 1,
        "vectors": [{"data": encoded_vector(*vector)} for vector in values],
        "vector_space": dict(space.payload),
    }


class ModelMultimodalEmbeddingContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.discovery = discover_source_plugins(PLUGIN_SOURCE_ROOTS)
        cls.catalog = DeclaredCapabilityContractCatalog.from_source_records(cls.discovery.records)
        cls.package = next(
            package
            for package in cls.catalog.packages()
            if package.declared_steward_plugin_id == CORE_MODELS_PLUGIN_ID
            and package.contract_id == MODEL_EMBED_MULTIMODAL_CONTRACT_ID
        )

    def test_additive_package_facade_and_literal_digests_are_exact(self) -> None:
        self.assertEqual(self.discovery.errors, ())
        self.assertEqual(self.discovery.conflicts, ())
        self.assertEqual(self.package.semantic_profile_digest, SEMANTIC_PROFILE_DIGEST)
        self.assertEqual(self.package.request_schema_digest, REQUEST_SCHEMA_DIGEST)
        self.assertEqual(self.package.response_schema_digest, RESPONSE_SCHEMA_DIGEST)
        self.assertEqual(self.package.contract_digest, MODEL_EMBED_MULTIMODAL_CONTRACT_DIGEST)
        self.assertIn(
            "67,108,864 raster pixels",
            self.package.semantic_profile_document,
        )
        self.assertIn("absolute norm error at most 0.00001", self.package.semantic_profile_document)
        self.assertIn("does not decode image bytes", self.package.semantic_profile_document)
        self.assertNotEqual(MODEL_EMBED_MULTIMODAL_CONTRACT_DIGEST, MODEL_EMBED_CONTRACT_DIGEST)
        core_models = next(
            record.manifest
            for record in self.discovery.records
            if record.manifest.id == CORE_MODELS_PLUGIN_ID
        )
        self.assertEqual(core_models.version, "0.1.5")
        self.assertIs(
            public_contract.ModelMultimodalEmbeddingRequest,
            ModelMultimodalEmbeddingRequest,
        )
        self.assertEqual(
            public_contract.MODEL_EMBED_MULTIMODAL_CONTRACT_DIGEST,
            MODEL_EMBED_MULTIMODAL_CONTRACT_DIGEST,
        )
        self.assertIs(
            public_contract.MODEL_EMBED_REQUIRED_RISK_CLASS,
            MODEL_EMBED_REQUIRED_RISK_CLASS,
        )
        self.assertIs(public_contract.MODEL_EMBED_REQUIRED_RISK_CLASS, RiskClass.HIGH)
        self.assertEqual(
            public_contract.MODEL_EMBED_MULTIMODAL_MAX_RASTER_AGGREGATE_AREA_PIXELS,
            MODEL_EMBED_MULTIMODAL_MAX_RASTER_AGGREGATE_AREA_PIXELS,
        )
        self.assertEqual(public_contract.MODEL_EMBED_MULTIMODAL_REQUEST_SCHEMA_VERSION, 1)
        self.assertEqual(public_contract.MODEL_EMBED_MULTIMODAL_RESPONSE_SCHEMA_VERSION, 1)
        self.assertEqual(
            public_contract.MODEL_EMBED_MULTIMODAL_UNIT_L2_NORM_TOLERANCE,
            MODEL_EMBED_MULTIMODAL_UNIT_L2_NORM_TOLERANCE,
        )
        self.assertEqual(
            {name for name in vars(public_contract) if not name.startswith("_")},
            set(public_contract.__all__),
        )

    def test_declared_schemas_accept_the_canonical_mixed_exchange(self) -> None:
        request = request_payload()
        response = response_payload(vector_space())

        validate_capability_contract_instance(
            self.package.request_schema,
            deepcopy(request),
            budget=VALIDATION_BUDGET,
        )
        validate_capability_contract_instance(
            self.package.response_schema,
            deepcopy(response),
            budget=VALIDATION_BUDGET,
        )
        ModelMultimodalEmbeddingRequest.from_payload(request)
        ModelMultimodalEmbeddingResponse.from_payload(response)

    def test_mixed_request_validates_content_identity_and_freezes_input(self) -> None:
        payload = request_payload()
        request = ModelMultimodalEmbeddingRequest.from_payload(payload)
        payload["input"][0]["text"] = "changed"  # type: ignore[index]
        payload["input"][1]["sha256"] = "sha256:" + "b" * 64  # type: ignore[index]

        self.assertEqual(request.input_modalities, ("text", "raster_image"))
        self.assertEqual(request.purpose, "retrieval_document")
        self.assertEqual(request.requested_model_id, "fixture-joint-embedding-v1")
        self.assertEqual(request.payload["input"][0]["text"], "hello")
        with self.assertRaises(TypeError):
            request.payload["input"][0]["text"] = "changed"

    def test_payload_validation_does_not_claim_raster_codec_or_dimension_proof(self) -> None:
        declared_only = raster_block(
            b"not-an-image-codec-payload",
            media_type="image/png",
            width_pixels=320,
            height_pixels=200,
        )

        request = ModelMultimodalEmbeddingRequest.from_payload(request_payload(declared_only))

        self.assertEqual(request.input_modalities, ("raster_image",))
        self.assertEqual(request.payload["input"][0]["width_pixels"], 320)
        self.assertIn("does not decode image bytes", self.package.semantic_profile_document)

    def test_raster_rejects_content_media_dimension_and_shape_drift(self) -> None:
        large_width = MODEL_EMBED_MULTIMODAL_MAX_RASTER_EDGE_PIXELS
        invalid_blocks: list[dict[str, object]] = []

        wrong_digest = raster_block()
        wrong_digest["sha256"] = "sha256:" + "b" * 64
        invalid_blocks.append(wrong_digest)
        wrong_size = raster_block()
        wrong_size["size_bytes"] = 1
        invalid_blocks.append(wrong_size)
        invalid_blocks.extend(
            (
                raster_block(media_type="image/svg+xml"),
                raster_block(media_type=[]),
                raster_block(width_pixels=True),
                raster_block(width_pixels=0),
                raster_block(width_pixels=large_width, height_pixels=large_width),
                raster_block() | {"encoding": "base64"},
                raster_block() | {"extra": "forbidden"},
            )
        )
        malformed_base64 = raster_block()
        malformed_base64["data_base64_chunks"] = ["%%%PRIVATE_SENTINEL%%%"]
        invalid_blocks.append(malformed_base64)

        for block in invalid_blocks:
            with (
                self.subTest(block=block),
                self.assertRaises(ModelMultimodalEmbeddingContractValidationError) as raised,
            ):
                ModelMultimodalEmbeddingRequest.from_payload(request_payload(block))
            self.assertNotIn("PRIVATE_SENTINEL", str(raised.exception))

    def test_chunk_order_is_canonical_and_request_count_is_bounded(self) -> None:
        content = b"a" * (MODEL_EMBED_MULTIMODAL_MAX_RASTER_CONTENT_CHUNK_BYTES + 1)
        valid = raster_block(content)
        ModelMultimodalEmbeddingRequest.from_payload(request_payload(valid))

        noncanonical = deepcopy(valid)
        chunks = noncanonical["data_base64_chunks"]
        assert isinstance(chunks, list)
        chunks[0] = base64.b64encode(b"a").decode("ascii")
        with self.assertRaises(ModelMultimodalEmbeddingContractValidationError):
            ModelMultimodalEmbeddingRequest.from_payload(request_payload(noncanonical))

        inputs = tuple(
            {"type": "text", "text": str(index)}
            for index in range(MODEL_EMBED_MULTIMODAL_MAX_INPUT_COUNT + 1)
        )
        with self.assertRaises(ModelMultimodalEmbeddingContractValidationError):
            ModelMultimodalEmbeddingRequest.from_payload(request_payload(*inputs))

    def test_aggregate_raster_pixel_work_is_bounded(self) -> None:
        full_area = raster_block(width_pixels=8_192, height_pixels=4_096)
        request = ModelMultimodalEmbeddingRequest.from_payload(
            request_payload(deepcopy(full_area), deepcopy(full_area))
        )

        self.assertEqual(
            2
            * request.payload["input"][0]["width_pixels"]
            * request.payload["input"][0]["height_pixels"],
            MODEL_EMBED_MULTIMODAL_MAX_RASTER_AGGREGATE_AREA_PIXELS,
        )
        with self.assertRaises(ModelMultimodalEmbeddingContractValidationError):
            ModelMultimodalEmbeddingRequest.from_payload(
                request_payload(
                    deepcopy(full_area),
                    deepcopy(full_area),
                    deepcopy(full_area),
                )
            )

    def test_vector_space_digest_commits_alignment_and_preprocessing(self) -> None:
        sealed = vector_space()
        expected = "sha256:" + hashlib.sha256(canonical_json_bytes(sealed.payload)).hexdigest()

        self.assertEqual(sealed.digest, expected)
        self.assertEqual(model_embedding_multimodal_vector_space_digest(sealed), expected)
        self.assertEqual(
            sealed.payload["schema_id"],
            MODEL_EMBED_MULTIMODAL_VECTOR_SPACE_SCHEMA_ID,
        )
        for field, replacement in (
            ("text_query_preprocessing_id", "fixture.joint.text.query.v2"),
            ("raster_document_preprocessing_id", "fixture.joint.raster.document.v2"),
            ("retrieval_pairings", ["text:raster_image"]),
            ("normalization", "none"),
        ):
            changed = dict(sealed.payload)
            changed[field] = replacement
            self.assertNotEqual(
                ModelMultimodalEmbeddingVectorSpace.from_payload(changed).digest,
                expected,
            )

    def test_vector_space_rejects_incomparable_or_noncanonical_identity(self) -> None:
        valid = resolved_target()
        invalid_targets = (
            valid | {"aligned_modalities": ["raster_image", "text"]},
            valid | {"retrieval_pairings": ["text:text"]},
            valid | {"retrieval_pairings": ["text:text", "raster_image:raster_image"]},
            valid | {"retrieval_pairings": ["raster_image:text", "text:raster_image"]},
            valid | {"retrieval_pairings": ["text:raster_image", "text:raster_image"]},
            valid | {"retrieval_pairings": [{}]},
            valid | {"dimensions": True},
            valid | {"revision_kind": []},
            valid | {"normalization": []},
            valid | {"extra": "forbidden"},
        )
        for target in invalid_targets:
            with (
                self.subTest(target=target),
                self.assertRaises(ModelMultimodalEmbeddingContractValidationError),
            ):
                vector_space(target=target)

    def test_response_matches_order_model_space_and_request_modality(self) -> None:
        sealed = vector_space()
        request = ModelMultimodalEmbeddingRequest.from_payload(request_payload())
        response = ModelMultimodalEmbeddingResponse.from_payload(response_payload(sealed))

        self.assertIs(
            validate_model_embed_multimodal_response_for_vector_space(
                request,
                response,
                sealed,
            ),
            response,
        )
        self.assertEqual(
            response.float_vectors,
            (
                (0.6000000238418579, 0.800000011920929),
                (0.800000011920929, 0.6000000238418579),
            ),
        )
        self.assertEqual(response.vector_space, sealed)

        wrong_count = ModelMultimodalEmbeddingResponse.from_payload(
            response_payload(sealed, (0.6, 0.8))
        )
        wrong_model_payload = response_payload(sealed)
        wrong_model_payload["vector_space"]["model_id"] = "other"  # type: ignore[index]
        wrong_model = ModelMultimodalEmbeddingResponse.from_payload(wrong_model_payload)
        for invalid in (wrong_count, wrong_model):
            with self.assertRaises(ModelMultimodalEmbeddingContractValidationError):
                validate_model_embed_multimodal_response_for_vector_space(
                    request,
                    invalid,
                    sealed,
                )

        one_way_space = vector_space(
            target=resolved_target(retrieval_pairings=("text:raster_image",))
        )
        raster_query = ModelMultimodalEmbeddingRequest.from_payload(
            request_payload(raster_block(), purpose="retrieval_query")
        )
        raster_response = ModelMultimodalEmbeddingResponse.from_payload(
            response_payload(one_way_space, (0.6, 0.8))
        )
        with self.assertRaises(ModelMultimodalEmbeddingContractValidationError):
            validate_model_embed_multimodal_response_for_vector_space(
                raster_query,
                raster_response,
                one_way_space,
            )

    def test_response_rejects_nonfinite_zero_and_malformed_vectors(self) -> None:
        sealed = vector_space()
        for values in ((0.0, 0.0), (math.inf, 1.0), (math.nan, 1.0)):
            with (
                self.subTest(values=values),
                self.assertRaises(ModelMultimodalEmbeddingContractValidationError),
            ):
                ModelMultimodalEmbeddingResponse.from_payload(response_payload(sealed, values))

    def test_unit_l2_claim_uses_tight_overflow_safe_norm_validation(self) -> None:
        one_dimension = vector_space(target=resolved_target(dimensions=1))
        ModelMultimodalEmbeddingResponse.from_payload(
            response_payload(
                one_dimension,
                (1.0 + MODEL_EMBED_MULTIMODAL_UNIT_L2_NORM_TOLERANCE / 2,),
            )
        )

        for values in (
            (1.0 + 2 * MODEL_EMBED_MULTIMODAL_UNIT_L2_NORM_TOLERANCE,),
            (3.4e38,),
        ):
            with (
                self.subTest(values=values),
                self.assertRaises(ModelMultimodalEmbeddingContractValidationError),
            ):
                ModelMultimodalEmbeddingResponse.from_payload(
                    response_payload(one_dimension, values)
                )

        unnormalized_space = vector_space(target=resolved_target(normalization="none"))
        ModelMultimodalEmbeddingResponse.from_payload(
            response_payload(unnormalized_space, (1.0, 2.0))
        )

    def test_public_exchange_validation_requires_the_exact_sealed_space(self) -> None:
        sealed = vector_space()
        request = ModelMultimodalEmbeddingRequest.from_payload(request_payload())
        response = ModelMultimodalEmbeddingResponse.from_payload(response_payload(sealed))

        with self.assertRaises(ModelMultimodalEmbeddingContractValidationError):
            validate_model_embed_multimodal_response_for_request(
                request,
                response,
                None,  # type: ignore[arg-type]
            )

        for field, replacement in (
            ("provider_id", "ai.branespace.provider.other"),
            ("provider_artifact_digest", "sha256:" + "b" * 64),
            ("raster_document_preprocessing_id", "fixture.joint.raster.document.v2"),
        ):
            drifted_payload = response_payload(sealed)
            drifted_payload["vector_space"][field] = replacement  # type: ignore[index]
            drifted_response = ModelMultimodalEmbeddingResponse.from_payload(drifted_payload)
            with (
                self.subTest(field=field),
                self.assertRaises(ModelMultimodalEmbeddingContractValidationError),
            ):
                validate_model_embed_multimodal_response_for_request(
                    request,
                    drifted_response,
                    sealed,
                )

    def test_existing_text_contract_stays_text_only(self) -> None:
        with self.assertRaises(ModelEmbeddingContractValidationError):
            ModelEmbeddingRequest.from_payload(request_payload(raster_block()))
        self.assertEqual(
            MODEL_EMBED_MULTIMODAL_REQUEST_SCHEMA_ID, "model.embed.request.multimodal.v1"
        )
        self.assertEqual(
            MODEL_EMBED_MULTIMODAL_RESPONSE_SCHEMA_ID, "model.embed.response.multimodal.v1"
        )
        self.assertEqual(
            MODEL_EMBED_MULTIMODAL_SEMANTIC_PROFILE_ID,
            "model.embed.semantics.multimodal.v1",
        )


if __name__ == "__main__":
    unittest.main()
