from __future__ import annotations

import unittest

from branespace.kernel.domain.models.model_inference_composites import (
    MODEL_INFERENCE_DELEGATION_INTENT_PAYLOAD_FIELDS,
    ModelInferenceDelegationValidationError,
    model_inference_delegation_intent_payload,
    parse_model_inference_delegation_intent_payload,
)


class ModelInferenceDelegationIntentTests(unittest.TestCase):
    def test_intent_payload_is_closed_metadata_only_data(self) -> None:
        payload = valid_payload()

        self.assertEqual(frozenset(payload), MODEL_INFERENCE_DELEGATION_INTENT_PAYLOAD_FIELDS)
        self.assertEqual(payload["capability_name"], "model.infer")
        self.assertFalse(payload["payload_persisted"])
        self.assertFalse(payload["response_data_persisted"])
        self.assertEqual(parse_model_inference_delegation_intent_payload(payload), payload)

    def test_intent_rejects_invalid_digest_and_persistence_flags(self) -> None:
        invalid_overrides = (
            {"binding_digest": "not-a-digest"},
            {"payload_persisted": True},
            {"response_data_persisted": True},
        )
        for overrides in invalid_overrides:
            with (
                self.subTest(overrides=overrides),
                self.assertRaises(ModelInferenceDelegationValidationError),
            ):
                valid_payload(**overrides)

    def test_parser_rejects_unknown_fields_and_wrong_fixed_capability(self) -> None:
        payload = dict(valid_payload())
        invalid_payloads = (
            payload | {"prompt": "do not persist"},
            payload | {"capability_name": "other.capability"},
            payload | {"schema_version": 2},
        )
        for invalid in invalid_payloads:
            with (
                self.subTest(payload=invalid),
                self.assertRaises(ModelInferenceDelegationValidationError),
            ):
                parse_model_inference_delegation_intent_payload(invalid)


def valid_payload(**overrides: object):
    values = {
        "parent_invocation_id": "parent-invocation",
        "original_caller_plugin_id": "caller.plugin",
        "delegator_plugin_id": "composite.plugin",
        "primary_provider_id": "provider.composite",
        "primary_provider_plugin_id": "composite.plugin",
        "downstream_provider_id": "provider.cloud",
        "downstream_provider_plugin_id": "cloud.plugin",
        "selected_model_id": "model-1",
        "execution_profile": "model.infer.composite.single_hop.v1",
        "binding_digest": "sha256:" + ("a" * 64),
        "payload_persisted": False,
        "response_data_persisted": False,
    }
    values.update(overrides)
    return model_inference_delegation_intent_payload(**values)


if __name__ == "__main__":
    unittest.main()
