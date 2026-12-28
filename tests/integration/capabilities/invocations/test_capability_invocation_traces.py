from __future__ import annotations

import unittest

from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_INITIATOR_SCHEMA_VERSION,
    CapabilityInvocationTraceValidationError,
    capability_invocation_trace_payload_with_agent_run_initiator,
    parse_capability_invocation_trace_payload,
    parse_capability_invocation_trace_payload_union,
)
from tests.support.capabilities.invocation import probe_trace_payload

_CLI_COMMAND_NAME = "branespace capability-invocations invoke"


class CapabilityInvocationTracePayloadTests(unittest.TestCase):
    def test_provider_failure_code_builder_is_closed_and_legacy_parser_normalizes(
        self,
    ) -> None:
        failure = {
            "invocation_state": "provider_failed",
            "invocation_reason": "provider handler raised an exception.",
            "provider_error_type": "ProviderError",
            "provider_error_reason": "provider_failed",
        }
        canonical = dict(probe_trace_payload(**failure))
        legacy = dict(canonical)
        legacy["provider_error_reason"] = "provider handler raised an exception."

        parsed = parse_capability_invocation_trace_payload(legacy)

        self.assertEqual(parsed["provider_error_reason"], "provider_failed")
        self.assertEqual(
            legacy["provider_error_reason"],
            "provider handler raised an exception.",
        )

        class StringSubclass(str):
            pass

        for invalid in (
            "provider handler raised an exception.",
            "model_provider_failed",
            "custom_failure",
            StringSubclass("timeout"),
            503,
        ):
            with (
                self.subTest(invalid=invalid),
                self.assertRaises(CapabilityInvocationTraceValidationError),
            ):
                probe_trace_payload(**(failure | {"provider_error_reason": invalid}))

    def test_parse_trace_payload_accepts_closed_initiator_schema_without_caller_field(
        self,
    ) -> None:
        initiator = AgentRunInitiator.for_local_operator(command_origin="local.http")
        payload = capability_invocation_trace_payload_with_agent_run_initiator(
            invocation_id="invocation-1",
            command_name="kernel.agent_runs.invoke",
            command_origin="local.http",
            initiator=initiator.payload,
            capability_name="agent.run",
            requested_provider_id="agent-provider",
            selected_provider_id="agent-provider",
            selected_provider_plugin_id="agent-plugin",
            selected_capability_name="agent.run",
            selected_risk_class="high",
            invocation_state="succeeded",
            invocation_reason="agent_run_completed",
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )

        self.assertEqual(
            payload["schema_version"],
            CAPABILITY_INVOCATION_TRACE_INITIATOR_SCHEMA_VERSION,
        )
        self.assertEqual(payload["initiator"], initiator.payload)
        self.assertNotIn("caller_plugin_id", payload)
        self.assertEqual(parse_capability_invocation_trace_payload_union(payload), payload)
        with self.assertRaises(CapabilityInvocationTraceValidationError):
            parse_capability_invocation_trace_payload(payload)

        mixed = dict(payload)
        mixed["caller_plugin_id"] = "fake.caller"
        with self.assertRaises(CapabilityInvocationTraceValidationError):
            parse_capability_invocation_trace_payload_union(mixed)

        wrong_capability = dict(payload)
        wrong_capability["capability_name"] = "model.infer"
        with self.assertRaises(CapabilityInvocationTraceValidationError):
            parse_capability_invocation_trace_payload_union(wrong_capability)

    def test_parse_trace_payload_rejects_missing_or_non_integer_version(self) -> None:
        for payload in ({}, {"schema_version": True}, {"schema_version": "2"}):
            with (
                self.subTest(payload=payload),
                self.assertRaises(CapabilityInvocationTraceValidationError),
            ):
                parse_capability_invocation_trace_payload(payload)

    def test_parse_trace_payload_rejects_schema_drift_without_exposing_payload_values(self) -> None:
        payload = dict(probe_trace_payload())
        payload["raw_secret"] = "never-print-this"

        with self.assertRaises(CapabilityInvocationTraceValidationError) as raised:
            parse_capability_invocation_trace_payload(payload)

        self.assertIn("trace payload fields do not match schema", str(raised.exception))
        self.assertNotIn("never-print-this", str(raised.exception))
        self.assertNotIn("raw_secret", str(raised.exception))
