from __future__ import annotations

import unittest

from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACE_SCHEMA_VERSION,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    CapabilityInvocationTraceValidationError,
    capability_invocation_trace_payload,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN

PROVIDER_PLUGIN_ID = "ai.branespace.system.provider_probe"
PROVIDER_ID = "ai.branespace.system.provider_probe.default"
CALLER_PLUGIN_ID = "ai.branespace.system.caller_probe"
CAPABILITY_NAME = "system.provider_probe.observe"

HIGH_CALLER_PLUGIN_ID = "ai.branespace.fixture.high_caller"
HIGH_CAPABILITY_NAME = "fixture.high.observe"
HIGH_PROVIDER_ID = "ai.branespace.fixture.high_provider.default"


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
