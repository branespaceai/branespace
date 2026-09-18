from __future__ import annotations

import unittest

from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACE_INITIATOR_SCHEMA_VERSION,
    CAPABILITY_INVOCATION_TRACE_SCHEMA_VERSION,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    CapabilityInvocationTraceValidationError,
    capability_invocation_trace_payload,
    capability_invocation_trace_payload_with_agent_run_initiator,
    parse_capability_invocation_trace_payload,
    parse_capability_invocation_trace_payload_union,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.capabilities.invocation_traces import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    HIGH_CALLER_PLUGIN_ID,
    HIGH_CAPABILITY_NAME,
    HIGH_PROVIDER_ID,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
)


class CapabilityInvocationTracePayloadTests(unittest.TestCase):
    def test_builds_metadata_only_trace_payload(self) -> None:
        payload = capability_invocation_trace_payload(
            invocation_id="invocation-1",
            command_name="branespace capability-invocations invoke",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            caller_plugin_id=CALLER_PLUGIN_ID,
            capability_name=CAPABILITY_NAME,
            requested_provider_id=None,
            selected_provider_id=PROVIDER_ID,
            selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
            selected_capability_name=CAPABILITY_NAME,
            selected_risk_class="low",
            invocation_state="succeeded",
            invocation_reason="provider handler returned a JSON object.",
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )

        self.assertEqual(
            CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            "kernel.capability.invocation.traced",
        )
        self.assertEqual(
            CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
            "kernel.capabilities.invocation",
        )
        self.assertEqual(payload["schema_version"], CAPABILITY_INVOCATION_TRACE_SCHEMA_VERSION)
        self.assertEqual(payload["invocation_id"], "invocation-1")
        self.assertEqual(payload["command_origin"], LOCAL_CLI_COMMAND_ORIGIN)
        self.assertEqual(payload["caller_plugin_id"], CALLER_PLUGIN_ID)
        self.assertEqual(payload["selected_provider_id"], PROVIDER_ID)
        self.assertEqual(payload["selected_provider_plugin_id"], PROVIDER_PLUGIN_ID)
        self.assertEqual(payload["selected_capability_name"], CAPABILITY_NAME)
        self.assertEqual(payload["selected_risk_class"], "low")
        self.assertEqual(payload["invocation_state"], "succeeded")
        self.assertFalse(payload["payload_persisted"])
        self.assertFalse(payload["response_data_persisted"])
        self.assertNotIn("payload", payload)
        self.assertNotIn("response_data", payload)

    def test_parse_trace_payload_accepts_exact_schema_version_one_payload(self) -> None:
        payload = capability_invocation_trace_payload(
            invocation_id="invocation-1",
            command_name="kernel.capability_invocations.invoke",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            caller_plugin_id=CALLER_PLUGIN_ID,
            capability_name=CAPABILITY_NAME,
            requested_provider_id=None,
            selected_provider_id=PROVIDER_ID,
            selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
            selected_capability_name=CAPABILITY_NAME,
            selected_risk_class="low",
            invocation_state="succeeded",
            invocation_reason="provider handler returned a JSON object.",
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )

        parsed = parse_capability_invocation_trace_payload(payload)

        self.assertEqual(parsed, payload)
        with self.assertRaises(TypeError):
            parsed["capability_name"] = "changed"

    def test_provider_failure_code_builder_is_closed_and_legacy_parser_normalizes(
        self,
    ) -> None:
        builder_kwargs = {
            "invocation_id": "invocation-1",
            "command_name": "kernel.capability_invocations.invoke",
            "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
            "caller_plugin_id": CALLER_PLUGIN_ID,
            "capability_name": CAPABILITY_NAME,
            "requested_provider_id": None,
            "selected_provider_id": PROVIDER_ID,
            "selected_provider_plugin_id": PROVIDER_PLUGIN_ID,
            "selected_capability_name": CAPABILITY_NAME,
            "selected_risk_class": "low",
            "invocation_state": "provider_failed",
            "invocation_reason": "provider handler raised an exception.",
            "provider_error_type": "ProviderError",
            "provider_error_reason": "provider_failed",
            "response_error": None,
        }
        canonical = dict(capability_invocation_trace_payload(**builder_kwargs))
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
                capability_invocation_trace_payload(
                    **{
                        **builder_kwargs,
                        "provider_error_reason": invalid,
                    }
                )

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
        payload = dict(
            capability_invocation_trace_payload(
                invocation_id="invocation-1",
                command_name="kernel.capability_invocations.invoke",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                requested_provider_id=None,
                selected_provider_id=PROVIDER_ID,
                selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                selected_capability_name=CAPABILITY_NAME,
                selected_risk_class="low",
                invocation_state="succeeded",
                invocation_reason="provider handler returned a JSON object.",
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )
        )
        payload["raw_secret"] = "never-print-this"

        with self.assertRaises(CapabilityInvocationTraceValidationError) as raised:
            parse_capability_invocation_trace_payload(payload)

        self.assertIn("trace payload fields do not match schema", str(raised.exception))
        self.assertNotIn("never-print-this", str(raised.exception))
        self.assertNotIn("raw_secret", str(raised.exception))

    def test_parse_trace_payload_rejects_missing_field_without_exposing_payload_values(
        self,
    ) -> None:
        payload = dict(
            capability_invocation_trace_payload(
                invocation_id="invocation-1",
                command_name="kernel.capability_invocations.invoke",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                requested_provider_id=None,
                selected_provider_id=PROVIDER_ID,
                selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                selected_capability_name=CAPABILITY_NAME,
                selected_risk_class="low",
                invocation_state="succeeded",
                invocation_reason="never-print-this",
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )
        )
        del payload["response_error"]

        with self.assertRaises(CapabilityInvocationTraceValidationError) as raised:
            parse_capability_invocation_trace_payload(payload)

        self.assertIn("trace payload fields do not match schema", str(raised.exception))
        self.assertNotIn("never-print-this", str(raised.exception))
        self.assertNotIn("response_error", str(raised.exception))

    def test_parse_trace_payload_rejects_unknown_schema_version_without_echoing_value(self) -> None:
        payload = dict(
            capability_invocation_trace_payload(
                invocation_id="invocation-1",
                command_name="kernel.capability_invocations.invoke",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                requested_provider_id=None,
                selected_provider_id=PROVIDER_ID,
                selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                selected_capability_name=CAPABILITY_NAME,
                selected_risk_class="low",
                invocation_state="succeeded",
                invocation_reason="provider handler returned a JSON object.",
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )
        )
        payload["schema_version"] = 999

        with self.assertRaises(CapabilityInvocationTraceValidationError) as raised:
            parse_capability_invocation_trace_payload(payload)

        self.assertIn("unsupported trace schema_version", str(raised.exception))
        self.assertNotIn("999", str(raised.exception))

    def test_parse_trace_payload_rejects_non_integer_schema_version_values(self) -> None:
        for schema_version in (True, 1.0):
            with self.subTest(schema_version=schema_version):
                payload = dict(
                    capability_invocation_trace_payload(
                        invocation_id="invocation-1",
                        command_name="kernel.capability_invocations.invoke",
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        caller_plugin_id=CALLER_PLUGIN_ID,
                        capability_name=CAPABILITY_NAME,
                        requested_provider_id=None,
                        selected_provider_id=PROVIDER_ID,
                        selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                        selected_capability_name=CAPABILITY_NAME,
                        selected_risk_class="low",
                        invocation_state="succeeded",
                        invocation_reason="provider handler returned a JSON object.",
                        provider_error_type=None,
                        provider_error_reason=None,
                        response_error=None,
                    )
                )
                payload["schema_version"] = schema_version

                with self.assertRaises(CapabilityInvocationTraceValidationError) as raised:
                    parse_capability_invocation_trace_payload(payload)

                self.assertIn("unsupported trace schema_version", str(raised.exception))
                self.assertNotIn(str(schema_version), str(raised.exception))

    def test_allows_missing_invocation_id_before_request_envelope(self) -> None:
        payload = capability_invocation_trace_payload(
            invocation_id=None,
            command_name="branespace capability-invocations invoke",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
            capability_name=HIGH_CAPABILITY_NAME,
            requested_provider_id=HIGH_PROVIDER_ID,
            selected_provider_id=None,
            selected_provider_plugin_id=None,
            selected_capability_name=None,
            selected_risk_class=None,
            invocation_state="not_routed",
            invocation_reason="no active provider matched the request.",
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )

        self.assertIsNone(payload["invocation_id"])
        self.assertIsNone(payload["selected_provider_id"])
        self.assertIsNone(payload["selected_provider_plugin_id"])
        self.assertIsNone(payload["selected_capability_name"])
        self.assertIsNone(payload["selected_risk_class"])

    def test_rejects_untraceable_state_and_non_boolean_persistence_flags(self) -> None:
        with self.assertRaisesRegex(
            CapabilityInvocationTraceValidationError,
            "invocation_state is not traceable",
        ):
            capability_invocation_trace_payload(
                invocation_id=None,
                command_name="branespace capability-invocations invoke",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                requested_provider_id=None,
                selected_provider_id=None,
                selected_provider_plugin_id=None,
                selected_capability_name=None,
                selected_risk_class=None,
                invocation_state="payload_invalid",
                invocation_reason="payload must be a JSON object.",
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )

        with self.assertRaisesRegex(
            CapabilityInvocationTraceValidationError,
            "payload_persisted must be a boolean",
        ):
            capability_invocation_trace_payload(
                invocation_id="invocation-1",
                command_name="branespace capability-invocations invoke",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                requested_provider_id=None,
                selected_provider_id=PROVIDER_ID,
                selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                selected_capability_name=CAPABILITY_NAME,
                selected_risk_class="low",
                invocation_state="succeeded",
                invocation_reason="provider handler returned a JSON object.",
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
                payload_persisted=1,
            )

    def test_rejects_padded_required_strings_and_json_invalid_values(self) -> None:
        with self.assertRaisesRegex(
            CapabilityInvocationTraceValidationError,
            "caller_plugin_id must not be empty or padded",
        ):
            capability_invocation_trace_payload(
                invocation_id="invocation-1",
                command_name="branespace capability-invocations invoke",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                caller_plugin_id=" padded ",
                capability_name=CAPABILITY_NAME,
                requested_provider_id=None,
                selected_provider_id=PROVIDER_ID,
                selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                selected_capability_name=CAPABILITY_NAME,
                selected_risk_class="low",
                invocation_state="succeeded",
                invocation_reason="provider handler returned a JSON object.",
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )

        with self.assertRaisesRegex(
            CapabilityInvocationTraceValidationError,
            "selected_provider_id must be a string or None",
        ):
            capability_invocation_trace_payload(
                invocation_id="invocation-1",
                command_name="branespace capability-invocations invoke",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                requested_provider_id=None,
                selected_provider_id=object(),
                selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                selected_capability_name=CAPABILITY_NAME,
                selected_risk_class="low",
                invocation_state="succeeded",
                invocation_reason="provider handler returned a JSON object.",
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )

        with self.assertRaisesRegex(
            CapabilityInvocationTraceValidationError,
            "selected_provider_id must not be empty or padded",
        ):
            capability_invocation_trace_payload(
                invocation_id="invocation-1",
                command_name="branespace capability-invocations invoke",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                requested_provider_id=None,
                selected_provider_id=" padded ",
                selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                selected_capability_name=CAPABILITY_NAME,
                selected_risk_class="low",
                invocation_state="succeeded",
                invocation_reason="provider handler returned a JSON object.",
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )
