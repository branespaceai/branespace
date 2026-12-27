from __future__ import annotations

import unittest

from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
    ModelInferenceContractValidationError,
    ModelInferenceRequest,
    ModelInferenceResponse,
    selected_model_id,
)


def text_request_payload(text: str = "hello") -> dict[str, object]:
    return {
        "schema_version": 1,
        "input": [
            {
                "type": "text",
                "text": text,
            },
        ],
    }


def text_response_payload(text: str = "deterministic: hello") -> dict[str, object]:
    return {
        "schema_version": 1,
        "output": [
            {
                "type": "text",
                "text": text,
            },
        ],
        "stop_reason": "complete",
    }


class ModelInferenceContractTests(unittest.TestCase):
    def test_selected_model_id_extracts_requested_model_id(self) -> None:
        payload = text_request_payload()
        payload["model"] = {"requested_model_id": "deterministic.echo"}

        self.assertEqual(selected_model_id(payload), "deterministic.echo")

    def test_selected_model_id_returns_none_for_missing_or_invalid_model_id(self) -> None:
        cases = (
            {},
            {"model": {}},
            {"model": {"requested_model_id": ""}},
            {"model": {"requested_model_id": " padded "}},
            {"model": {"requested_model_id": "invalid\ud800model"}},
            {"model": {"requested_model_id": 123}},
            {"model": []},
            [],
        )
        for payload in cases:
            with self.subTest(payload=payload):
                self.assertIsNone(selected_model_id(payload))

    def test_request_accepts_text_first_payload_and_freezes_it(self) -> None:
        payload = text_request_payload("hello model")
        payload["generation"] = {"max_output_tokens": 128}
        payload["model"] = {"requested_model_id": "deterministic.echo"}
        payload["metadata"] = {}

        request = ModelInferenceRequest.from_payload(payload)

        payload["input"][0]["text"] = "changed"  # type: ignore[index]

        self.assertEqual(MODEL_INFER_CAPABILITY_NAME, "model.infer")
        self.assertEqual(MODEL_INFER_REQUEST_SCHEMA_ID, "model.infer.request.v1")
        self.assertEqual(request.payload["schema_version"], 1)
        self.assertEqual(request.payload["input"][0]["type"], "text")
        self.assertEqual(request.payload["input"][0]["text"], "hello model")
        self.assertEqual(request.payload["generation"]["max_output_tokens"], 128)
        self.assertEqual(request.payload["model"]["requested_model_id"], "deterministic.echo")
        self.assertEqual(request.payload["metadata"], {})
        self.assertEqual(request.text_inputs, ("hello model",))
        with self.assertRaises(TypeError):
            request.payload["schema_version"] = 2
        with self.assertRaises(TypeError):
            request.payload["input"][0]["text"] = "changed"

    def test_request_direct_construction_validates_and_freezes_payload(self) -> None:
        payload = text_request_payload("direct request")

        request = ModelInferenceRequest(payload)

        payload["input"][0]["text"] = "changed"  # type: ignore[index]

        self.assertEqual(request.payload["input"][0]["text"], "direct request")
        self.assertEqual(request.text_inputs, ("direct request",))
        with self.assertRaises(TypeError):
            request.payload["schema_version"] = 2
        with self.assertRaises(TypeError):
            request.payload["input"][0]["text"] = "changed"
        with self.assertRaises(ModelInferenceContractValidationError):
            ModelInferenceRequest(
                {
                    "schema_version": 1,
                    "input": [{"type": "text", "text": ""}],
                }
            )

    def test_request_rejects_semantic_drift_without_echoing_values(self) -> None:
        for case, payload in (
            ("empty request", {}),
            ("schema version", {**text_request_payload(), "schema_version": 2}),
            ("boolean version", {**text_request_payload(), "schema_version": True}),
            ("empty inputs", {"schema_version": 1, "input": []}),
            (
                "image",
                {"schema_version": 1, "input": [{"type": "image", "text": "secret-token-123"}]},
            ),
            ("empty text", text_request_payload("")),
            (
                "extra input field",
                {
                    "schema_version": 1,
                    "input": [{"type": "text", "text": "secret-token-123", "extra": True}],
                },
            ),
            ("generation", {**text_request_payload(), "generation": {"temperature": 0.0}}),
            (
                "metadata",
                {**text_request_payload(), "metadata": {"correlation_id": "secret-token-123"}},
            ),
            ("unexpected", {**text_request_payload(), "unexpected": "secret-token-123"}),
            ("text surrogate", text_request_payload("invalid\ud800text")),
            (
                "model surrogate",
                {**text_request_payload(), "model": {"requested_model_id": "invalid\udfffmodel"}},
            ),
        ):
            with self.subTest(case=case):
                with self.assertRaises(ModelInferenceContractValidationError) as raised:
                    ModelInferenceRequest.from_payload(payload)
                self.assertNotIn("secret-token-123", str(raised.exception))

    def test_response_accepts_text_output_and_freezes_it(self) -> None:
        payload = text_response_payload()
        payload["provider_trace"] = {
            "provider_id": "ai.branespace.fixture.model_provider.default",
            "provider_plugin_id": "ai.branespace.fixture.model_provider",
            "request_schema": MODEL_INFER_REQUEST_SCHEMA_ID,
            "response_schema": MODEL_INFER_RESPONSE_SCHEMA_ID,
        }

        response = ModelInferenceResponse.from_payload(payload)

        payload["output"][0]["text"] = "changed"  # type: ignore[index]

        self.assertEqual(MODEL_INFER_RESPONSE_SCHEMA_ID, "model.infer.response.v1")
        self.assertEqual(response.payload["schema_version"], 1)
        self.assertEqual(response.payload["output"][0]["type"], "text")
        self.assertEqual(response.payload["output"][0]["text"], "deterministic: hello")
        self.assertEqual(response.payload["stop_reason"], "complete")
        self.assertEqual(response.text_outputs, ("deterministic: hello",))
        with self.assertRaises(TypeError):
            response.payload["schema_version"] = 2
        with self.assertRaises(TypeError):
            response.payload["output"][0]["text"] = "changed"

    def test_response_direct_construction_validates_and_freezes_payload(self) -> None:
        payload = text_response_payload("direct response")

        response = ModelInferenceResponse(payload)

        payload["output"][0]["text"] = "changed"  # type: ignore[index]

        self.assertEqual(response.payload["output"][0]["text"], "direct response")
        self.assertEqual(response.text_outputs, ("direct response",))
        with self.assertRaises(TypeError):
            response.payload["schema_version"] = 2
        with self.assertRaises(TypeError):
            response.payload["output"][0]["text"] = "changed"
        with self.assertRaises(ModelInferenceContractValidationError):
            ModelInferenceResponse(
                {
                    "schema_version": 1,
                    "output": [{"type": "image", "text": "secret-token-123"}],
                }
            )

    def test_response_rejects_semantic_drift_without_echoing_values(self) -> None:
        def output() -> dict[str, object]:
            return {"schema_version": 1, "output": [{"type": "text", "text": "hello"}]}

        for case, payload in (
            ("empty response", {}),
            ("schema version", {**output(), "schema_version": 2}),
            ("empty outputs", {"schema_version": 1, "output": []}),
            (
                "image",
                {"schema_version": 1, "output": [{"type": "image", "text": "secret-token-123"}]},
            ),
            (
                "extra output field",
                {
                    "schema_version": 1,
                    "output": [{"type": "text", "text": "hello", "extra": "secret-token-123"}],
                },
            ),
            ("stop reason", {**output(), "stop_reason": "secret-token-123"}),
            ("usage", {**output(), "usage": {"raw_secret": "secret-token-123"}}),
            ("provider trace", {**output(), "provider_trace": {"raw_header": "secret-token-123"}}),
            ("unexpected", {**output(), "raw_secret": "secret-token-123"}),
            ("text surrogate", text_response_payload("invalid\ud800text")),
            (
                "provider surrogate",
                {
                    **text_response_payload(),
                    "provider_trace": {
                        "provider_id": "invalid\udfffprovider",
                        "provider_plugin_id": "ai.branespace.fixture.provider",
                        "request_schema": MODEL_INFER_REQUEST_SCHEMA_ID,
                        "response_schema": MODEL_INFER_RESPONSE_SCHEMA_ID,
                    },
                },
            ),
        ):
            with self.subTest(case=case):
                with self.assertRaises(ModelInferenceContractValidationError) as raised:
                    ModelInferenceResponse.from_payload(payload)
                self.assertNotIn("secret-token-123", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
