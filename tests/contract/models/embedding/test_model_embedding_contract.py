from __future__ import annotations

import base64
import math
import struct
import unittest

from branespace.kernel.domain.models.model_embedding import (
    ModelEmbeddingContractValidationError,
    ModelEmbeddingRequest,
    ModelEmbeddingResponse,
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
    def test_request_accepts_schema_valid_multibyte_aggregate(self) -> None:
        payload = request_payload(*(chr(0x1F642) * 32_768 for _ in range(17)))

        request = ModelEmbeddingRequest.from_payload(payload)

        self.assertEqual(len(request.text_inputs), 17)

    def test_request_rejects_semantic_drift_without_echoing_values(self) -> None:
        for case, payload in (
            ("no inputs", {**request_payload(), "input": []}),
            ("too many inputs", request_payload(*(str(index) for index in range(65)))),
            ("empty text", request_payload("")),
            ("long text", request_payload("x" * 32769)),
            ("empty model", request_payload(model_id="")),
            ("long model", request_payload(model_id="m" * 256)),
            ("padded model", request_payload(model_id=" padded ")),
            ("invalid model", request_payload(model_id="invalid\ud800secret")),
            ("empty request", {}),
            ("schema version", {**request_payload(), "schema_version": 2}),
            ("boolean version", {**request_payload(), "schema_version": True}),
            ("image", {**request_payload(), "input": [{"type": "image", "text": "secret-123"}]}),
            (
                "extra input field",
                {
                    **request_payload(),
                    "input": [{"type": "text", "text": "hello", "extra": "secret-123"}],
                },
            ),
            ("metadata", {**request_payload(), "metadata": {"secret": "secret-123"}}),
            ("extra request field", {**request_payload(), "unexpected": "secret-123"}),
        ):
            with self.subTest(case=case):
                with self.assertRaises(ModelEmbeddingContractValidationError) as raised:
                    ModelEmbeddingRequest.from_payload(payload)
                self.assertNotIn("secret-123", str(raised.exception))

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


if __name__ == "__main__":
    unittest.main()
