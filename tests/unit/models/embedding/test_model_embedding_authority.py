from __future__ import annotations

import unittest

from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_ID,
    ModelEmbeddingAuthorityScope,
    ModelEmbeddingAuthorityValidationError,
    model_embedding_authority_scope_digest,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

VECTOR_SPACE_DIGEST = "sha256:" + "1" * 64


def authority_scope(**overrides: object) -> ModelEmbeddingAuthorityScope:
    values: dict[str, object] = {
        "provider_id": "ai.branespace.provider.fixture.embedding",
        "provider_plugin_id": "ai.branespace.provider.fixture",
        "provider_class": "cloud_api",
        "model_id": "fixture-embedding-1",
        "vector_space_digest": VECTOR_SPACE_DIGEST,
        "data_egress_class": "external_provider",
        "connection_type_id": "ai.branespace.provider.fixture.connection.account",
    }
    values.update(overrides)
    return ModelEmbeddingAuthorityScope.from_parts(**values)


def mutable_payload(scope: ModelEmbeddingAuthorityScope) -> dict[str, object]:
    value = to_json_compatible(scope.payload)
    if not isinstance(value, dict):
        raise AssertionError("authority scope payload must be an object")
    return value


class ModelEmbeddingAuthorityScopeTests(unittest.TestCase):
    def test_scope_is_closed_exact_and_has_a_canonical_digest(self) -> None:
        original = authority_scope()
        equivalent = ModelEmbeddingAuthorityScope.from_payload(
            {
                "vector_space": {
                    "digest": VECTOR_SPACE_DIGEST,
                    "schema_id": MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
                },
                "connection": {
                    "connection_type_id": ("ai.branespace.provider.fixture.connection.account"),
                },
                "model": {"model_id": "fixture-embedding-1"},
                "schema_version": 1,
                "data_egress": {"class": "external_provider"},
                "provider": {
                    "provider_plugin_id": "ai.branespace.provider.fixture",
                    "provider_class": "cloud_api",
                    "provider_id": "ai.branespace.provider.fixture.embedding",
                },
            }
        )

        self.assertEqual(original.schema_id, MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_ID)
        self.assertEqual(
            original.payload,
            {
                "schema_version": 1,
                "provider": {
                    "provider_id": "ai.branespace.provider.fixture.embedding",
                    "provider_plugin_id": "ai.branespace.provider.fixture",
                    "provider_class": "cloud_api",
                },
                "model": {"model_id": "fixture-embedding-1"},
                "vector_space": {
                    "schema_id": MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
                    "digest": VECTOR_SPACE_DIGEST,
                },
                "data_egress": {"class": "external_provider"},
                "connection": {
                    "connection_type_id": ("ai.branespace.provider.fixture.connection.account"),
                },
            },
        )
        self.assertEqual(original.payload, equivalent.payload)
        self.assertEqual(
            model_embedding_authority_scope_digest(original),
            model_embedding_authority_scope_digest(equivalent),
        )
        self.assertRegex(
            model_embedding_authority_scope_digest(original),
            r"^sha256:[0-9a-f]{64}$",
        )

    def test_every_authorized_identity_changes_the_scope_digest(self) -> None:
        original = authority_scope()
        variants = (
            authority_scope(provider_id="ai.branespace.provider.other.embedding"),
            authority_scope(provider_plugin_id="ai.branespace.provider.other"),
            authority_scope(provider_class="local_runtime", data_egress_class="local_process"),
            authority_scope(model_id="fixture-embedding-2"),
            authority_scope(vector_space_digest="sha256:" + "2" * 64),
            authority_scope(
                provider_class="local_runtime",
                data_egress_class="local_network",
            ),
            authority_scope(connection_type_id="ai.branespace.provider.fixture.connection.other"),
            authority_scope(connection_type_id=None),
        )

        for variant in variants:
            with self.subTest(payload=variant.payload):
                self.assertNotEqual(variant.digest, original.digest)

        self.assertNotEqual(
            authority_scope(
                provider_class="local_runtime",
                data_egress_class="local_process",
            ).digest,
            authority_scope(
                provider_class="local_runtime",
                data_egress_class="local_network",
            ).digest,
        )

    def test_scope_rejects_unknown_missing_and_open_nested_fields(self) -> None:
        valid = mutable_payload(authority_scope())
        invalid_payloads = (
            valid | {"unknown": True},
            {key: value for key, value in valid.items() if key != "model"},
            valid | {"provider": dict(valid["provider"]) | {"unknown": True}},
            valid | {"model": dict(valid["model"]) | {"unknown": True}},
            valid | {"vector_space": dict(valid["vector_space"]) | {"dimensions": 1024}},
            valid | {"data_egress": dict(valid["data_egress"]) | {"unknown": True}},
            valid | {"connection": dict(valid["connection"]) | {"unknown": True}},
        )

        for payload in invalid_payloads:
            with (
                self.subTest(payload=payload),
                self.assertRaises(ModelEmbeddingAuthorityValidationError),
            ):
                ModelEmbeddingAuthorityScope.from_payload(payload)

    def test_scope_rejects_invalid_schema_identity_digest_and_strings(self) -> None:
        valid = mutable_payload(authority_scope())
        invalid_payloads = (
            valid | {"schema_version": 2},
            valid
            | {
                "vector_space": dict(valid["vector_space"])
                | {"schema_id": "model.infer.vector_space.v1"}
            },
            valid
            | {"vector_space": dict(valid["vector_space"]) | {"digest": "sha256:" + "A" * 64}},
            valid | {"provider": dict(valid["provider"]) | {"provider_id": " padded "}},
            valid | {"model": {"model_id": " padded "}},
            valid | {"connection": {"connection_type_id": " padded "}},
        )

        for payload in invalid_payloads:
            with (
                self.subTest(payload=payload),
                self.assertRaises(ModelEmbeddingAuthorityValidationError),
            ):
                ModelEmbeddingAuthorityScope.from_payload(payload)

    def test_provider_and_egress_classification_is_fail_closed(self) -> None:
        invalid_parts = (
            {"provider_class": "unknown"},
            {"data_egress_class": "unknown"},
            {"provider_class": "cloud_api", "data_egress_class": "none"},
            {"provider_class": "composite_model", "data_egress_class": "local_process"},
            {"provider_class": "local_runtime", "data_egress_class": "delegated"},
        )

        for overrides in invalid_parts:
            with (
                self.subTest(overrides=overrides),
                self.assertRaises(ModelEmbeddingAuthorityValidationError),
            ):
                authority_scope(**overrides)

    def test_scope_contains_only_metadata_identity_not_vectors_or_content(self) -> None:
        prompt = "authority-scope-prompt-must-never-persist"
        vector = "authority-scope-vector-must-never-persist"
        scope = authority_scope()
        representation = repr(scope.payload)

        self.assertNotIn(prompt, representation)
        self.assertNotIn(vector, representation)
        self.assertNotIn("input", scope.payload)
        self.assertNotIn("vectors", scope.payload)
        self.assertEqual(
            set(scope.payload["vector_space"]),
            {"schema_id", "digest"},
        )


if __name__ == "__main__":
    unittest.main()
