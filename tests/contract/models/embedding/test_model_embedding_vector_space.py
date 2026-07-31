from __future__ import annotations

import base64
import hashlib
import struct
import unittest

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_DISTANCE_METRIC,
    MODEL_EMBED_VECTOR_ENCODING,
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
    ModelEmbeddingContractValidationError,
    ModelEmbeddingRequest,
    ModelEmbeddingResponse,
    ModelEmbeddingVectorSpace,
    model_embedding_vector_space_digest,
    validate_model_embed_response_for_request,
    validate_model_embed_response_for_vector_space,
    validate_model_embedding_resolved_target,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

PROVIDER_ARTIFACT_DIGEST = "sha256:" + "a" * 64


def resolved_target(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "revision_kind": "immutable",
        "revision_id": "fixture.embedding.weights.v1",
        "dimensions": 2,
        "query_preprocessing_id": "fixture.embedding.query.v1",
        "document_preprocessing_id": "fixture.embedding.document.v1",
        "normalization": "none",
    }
    value.update(overrides)
    return value


def vector_space(**overrides: object) -> ModelEmbeddingVectorSpace:
    values: dict[str, object] = {
        "provider_id": "ai.branespace.provider.fixture.embedding",
        "provider_plugin_id": "ai.branespace.provider.fixture",
        "provider_artifact_digest": PROVIDER_ARTIFACT_DIGEST,
        "model_id": "fixture-embedding-1",
        "resolved_target": resolved_target(),
    }
    values.update(overrides)
    return ModelEmbeddingVectorSpace.from_resolved_target(**values)


def mutable_payload(value: ModelEmbeddingVectorSpace) -> dict[str, object]:
    payload = to_json_compatible(value.payload)
    if not isinstance(payload, dict):
        raise AssertionError("vector-space payload must be an object")
    return payload


def request(*texts: str, model_id: str = "fixture-embedding-1") -> ModelEmbeddingRequest:
    return ModelEmbeddingRequest.from_payload(
        {
            "schema_version": 1,
            "input": [{"type": "text", "text": text} for text in texts],
            "purpose": "retrieval_document",
            "model": {"requested_model_id": model_id},
        }
    )


def encoded_vector(*values: float) -> str:
    return base64.b64encode(struct.pack(f"<{len(values)}f", *values)).decode("ascii")


def response(
    sealed_space: ModelEmbeddingVectorSpace,
    *vectors: tuple[float, ...],
) -> ModelEmbeddingResponse:
    return ModelEmbeddingResponse.from_payload(
        {
            "schema_version": 1,
            "vectors": [{"data": encoded_vector(*values)} for values in vectors],
            "vector_space": mutable_payload(sealed_space),
        }
    )


class ModelEmbeddingVectorSpaceTests(unittest.TestCase):
    def test_host_constructs_and_freezes_the_complete_vector_space(self) -> None:
        target = resolved_target()
        sealed = ModelEmbeddingVectorSpace.from_resolved_target(
            provider_id="ai.branespace.provider.fixture.embedding",
            provider_plugin_id="ai.branespace.provider.fixture",
            provider_artifact_digest=PROVIDER_ARTIFACT_DIGEST,
            model_id="fixture-embedding-1",
            resolved_target=target,
        )
        target["revision_id"] = "changed"

        self.assertEqual(
            sealed.payload,
            {
                "schema_id": MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
                "provider_id": "ai.branespace.provider.fixture.embedding",
                "provider_plugin_id": "ai.branespace.provider.fixture",
                "provider_artifact_digest": PROVIDER_ARTIFACT_DIGEST,
                "model_id": "fixture-embedding-1",
                "revision_kind": "immutable",
                "revision_id": "fixture.embedding.weights.v1",
                "dimensions": 2,
                "query_preprocessing_id": "fixture.embedding.query.v1",
                "document_preprocessing_id": "fixture.embedding.document.v1",
                "encoding": MODEL_EMBED_VECTOR_ENCODING,
                "normalization": "none",
                "distance_metric": MODEL_EMBED_DISTANCE_METRIC,
            },
        )
        self.assertEqual(sealed.model_id, "fixture-embedding-1")
        self.assertEqual(sealed.dimensions, 2)
        with self.assertRaises(TypeError):
            sealed.payload["model_id"] = "changed"

    def test_parts_constructor_uses_the_same_host_seal(self) -> None:
        from_target = vector_space()
        from_parts = ModelEmbeddingVectorSpace.from_parts(
            provider_id="ai.branespace.provider.fixture.embedding",
            provider_plugin_id="ai.branespace.provider.fixture",
            provider_artifact_digest=PROVIDER_ARTIFACT_DIGEST,
            model_id="fixture-embedding-1",
            revision_kind="immutable",
            revision_id="fixture.embedding.weights.v1",
            dimensions=2,
            query_preprocessing_id="fixture.embedding.query.v1",
            document_preprocessing_id="fixture.embedding.document.v1",
            normalization="none",
        )

        self.assertEqual(from_parts.payload, from_target.payload)
        self.assertEqual(from_parts.digest, from_target.digest)

    def test_digest_is_canonical_sha256_of_the_complete_identity(self) -> None:
        sealed = vector_space()
        reordered = ModelEmbeddingVectorSpace.from_payload(
            dict(reversed(tuple(mutable_payload(sealed).items())))
        )
        expected = "sha256:" + hashlib.sha256(canonical_json_bytes(sealed.payload)).hexdigest()

        self.assertEqual(sealed.digest, expected)
        self.assertEqual(model_embedding_vector_space_digest(sealed), expected)
        self.assertEqual(reordered.digest, expected)
        self.assertRegex(expected, r"^sha256:[0-9a-f]{64}$")

    def test_every_mathematical_space_identity_field_changes_the_digest(self) -> None:
        original = vector_space()
        payload = mutable_payload(original)
        variants: list[dict[str, object]] = []
        replacements: dict[str, object] = {
            "provider_id": "ai.branespace.provider.other.embedding",
            "provider_plugin_id": "ai.branespace.provider.other",
            "provider_artifact_digest": "sha256:" + "b" * 64,
            "model_id": "fixture-embedding-2",
            "revision_kind": "provider_managed",
            "revision_id": "fixture.embedding.weights.v2",
            "dimensions": 3,
            "query_preprocessing_id": "fixture.embedding.query.v2",
            "document_preprocessing_id": "fixture.embedding.document.v2",
            "normalization": "unit_l2",
        }
        for field_name, replacement in replacements.items():
            variants.append(payload | {field_name: replacement})

        for variant in variants:
            with self.subTest(variant=variant):
                self.assertNotEqual(
                    ModelEmbeddingVectorSpace.from_payload(variant).digest,
                    original.digest,
                )

        self.assertEqual(original.payload["encoding"], MODEL_EMBED_VECTOR_ENCODING)
        self.assertEqual(original.payload["distance_metric"], MODEL_EMBED_DISTANCE_METRIC)

    def test_resolver_owns_exactly_six_closed_fields(self) -> None:
        validated = validate_model_embedding_resolved_target(resolved_target())
        self.assertEqual(
            set(validated),
            {
                "revision_kind",
                "revision_id",
                "dimensions",
                "query_preprocessing_id",
                "document_preprocessing_id",
                "normalization",
            },
        )

        valid = resolved_target()
        invalid_targets = (
            valid | {"provider_id": "provider-must-be-host-owned"},
            valid | {"encoding": MODEL_EMBED_VECTOR_ENCODING},
            valid | {"distance_metric": MODEL_EMBED_DISTANCE_METRIC},
            {key: value for key, value in valid.items() if key != "revision_id"},
        )
        for invalid in invalid_targets:
            with (
                self.subTest(invalid=invalid),
                self.assertRaises(ModelEmbeddingContractValidationError),
            ):
                vector_space(resolved_target=invalid)

    def test_space_rejects_invalid_host_and_resolver_identity(self) -> None:
        invalid_parts = (
            {"provider_id": " padded "},
            {"provider_plugin_id": ""},
            {"provider_artifact_digest": "sha256:" + "A" * 64},
            {"provider_artifact_digest": "sha256:" + "a" * 63},
            {"model_id": " padded "},
            {"resolved_target": resolved_target(revision_kind="mutable")},
            {"resolved_target": resolved_target(revision_id=" padded ")},
            {"resolved_target": resolved_target(dimensions=0)},
            {"resolved_target": resolved_target(dimensions=True)},
            {"resolved_target": resolved_target(dimensions=8_193)},
            {"resolved_target": resolved_target(query_preprocessing_id="")},
            {"resolved_target": resolved_target(document_preprocessing_id=" padded ")},
            {"resolved_target": resolved_target(normalization="provider_default")},
        )

        for invalid in invalid_parts:
            with (
                self.subTest(invalid=invalid),
                self.assertRaises(ModelEmbeddingContractValidationError),
            ):
                vector_space(**invalid)

    def test_payload_rejects_drift_in_host_fixed_semantics(self) -> None:
        valid = mutable_payload(vector_space())
        invalid_payloads = (
            valid | {"schema_id": "model.embed.vector_space.v2"},
            valid | {"encoding": "float-array"},
            valid | {"distance_metric": "dot_product"},
            valid | {"extra": "unsupported"},
            {key: value for key, value in valid.items() if key != "normalization"},
        )

        for payload in invalid_payloads:
            with (
                self.subTest(payload=payload),
                self.assertRaises(ModelEmbeddingContractValidationError),
            ):
                ModelEmbeddingVectorSpace.from_payload(payload)

    def test_response_must_match_request_and_exact_sealed_space(self) -> None:
        sealed = vector_space()
        embed_request = request("first", "second")
        embed_response = response(sealed, (1.0, 2.0), (3.0, 4.0))

        self.assertIs(
            validate_model_embed_response_for_vector_space(
                embed_request,
                embed_response,
                sealed,
            ),
            embed_response,
        )
        self.assertEqual(embed_response.vector_space, sealed)
        self.assertEqual(embed_response.float_vectors, ((1.0, 2.0), (3.0, 4.0)))

        wrong_count = response(sealed, (1.0, 2.0))
        wrong_space = vector_space(
            resolved_target=resolved_target(revision_id="provider-secret-revision")
        )
        wrong_fingerprint = response(wrong_space, (1.0, 2.0), (3.0, 4.0))
        for invalid_response in (wrong_count, wrong_fingerprint):
            with (
                self.subTest(response=invalid_response.payload),
                self.assertRaises(ModelEmbeddingContractValidationError) as raised,
            ):
                validate_model_embed_response_for_vector_space(
                    embed_request,
                    invalid_response,
                    sealed,
                )
            self.assertNotIn("provider-secret-revision", str(raised.exception))

    def test_optional_seal_preserves_the_existing_two_argument_contract(self) -> None:
        sealed = vector_space()
        embed_request = request("first")
        embed_response = response(sealed, (1.0, 2.0))

        self.assertIs(
            validate_model_embed_response_for_request(embed_request, embed_response),
            embed_response,
        )
        self.assertIs(
            validate_model_embed_response_for_request(
                embed_request,
                embed_response,
                sealed,
            ),
            embed_response,
        )

    def test_repr_and_validation_errors_do_not_disclose_identity_values(self) -> None:
        sealed = vector_space(
            resolved_target=resolved_target(revision_id="PRIVATE_REVISION_SENTINEL")
        )
        self.assertNotIn("PRIVATE_REVISION_SENTINEL", repr(sealed))

        invalid_payload = mutable_payload(sealed) | {
            "provider_artifact_digest": "PRIVATE_ARTIFACT_SENTINEL"
        }
        with self.assertRaises(ModelEmbeddingContractValidationError) as raised:
            ModelEmbeddingVectorSpace.from_payload(invalid_payload)
        self.assertNotIn("PRIVATE_ARTIFACT_SENTINEL", str(raised.exception))

        with self.assertRaises(ModelEmbeddingContractValidationError):
            model_embedding_vector_space_digest(object())  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
