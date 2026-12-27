from __future__ import annotations

import base64
import math
import struct
import unittest

from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_REQUEST_SCHEMA_ID,
    MODEL_EMBED_RESPONSE_SCHEMA_ID,
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
    ModelEmbeddingContractValidationError,
    ModelEmbeddingRequest,
    ModelEmbeddingResponse,
    validate_model_embed_response_for_request,
)


def encoded_vector(*values: float) -> str:
    vector_bytes = struct.pack(f"<{len(values)}f", *values)
    return base64.b64encode(vector_bytes).decode("ascii")


def request_payload(
    *texts: str,
    model_id: str = "qwen3-embedding:0.6b",
    purpose: str = "retrieval_query",
) -> dict[str, object]:
    return {
        "schema_version": 1,
        "input": [{"type": "text", "text": text} for text in (texts or ("hello",))],
        "purpose": purpose,
        "model": {"requested_model_id": model_id},
    }


def response_payload(
    *vectors: tuple[float, ...],
    dimensions: int = 2,
    model_id: str = "qwen3-embedding:0.6b",
) -> dict[str, object]:
    values = vectors or ((1.0, 2.0),)
    return {
        "schema_version": 1,
        "vectors": [{"data": encoded_vector(*vector)} for vector in values],
        "vector_space": {
            "schema_id": "model.embed.vector_space.v1",
            "provider_id": "ai.branespace.provider.ollama.embedding",
            "provider_plugin_id": "ai.branespace.provider.ollama",
            "provider_artifact_digest": f"sha256:{'a' * 64}",
            "model_id": model_id,
            "revision_kind": "immutable",
            "revision_id": f"sha256:{'b' * 64}",
            "dimensions": dimensions,
            "query_preprocessing_id": "ollama.embed.query.v1",
            "document_preprocessing_id": "ollama.embed.document.v1",
            "encoding": "base64-f32le",
            "normalization": "none",
            "distance_metric": "cosine",
        },
    }


class ModelEmbeddingContractTests(unittest.TestCase):
    def test_request_accepts_closed_payload_and_freezes_it(self) -> None:
        payload = request_payload("first", "second", purpose="retrieval_document")
        payload["metadata"] = {}

        request = ModelEmbeddingRequest.from_payload(payload)
        payload["input"][0]["text"] = "changed"  # type: ignore[index]
        payload["model"]["requested_model_id"] = "changed"  # type: ignore[index]

        self.assertEqual(MODEL_EMBED_CAPABILITY_NAME, "model.embed")
        self.assertEqual(MODEL_EMBED_REQUEST_SCHEMA_ID, "model.embed.request.v1")
        self.assertEqual(request.text_inputs, ("first", "second"))
        self.assertEqual(request.payload["purpose"], "retrieval_document")
        self.assertEqual(
            request.payload["model"]["requested_model_id"],
            "qwen3-embedding:0.6b",
        )
        self.assertEqual(request.payload["metadata"], {})
        with self.assertRaises(TypeError):
            request.payload["schema_version"] = 2
        with self.assertRaises(TypeError):
            request.payload["input"][0]["text"] = "changed"
        with self.assertRaises(TypeError):
            request.payload["model"]["requested_model_id"] = "changed"

    def test_request_direct_construction_validates_and_freezes_payload(self) -> None:
        payload = request_payload("direct")

        request = ModelEmbeddingRequest(payload)
        payload["input"][0]["text"] = "changed"  # type: ignore[index]

        self.assertEqual(request.text_inputs, ("direct",))
        with self.assertRaises(ModelEmbeddingContractValidationError):
            ModelEmbeddingRequest(request_payload(""))

    def test_request_accepts_exact_maximum_bounds(self) -> None:
        payload = request_payload(
            *("x" for _ in range(64)),
            model_id="m" * 255,
        )
        payload["input"][0]["text"] = "t" * 32768  # type: ignore[index]

        request = ModelEmbeddingRequest.from_payload(payload)

        self.assertEqual(len(request.text_inputs), 64)
        self.assertEqual(len(request.text_inputs[0]), 32768)
        self.assertEqual(len(request.payload["model"]["requested_model_id"]), 255)

    def test_request_accepts_schema_valid_multibyte_aggregate(self) -> None:
        payload = request_payload(*(chr(0x1F642) * 32_768 for _ in range(17)))

        request = ModelEmbeddingRequest.from_payload(payload)

        self.assertEqual(len(request.text_inputs), 17)

    def test_request_rejects_input_text_and_model_bounds(self) -> None:
        invalid_payloads = (
            {**request_payload(), "input": []},
            request_payload(*(str(index) for index in range(65))),
            request_payload(""),
            request_payload("x" * 32769),
            request_payload(model_id=""),
            request_payload(model_id="m" * 256),
            request_payload(model_id=" padded "),
        )

        for index, payload in enumerate(invalid_payloads):
            with (
                self.subTest(case=index),
                self.assertRaises(ModelEmbeddingContractValidationError),
            ):
                ModelEmbeddingRequest.from_payload(payload)

    def test_request_accepts_only_two_purposes(self) -> None:
        for purpose in ("retrieval_query", "retrieval_document"):
            with self.subTest(purpose=purpose):
                request = ModelEmbeddingRequest.from_payload(
                    request_payload(purpose=purpose),
                )
                self.assertEqual(request.payload["purpose"], purpose)

        with self.assertRaises(ModelEmbeddingContractValidationError):
            ModelEmbeddingRequest.from_payload(request_payload(purpose="classification"))

    def test_request_rejects_semantic_drift_without_echoing_values(self) -> None:
        invalid_payloads = (
            {},
            {**request_payload(), "schema_version": 2},
            {**request_payload(), "schema_version": True},
            {**request_payload(), "input": [{"type": "image", "text": "secret-123"}]},
            {
                **request_payload(),
                "input": [{"type": "text", "text": "hello", "extra": "secret-123"}],
            },
            {**request_payload(), "model": {"requested_model_id": "invalid\ud800secret"}},
            {**request_payload(), "metadata": {"secret": "secret-123"}},
            {**request_payload(), "unexpected": "secret-123"},
        )

        for index, payload in enumerate(invalid_payloads):
            with (
                self.subTest(case=index),
                self.assertRaises(ModelEmbeddingContractValidationError) as raised,
            ):
                ModelEmbeddingRequest.from_payload(payload)

            self.assertNotIn("secret-123", str(raised.exception))

    def test_response_accepts_vectors_and_freezes_payload(self) -> None:
        payload = response_payload((1.0, 2.0), (3.0, 4.0))

        response = ModelEmbeddingResponse.from_payload(payload)
        payload["vectors"][0]["data"] = encoded_vector(9.0, 9.0)  # type: ignore[index]
        payload["vector_space"]["model_id"] = "changed"  # type: ignore[index]

        self.assertEqual(MODEL_EMBED_RESPONSE_SCHEMA_ID, "model.embed.response.v1")
        self.assertEqual(
            MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
            "model.embed.vector_space.v1",
        )
        self.assertEqual(response.float_vectors, ((1.0, 2.0), (3.0, 4.0)))
        self.assertEqual(
            response.payload["vector_space"]["model_id"],
            "qwen3-embedding:0.6b",
        )
        with self.assertRaises(TypeError):
            response.payload["schema_version"] = 2
        with self.assertRaises(TypeError):
            response.payload["vectors"][0]["data"] = encoded_vector(9.0, 9.0)
        with self.assertRaises(TypeError):
            response.payload["vector_space"]["model_id"] = "changed"

    def test_response_direct_construction_validates_and_freezes_payload(self) -> None:
        payload = response_payload((5.0, 6.0))

        response = ModelEmbeddingResponse(payload)
        payload["vectors"][0]["data"] = encoded_vector(9.0, 9.0)  # type: ignore[index]

        self.assertEqual(response.float_vectors, ((5.0, 6.0),))
        with self.assertRaises(ModelEmbeddingContractValidationError):
            ModelEmbeddingResponse({**response_payload(), "vectors": []})

    def test_response_accepts_exact_maximum_bounds(self) -> None:
        max_dimension_vector = tuple(1.0 for _ in range(8192))
        max_count_vectors = tuple((float(index + 1),) for index in range(64))

        dimensions_response = ModelEmbeddingResponse.from_payload(
            response_payload(max_dimension_vector, dimensions=8192),
        )
        count_response = ModelEmbeddingResponse.from_payload(
            response_payload(*max_count_vectors, dimensions=1),
        )

        self.assertEqual(len(dimensions_response.float_vectors[0]), 8192)
        self.assertEqual(len(count_response.float_vectors), 64)

    def test_response_rejects_semantic_drift_without_echoing_values(self) -> None:
        def reject(case: str, payload: dict[str, object]) -> None:
            with self.subTest(case=case):
                with self.assertRaises(ModelEmbeddingContractValidationError) as raised:
                    ModelEmbeddingResponse.from_payload(payload)
                self.assertNotIn("secret-123", str(raised.exception))

        too_many_vectors = tuple((1.0,) for _ in range(65))
        too_many_dimensions = tuple(1.0 for _ in range(8193))
        reject("no vectors", {**response_payload(), "vectors": []})
        reject("too many vectors", response_payload(*too_many_vectors, dimensions=1))
        reject("zero dimensions", response_payload((1.0,), dimensions=0))
        reject("boolean dimensions", response_payload((1.0,), dimensions=True))
        reject("too many dimensions", response_payload(too_many_dimensions, dimensions=8193))
        reject("dimension mismatch", response_payload((1.0, 2.0), dimensions=3))
        reject("NaN", response_payload((math.nan, 1.0)))
        reject("positive infinity", response_payload((math.inf, 1.0)))
        reject("negative infinity", response_payload((-math.inf, 1.0)))
        reject("zero vector", response_payload((0.0, -0.0)))

        reject("empty response", {})
        reject("schema version", {**response_payload(), "schema_version": 2})
        reject("boolean version", {**response_payload(), "schema_version": True})
        reject("extra response field", {**response_payload(), "unexpected": "secret-123"})
        reject(
            "extra vector field",
            {
                **response_payload(),
                "vectors": [{"data": encoded_vector(1.0, 2.0), "extra": "secret-123"}],
            },
        )

        canonical = encoded_vector(1.0, 2.0)
        for case, data in (
            ("invalid alphabet", "%%%secret-123%%%"),
            ("extra padding", f"{canonical}="),
            ("leading newline", f"\n{canonical}"),
            ("missing padding", canonical.rstrip("=")),
            ("noncanonical bits", "AACAPx=="),
        ):
            payload = response_payload()
            payload["vectors"][0]["data"] = data  # type: ignore[index]
            reject(case, payload)

        for case, field, value in (
            ("empty provider", "provider_id", ""),
            ("long provider", "provider_id", "p" * 256),
            ("padded plugin", "provider_plugin_id", " padded "),
            ("uppercase digest", "provider_artifact_digest", "sha256:" + "A" * 64),
            ("digest prefix", "provider_artifact_digest", "sha257:" + "a" * 64),
            ("invalid revision", "revision_id", "invalid\ud800revision"),
            ("empty query id", "query_preprocessing_id", ""),
            ("long document id", "document_preprocessing_id", "p" * 256),
            ("normalization", "normalization", "provider_default"),
            ("metric", "distance_metric", "dot_product"),
            ("space schema", "schema_id", "secret-123"),
            ("encoding", "encoding", "secret-123"),
            ("revision kind", "revision_kind", "secret-123"),
            ("extra space field", "extra", "secret-123"),
        ):
            payload = response_payload()
            payload["vector_space"][field] = value  # type: ignore[index]
            reject(case, payload)

    def test_request_response_validation_enforces_cardinality_model_and_order(self) -> None:
        request = ModelEmbeddingRequest.from_payload(request_payload("first", "second"))
        response = ModelEmbeddingResponse.from_payload(
            response_payload((1.0, 2.0), (3.0, 4.0)),
        )

        validate_model_embed_response_for_request(request, response)

        self.assertEqual(response.float_vectors, ((1.0, 2.0), (3.0, 4.0)))

        wrong_count = ModelEmbeddingResponse.from_payload(response_payload((1.0, 2.0)))
        wrong_model = ModelEmbeddingResponse.from_payload(
            response_payload((1.0, 2.0), (3.0, 4.0), model_id="secret-123"),
        )
        for invalid_response in (wrong_count, wrong_model):
            with self.assertRaises(ModelEmbeddingContractValidationError) as raised:
                validate_model_embed_response_for_request(request, invalid_response)
            self.assertNotIn("secret-123", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
