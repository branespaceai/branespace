from __future__ import annotations

import unittest

from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_SCHEMA_VERSION,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    MODEL_INVOCATION_TERMINAL_STATES,
    ModelInvocationValidationError,
    model_invocation_terminal_payload,
    parse_model_invocation_started_payload,
    parse_model_invocation_terminal_payload,
)


class ModelInvocationEventDomainTests(unittest.TestCase):
    def test_event_constants_are_stable(self) -> None:
        self.assertEqual(MODEL_INVOCATION_EVENT_SOURCE, "kernel.model.invocation")
        self.assertEqual(MODEL_INVOCATION_SCHEMA_VERSION, 1)
        self.assertEqual(MODEL_INVOCATION_STARTED_EVENT_TYPE, "kernel.model.invocation.started")
        self.assertEqual(MODEL_INVOCATION_COMPLETED_EVENT_TYPE, "kernel.model.invocation.completed")
        self.assertEqual(MODEL_INVOCATION_FAILED_EVENT_TYPE, "kernel.model.invocation.failed")
        self.assertEqual(
            MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
            "kernel.model.invocation.response_invalid",
        )
        self.assertEqual(
            MODEL_INVOCATION_TERMINAL_STATES,
            frozenset(("completed", "failed", "response_invalid")),
        )

    def test_terminal_payload_rejects_unsupported_state(self) -> None:
        with self.assertRaises(ModelInvocationValidationError):
            terminal_payload("timed_out")

    def test_parsers_reject_non_mapping_inputs_with_domain_error(self) -> None:
        for parser in (
            parse_model_invocation_started_payload,
            parse_model_invocation_terminal_payload,
        ):
            with (
                self.subTest(parser=parser.__name__, payload=123),
                self.assertRaises(ModelInvocationValidationError),
            ):
                parser(123)


def terminal_kwargs(terminal_state: str) -> dict[str, object]:
    return {
        "invocation_id": "11111111-1111-4111-8111-111111111111",
        "caller_plugin_id": "ai.branespace.test.caller",
        "capability_name": "model.infer",
        "selected_provider_id": "ai.branespace.test.provider.default",
        "selected_provider_plugin_id": "ai.branespace.test.provider",
        "selected_model_id": "deterministic.echo",
        "request_schema_id": "model.infer.request.v1",
        "response_schema_id": "model.infer.response.v1",
        "provider_class": "deterministic_test",
        "data_egress_class": "none",
        "connection_type_id": None,
        "authority_scope_schema_id": "model.infer.authority_scope.v1",
        "authority_scope_digest": "sha256:" + ("a" * 64),
        "terminal_state": terminal_state,
        "terminal_reason": terminal_state,
        "provider_error_type": None,
        "provider_error_reason": None,
        "response_error": None,
        "usage_summary": {},
        "provider_trace_summary": {},
        "payload_persisted": False,
        "response_data_persisted": False,
    }


def terminal_payload(terminal_state: str) -> dict[str, object]:
    return dict(model_invocation_terminal_payload(**terminal_kwargs(terminal_state)))
