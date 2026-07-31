from __future__ import annotations

import unittest

from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
    PROVIDER_CLASS_COMPOSITE_MODEL,
    ModelInferenceAuthorityScope,
    ModelInferenceAuthorityValidationError,
    model_inference_authority_scope_digest,
)


class ModelInferenceAuthorityScopeTests(unittest.TestCase):
    def test_scope_digest_is_stable_for_equivalent_objects(self) -> None:
        original = ModelInferenceAuthorityScope.from_parts(
            provider_id="ai.branespace.provider.openai.default",
            provider_plugin_id="ai.branespace.provider.openai",
            provider_class="cloud_api",
            model_id="gpt-4.1-mini",
            data_egress_class="external_provider",
            connection_type_id="ai.branespace.provider.openai.connection.account",
        )
        equivalent_payload = {
            "schema_version": 1,
            "connection": {
                "connection_type_id": "ai.branespace.provider.openai.connection.account",
            },
            "data_egress": {"class": "external_provider"},
            "model": {"model_id": "gpt-4.1-mini"},
            "provider": {
                "provider_class": "cloud_api",
                "provider_id": "ai.branespace.provider.openai.default",
                "provider_plugin_id": "ai.branespace.provider.openai",
            },
        }
        equivalent = ModelInferenceAuthorityScope.from_payload(equivalent_payload)

        self.assertEqual(original.schema_id, MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID)
        self.assertEqual(original.payload, equivalent.payload)
        self.assertEqual(
            model_inference_authority_scope_digest(original),
            model_inference_authority_scope_digest(equivalent),
        )
        self.assertTrue(model_inference_authority_scope_digest(original).startswith("sha256:"))

    def test_scope_rejects_unknown_fields_and_unsupported_classes(self) -> None:
        valid = ModelInferenceAuthorityScope.from_parts(
            provider_id="provider.default",
            provider_plugin_id="provider.plugin",
            provider_class="cloud_api",
            model_id="model-1",
            data_egress_class="external_provider",
            connection_type_id=None,
        ).payload
        invalid_payloads = (
            valid | {"extra": True},
            valid | {"provider": valid["provider"] | {"extra": True}},
            valid | {"provider": valid["provider"] | {"provider_class": "unknown"}},
            valid | {"data_egress": {"class": "unknown"}},
            valid | {"model": {"model_id": " padded "}},
            valid | {"connection": {"connection_type_id": " padded "}},
        )

        for payload in invalid_payloads:
            with (
                self.subTest(payload=payload),
                self.assertRaises(ModelInferenceAuthorityValidationError),
            ):
                ModelInferenceAuthorityScope.from_payload(payload)

    def test_cloud_api_scope_requires_external_provider_data_egress(self) -> None:
        with self.assertRaises(ModelInferenceAuthorityValidationError):
            ModelInferenceAuthorityScope.from_parts(
                provider_id="provider.default",
                provider_plugin_id="provider.plugin",
                provider_class="cloud_api",
                model_id="model-1",
                data_egress_class="none",
                connection_type_id=None,
            )

    def test_composite_model_scope_requires_delegated_data_egress(self) -> None:
        scope = ModelInferenceAuthorityScope.from_parts(
            provider_id="provider.composite",
            provider_plugin_id="provider.plugin",
            provider_class=PROVIDER_CLASS_COMPOSITE_MODEL,
            model_id="model-1",
            data_egress_class=DATA_EGRESS_CLASS_DELEGATED,
            connection_type_id=None,
        )

        self.assertEqual(
            scope.payload["provider"]["provider_class"],
            PROVIDER_CLASS_COMPOSITE_MODEL,
        )
        self.assertEqual(
            scope.payload["data_egress"]["class"],
            DATA_EGRESS_CLASS_DELEGATED,
        )

        invalid_pairs = (
            (PROVIDER_CLASS_COMPOSITE_MODEL, "local_process"),
            ("local_runtime", DATA_EGRESS_CLASS_DELEGATED),
        )
        for provider_class, data_egress_class in invalid_pairs:
            with (
                self.subTest(
                    provider_class=provider_class,
                    data_egress_class=data_egress_class,
                ),
                self.assertRaises(ModelInferenceAuthorityValidationError),
            ):
                ModelInferenceAuthorityScope.from_parts(
                    provider_id="provider.composite",
                    provider_plugin_id="provider.plugin",
                    provider_class=provider_class,
                    model_id="model-1",
                    data_egress_class=data_egress_class,
                    connection_type_id=None,
                )


if __name__ == "__main__":
    unittest.main()
